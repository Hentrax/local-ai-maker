# core/log_utils.py
import datetime
import time
from functools import partial

_WEIGHTS = {"DBG": 0, "INFO": 1, "OK": 1, "WARN": 2, "FAIL": 3}

# Cache du toggle DBG (évite de relire le fichier config à chaque appel)
_dbg_cache: bool = False
_dbg_cache_ts: float = 0.0
_DBG_CACHE_TTL = 5.0  # secondes


def _is_dbg_enabled() -> bool:
    """Lit LOG_LEVELS["dbg"] depuis la config, avec cache de 5s."""
    global _dbg_cache, _dbg_cache_ts
    now = time.monotonic()
    if now - _dbg_cache_ts > _DBG_CACHE_TTL:
        try:
            from appconfig.app import load_user_config
            _dbg_cache = load_user_config().get("LOG_LEVELS", {}).get("dbg", False)
        except Exception:
            _dbg_cache = False
        _dbg_cache_ts = now
    return _dbg_cache


def log(module: str, level: str, msg: str) -> None:
    if level == "DBG":
        if not _is_dbg_enabled():
            return
    # Pour les autres niveaux, toujours afficher (INFO/OK/WARN/FAIL)
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{timestamp}] [{module}] [{level}] {msg}"
    try:
        print(line, flush=True)
    except UnicodeEncodeError:
        print(line.encode("ascii", errors="replace").decode("ascii"), flush=True)


def make_logger(module: str):
    """Retourne une fonction log(level, msg) pré-fixée avec le module."""
    return partial(log, module)
