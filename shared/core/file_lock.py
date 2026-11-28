import os
import sys
import threading
import time
import tempfile
import json
from core.log_utils import make_logger

_log = make_logger("SYS")

_WINDOWS = sys.platform == "win32"

LOCK_SUFFIX = ".lock"
LOCK_RETRY_DELAY = 0.1
LOCK_TIMEOUT = 5.0
LOCK_MAX_AGE  = 120.0  # lock plus vieux que 2 min = périmé (crash, kill, etc.)

REPLACE_RETRIES = 6    # rename final (cf. replace_file_with_retry)

# Un verrou fichier ne protège pas fiablement des THREADS d'un même process : `release()` invalide
# le fichier (« 0\n0 ») avant de le supprimer, et un thread concurrent qui le juge périmé le supprime
# et en crée un neuf — que le `os.remove` du premier retire ensuite, laissant deux détenteurs.
# Les voies parallèles du worker (Atelier, Réseau) font de la file un point de contention entre
# threads : chaque chemin a donc d'abord un mutex de process, pris avant le fichier.
_thread_locks: dict = {}
_thread_locks_guard = threading.Lock()


def _thread_lock(lockfile: str) -> threading.Lock:
    key = os.path.normcase(os.path.abspath(lockfile))
    with _thread_locks_guard:
        return _thread_locks.setdefault(key, threading.Lock())


class FileLock:
    """Simple file-based exclusive lock using O_CREAT|O_EXCL semantics."""
    def __init__(self, path, timeout=LOCK_TIMEOUT):
        self.lockfile = path + LOCK_SUFFIX
        self.timeout = timeout
        self._locked = False
        self._mutex = None

    def _is_stale(self):
        """Return True if the lock belongs to a dead process, is too old, or is invalidated."""
        try:
            with open(self.lockfile, "r") as f:
                parts = f.read().strip().split("\n")
            pid = int(parts[0])
            if pid == 0:          # sentinel écrit par release() quand suppression impossible
                return True
            lock_time = float(parts[1]) if len(parts) > 1 else 0.0
            import psutil
            pid_dead = not psutil.pid_exists(pid)
            too_old  = (time.time() - lock_time) > LOCK_MAX_AGE
            if too_old:
                _log("WARN", f"FileLock: lock PID {pid} âgé de {time.time()-lock_time:.0f}s — périmé")
            return pid_dead or too_old
        except (ValueError, IndexError, FileNotFoundError):
            return True
        except Exception:
            return True

    def acquire(self):
        mutex = _thread_lock(self.lockfile)
        if not mutex.acquire(timeout=self.timeout):
            raise TimeoutError(f"Timeout acquiring lock {self.lockfile} (autre thread)")
        try:
            self._acquire_file()
        except BaseException:
            mutex.release()
            raise
        self._mutex = mutex
        return True

    def _acquire_file(self):
        start = time.time()
        while True:
            try:
                fd = os.open(self.lockfile, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                content = f"{os.getpid()}\n{time.time()}"
                os.write(fd, content.encode())
                os.close(fd)
                self._locked = True
                return True
            except FileExistsError:
                if self._is_stale():
                    try:
                        os.remove(self.lockfile)
                        _log("WARN", f"FileLock: stale lock supprimé ({self.lockfile})")
                    except (FileNotFoundError, OSError):
                        pass  # sera supprimé au prochain passage si toujours stale
                    continue
                if (time.time() - start) > self.timeout:
                    raise TimeoutError(f"Timeout acquiring lock {self.lockfile}")
                time.sleep(LOCK_RETRY_DELAY)
            except PermissionError:
                # Windows : un fichier en SUPPRESSION DIFFÉRÉE (un handle encore
                # ouvert ailleurs alors que `release()` a appelé os.remove) fait
                # échouer O_CREAT|O_EXCL en EACCES, PAS en FileExistsError. Sans
                # cette branche, l'erreur traverse la boucle de retry ET le
                # `except TimeoutError` des appelants : mesuré le 06/08/2026, la
                # page Journaux est tombée sur `PermissionError: queue.json.lock`
                # pendant une salve de 17 nettoyages de locks périmés — et rien
                # n'empêchait que ça tombe côté worker sur une écriture de queue.
                # Condition transitoire, donc même traitement qu'un lock tenu :
                # on retente jusqu'au timeout. Pas de test de péremption ici —
                # `_is_stale()` doit lire le fichier, ce que l'état pending-delete
                # empêche justement ; l'y appeler ferait boucler sans borne.
                if (time.time() - start) > self.timeout:
                    raise TimeoutError(f"Timeout acquiring lock {self.lockfile} (pending delete)")
                time.sleep(LOCK_RETRY_DELAY)

    def release(self):
        if not self._locked:
            return
        self._locked = False
        mutex, self._mutex = self._mutex, None
        try:
            self._release_file()
        finally:
            if mutex is not None:
                mutex.release()

    def _release_file(self):
        # Invalider le contenu avant suppression : même si la suppression échoue (WinError 32),
        # le prochain _is_stale() verra PID=0 et considérera le lock comme libéré.
        try:
            with open(self.lockfile, "w") as f:
                f.write("0\n0")
        except Exception:
            pass
        # Suppression avec 3 retries courts (race condition Windows)
        for _ in range(3):
            try:
                os.remove(self.lockfile)
                return
            except FileNotFoundError:
                return
            except OSError:
                time.sleep(0.05)
        _log("DBG", f"FileLock: suppression différée {self.lockfile} — sera nettoyé au prochain acquire")

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.release()

# Verrous d'unicité de process (worker W3, relais du cron W6) : handles tenus
# jusqu'à la fin du process, par chemin.
_process_locks: dict = {}


def acquire_process_lock(path: str) -> bool:
    """Verrou OS exclusif NON bloquant, tenu toute la vie du process.

    Garantit qu'un seul process d'un rôle donné tourne : un second démarrage
    simultané obtient False. À l'inverse d'un fichier PID (tester puis écrire,
    deux process passent), l'acquisition est atomique ; et c'est le système qui
    le libère à la mort du process, même tué — jamais de verrou périmé."""
    key = os.path.normcase(os.path.abspath(path))
    if key in _process_locks:
        return True
    os.makedirs(os.path.dirname(key), exist_ok=True)
    handle = open(path, "a+")
    try:
        if _WINDOWS:
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return False
    _process_locks[key] = handle
    return True


def atomic_write_json(path, data):
    dirn = os.path.dirname(path) or "."
    # Préfixe reconnaissable (<basename>.tmp.) : un orphelin laissé par un kill
    # entre la création et os.replace est identifiable et capturé par .gitignore.
    prefix = os.path.basename(path) + ".tmp."
    with tempfile.NamedTemporaryFile(mode="w", dir=dirn, prefix=prefix, delete=False, encoding="utf-8") as tf:
        tmpname = tf.name
        try:
            json.dump(data, tf, ensure_ascii=False, indent=2)
        except BaseException:
            tf.close()
            try:
                os.unlink(tmpname)
            except OSError:
                pass
            raise
    replace_file_with_retry(tmpname, path)


def quarantine_corrupt(path, reason="") -> str | None:
    """Met de côté une copie d'un JSON illisible AVANT qu'un défaut l'écrase.

    Un fichier tronqué (kill, coupure, disque plein) relu comme « vide » puis
    réécrit perdait définitivement son contenu, sans un WARN (audit 03/10 F21).
    La copie est nommée d'après la date de modification du fichier fautif : une
    même corruption relue à chaque cycle n'est copiée — et signalée — qu'une fois.
    Rend le chemin de la copie, ou None si la copie a échoué.
    """
    import shutil
    from datetime import datetime
    try:
        stamp = datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y%m%d-%H%M%S")
        copy = f"{path}.corrupt-{stamp}"
        if not os.path.exists(copy):
            shutil.copy2(path, copy)
            _log("WARN", f"JSON illisible, copie conservée : {copy}"
                         + (f" ({reason})" if reason else ""))
        return copy
    except OSError as e:
        _log("FAIL", f"JSON illisible et copie impossible : {path} ({e})")
        return None


class CorruptJsonError(RuntimeError):
    """Un document illisible ne se réécrit pas : la copie `.corrupt-*` est à réparer
    à la main, puis à remettre à sa place."""


def open_shared(path, encoding="utf-8", binary=False):
    """Ouvre un fichier EN LECTURE sans empêcher son remplacement concurrent.

    À utiliser pour tout fichier écrit par `atomic_write_json` et lu par un autre
    processus (results.json, topics.json, queue.json), et plus généralement pour
    tout fichier qu'un autre processus peut remplacer pendant la lecture —
    `binary=True` couvre les médias servis par `core/video_server` pendant qu'un
    mux musique remplace le mp4. `open()` de Python demande
    à Windows un partage READ|WRITE mais **pas DELETE** : le lecteur interdit donc
    au writer de remplacer le fichier, et son `atomic_write_json` meurt en
    PermissionError. Mesuré : un lecteur en boucle fait échouer 5 remplacements
    sur 5, et aucun retry ne réussit jamais (cf. ANTIPATTERNS.md).

    Le lecteur, lui, ne perd rien : son handle continue de lire l'ancien contenu,
    complet et cohérent, même si le fichier est remplacé pendant la lecture —
    exactement la sémantique POSIX, où `open()` ne bloque déjà rien.

    Repli sur `open()` hors Windows et si l'appel Win32 échoue : le pire cas est
    le comportement d'avant, couvert par le retry.
    """
    path = os.fspath(path)   # un `Path` ferait échouer CreateFileW (LPCWSTR)
    mode = "rb" if binary else "r"
    kw   = {} if binary else {"encoding": encoding}
    if not _WINDOWS:
        return open(path, mode, **kw)
    try:
        import ctypes
        import msvcrt
        from ctypes import wintypes

        k32 = ctypes.windll.kernel32
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                    wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                    wintypes.HANDLE]
        k32.CreateFileW.restype = wintypes.HANDLE
        handle = k32.CreateFileW(
            path,
            0x80000000,          # GENERIC_READ
            0x1 | 0x2 | 0x4,     # FILE_SHARE_READ | WRITE | DELETE  ← le point clé
            None,
            3,                   # OPEN_EXISTING
            0, None,
        )
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            # O_BINARY explicite : aucune traduction CRT sur les octets d'un mp4.
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        except BaseException:
            k32.CloseHandle(wintypes.HANDLE(handle))
            raise
        # open_osfhandle transfère la propriété du handle au fd : fermer l'objet
        # fichier suffit, ne jamais CloseHandle en plus.
        return os.fdopen(fd, mode, **kw)
    except (OSError, ImportError, AttributeError):
        return open(path, mode, **kw)


def _replace_file(tmpname, path):
    """Remplace `path` par `tmpname`, en résistant à un lecteur concurrent.

    `os.replace` (MoveFileEx) échoue face à un fichier ouvert **même quand le
    lecteur a accordé le partage DELETE** — mesuré, c'est la surprise : seul
    `ReplaceFileW` passe dans ce cas. Les deux moitiés du correctif sont donc
    nécessaires, `open_shared` côté lecteurs et celle-ci côté écrivain ; aucune
    ne suffit seule.

    `ReplaceFileW` exige une destination existante → `os.replace` pour une
    création, qui n'a de toute façon aucun lecteur possible.
    """
    if not _WINDOWS or not os.path.exists(path):
        os.replace(tmpname, path)
        return
    import ctypes
    from ctypes import wintypes

    # use_last_error=True : sans lui `ctypes.get_last_error()` rend 0 et l'échec
    # remonte en OSError winerror=0 — que `replace_file_with_retry` ne reconnaît
    # pas comme un conflit de partage (ni retry, ni nettoyage du .tmp).
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.ReplaceFileW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                 wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID]
    k32.ReplaceFileW.restype = wintypes.BOOL
    # IGNORE_MERGE_ERRORS | IGNORE_ACL_ERRORS : on veut le remplacement, pas la
    # transposition des ACL de l'ancien fichier — un échec d'ACL ne doit pas
    # faire perdre l'écriture.
    if not k32.ReplaceFileW(path, tmpname, None, 0x2 | 0x4, None, None):
        raise ctypes.WinError(ctypes.get_last_error())


def replace_file_with_retry(tmpname, path, label="atomic_write_json"):
    """Remplace `path` par `tmpname` en résistant à un lecteur concurrent, avec
    retry court en filet.

    Le remède au WinError 5 est `_replace_file` + `open_shared` (déterministe) ;
    ce retry ne couvre plus que le résiduel — un lecteur qui n'aurait pas été
    converti, ou un vrai verrou transitoire (indexeur, sauvegarde). Il nettoie
    le .tmp à l'échec définitif : sans ça, chaque échec laisse un orphelin de la
    taille du fichier (44 Mo accumulés sur results.json les 31/07-01/08/2026 ;
    19,7 Mo par mux musique raté, cf. `generation/music/service`).

    Source unique du remplacement d'un fichier lisible par un autre processus —
    `atomic_write_json` et le mux musique s'appuient tous deux dessus. `label`
    n'est là que pour situer le WARN de retry.
    """
    for attempt in range(REPLACE_RETRIES):
        try:
            _replace_file(tmpname, path)
            if attempt:
                _log("WARN", f"{label}: rename OK après {attempt} retry(s) — {os.path.basename(path)}")
            return
        except OSError:
            # OSError et pas PermissionError : ERROR_SHARING_VIOLATION remonte de
            # ReplaceFileW en OSError générique. Ne l'attraper que sur
            # PermissionError laissait passer le cas le plus fréquent, donc ni
            # retry ni nettoyage du .tmp (mesuré le 14/08/2026).
            if attempt == REPLACE_RETRIES - 1:
                try:
                    os.unlink(tmpname)
                except OSError:
                    pass
                raise
            time.sleep(min(0.1 * 2 ** attempt, 0.8))
