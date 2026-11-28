"""
content/emoji.py — Source emoji partagée pour pilmoji (cache disque + échecs collectés).

Par défaut pilmoji télécharge un PNG par emoji depuis `emojicdn.elk.sh`, **sans
timeout ni retry**, et son cache est en mémoire, porté par l'instance `Pilmoji`
et vidé par `close()` : chaque slide re-télécharge donc tous ses emojis. Sur un
réseau capricieux, le `ConnectTimeout` remonte au milieu du rendu et fait échouer
le job carousel (mesuré le 05/08/2026 : 3 rendus touchés en 30 min, emojis 🤖 ⚡ 🔌).

Ce module est la source unique du rendu emoji — ne jamais instancier `Pilmoji`
sans lui passer `new_source()` :

- **cache disque** sous `{CONFIG_DIR}/emoji_cache/` : un emoji téléchargé une fois
  ne repasse plus jamais par le réseau, y compris entre deux runs du worker ;
- **timeout explicite + retries** sur les erreurs réseau (une réponse non-ok du
  CDN est permanente, elle n'est pas réessayée) ;
- les échecs sont **collectés, pas levés**. pilmoji, lui, dégrade silencieusement :
  quand `get_emoji` renvoie `None` il concatène le caractère brut au texte et le
  fait dessiner par la police (`pilmoji/core.py`, `if node.type is NodeType.text or
  not stream`) — soit un carré vide sur le slide. C'est à l'appelant de trancher,
  via `check()`.

Usage (les 3 sites de rendu suivent ce patron) :

    src = emoji.new_source()
    pen = Pilmoji(img, source=src)
    ...                       # mesures + pen.text(...)
    pen.close()
    emoji.check(src, "slide_042_03.jpg")   # lève EmojiUnavailable si un emoji manque
"""

import os
import time
from io import BytesIO

import requests
from pilmoji.source import TwitterEmojiSource

from config import CONFIG_DIR
from core.file_lock import replace_file_with_retry
from core.log_utils import make_logger

_log = make_logger("GEN")

CACHE_DIR = os.path.join(CONFIG_DIR, "emoji_cache")

# (connexion, lecture). pilmoji ne posait aucun timeout : un CDN qui ne répond
# pas bloquait le rendu jusqu'au timeout TCP de l'OS.
_TIMEOUT = (5.0, 10.0)
_ATTEMPTS = 3
_RETRY_SLEEP = 0.5


class EmojiUnavailable(RuntimeError):
    """Un ou plusieurs emojis n'ont pu être ni lus en cache ni téléchargés."""


def _cache_path(emoji: str) -> str:
    """`⚡` → `{CACHE_DIR}/26a1.png` (codepoints joints par `-` pour les séquences)."""
    return os.path.join(CACHE_DIR, "-".join(f"{ord(c):x}" for c in emoji) + ".png")


def _store_in_cache(path: str, data: bytes) -> None:
    """Écrit le PNG en tmp puis remplace — un fichier tronqué empoisonnerait le cache.

    Le cache est partagé entre l'UI et le worker, qui peuvent rendre en même temps :
    `replace_file_with_retry` et non `os.replace`, qui échoue face à un lecteur
    concurrent même en partage DELETE (ANTIPATTERNS « Windows, fichiers et processus »).
    """
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        replace_file_with_retry(tmp, path, label="emoji_cache")
    except OSError as e:
        _log("DBG", f"Cache emoji non écrit ({path}) : {e}")


class CachedTwemojiSource(TwitterEmojiSource):
    """Twemoji + cache disque partagé. Les emojis non résolus sont dans `.failed`."""

    # Hérité tel quel par `HTTPBasedSource.request` comme kwargs de `session.get`.
    REQUEST_KWARGS = {
        "headers": {"User-Agent": "Mozilla/5.0"},
        "timeout": _TIMEOUT,
    }

    def __init__(self) -> None:
        super().__init__()
        self.failed = set()

    def get_emoji(self, emoji: str, /):
        path = _cache_path(emoji)
        try:
            with open(path, "rb") as f:
                return BytesIO(f.read())
        except OSError:
            pass  # cache froid — on télécharge

        err = None
        for attempt in range(_ATTEMPTS):
            try:
                stream = super().get_emoji(emoji)
            except requests.exceptions.RequestException as e:
                err = e
                if attempt < _ATTEMPTS - 1:
                    time.sleep(_RETRY_SLEEP * (attempt + 1))
                continue
            except Exception as e:
                # Réponse non-ok : `HTTPBasedSource.request` renvoie None et
                # `EmojiCDNSource.get_emoji` fait `BytesIO(None)` → TypeError.
                # L'emoji n'existe pas dans ce style : permanent, pas de retry.
                err = e
                break
            if stream is None:
                break  # HTTPError attrapée par pilmoji — permanent aussi
            data = stream.getvalue()
            _store_in_cache(path, data)
            return BytesIO(data)

        self.failed.add(emoji)
        _log("WARN", f"Emoji {emoji!r} non résolu : {type(err).__name__ if err else 'introuvable'}")
        return None


def new_source() -> CachedTwemojiSource:
    """Une instance par rendu — `failed` ne doit pas s'accumuler entre deux slides."""
    return CachedTwemojiSource()


def check(source: CachedTwemojiSource, context: str) -> None:
    """Lève si un emoji n'a pas pu être résolu pendant le rendu.

    Sans cet appel, pilmoji aurait produit un carré vide sans rien signaler.
    """
    if source.failed:
        raise EmojiUnavailable(
            f"{context} : emoji(s) non résolus ({' '.join(sorted(source.failed))}) — "
            f"cache froid et CDN injoignable. Relancer une fois le réseau revenu."
        )
