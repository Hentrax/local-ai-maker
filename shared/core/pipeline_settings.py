"""Réglages lus par le code d'exécution d'un template (prompt, workflow, montage).

Couture d'injection : un hôte qui n'a pas `appconfig` (autre application
partageant ce code) enregistre ses propres lecteurs avec `register`. Sans
enregistrement, on délègue paresseusement à `appconfig.app` : le programme se
comporte exactement comme avant. Module léger, stdlib seule, jamais d'import
d'`appconfig` au niveau module.
"""
from typing import Callable, Optional

_load_config: Optional[Callable[[], dict]] = None
_ffmpeg_path: Optional[Callable[..., str]] = None


def register(load_config: Optional[Callable[[], dict]] = None,
             ffmpeg_path: Optional[Callable[..., str]] = None) -> None:
    """Pose (ou, avec None, retire) les lecteurs injectés ; remet tout à zéro
    quand les deux sont absents."""
    global _load_config, _ffmpeg_path
    _load_config = load_config
    _ffmpeg_path = ffmpeg_path


def load_config() -> dict:
    """Configuration utilisateur (dict, `.get` seul requis)."""
    if _load_config is not None:
        return _load_config()
    from appconfig.app import load_user_config
    return load_user_config()


def ffmpeg_path(name: str = "ffmpeg") -> str:
    """Chemin de ffmpeg (ou de ffprobe avec `name`)."""
    if _ffmpeg_path is not None:
        return _ffmpeg_path(name) if name != "ffmpeg" else _ffmpeg_path()
    from appconfig.app import ffmpeg_path as _app_ffmpeg_path
    return _app_ffmpeg_path(name) if name != "ffmpeg" else _app_ffmpeg_path()
