"""User settings: JSON in %LOCALAPPDATA%\\local-ai-maker\\settings.json.

The Hugging Face token is kept in the system keyring when available and is
never written to the JSON file nor to the log.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, fields
from pathlib import Path

_KEYRING_SERVICE = "local-ai-maker"
_KEYRING_USER = "huggingface"


def app_dir() -> Path:
    override = os.environ.get("LOCAL_AI_MAKER_HOME")
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "local-ai-maker"


def settings_path() -> Path:
    return app_dir() / "settings.json"


def log_path() -> Path:
    return app_dir() / "log.txt"


def server_log_path(name: str) -> Path:
    """Output of a server we launch (`comfyui`, `llama-server`), rewritten at each start."""
    return app_dir() / f"{name}.log"


@dataclass
class Settings:
    comfyui_dir: str = ""
    comfyui_python: str = ""
    comfy_models_dir: str = ""
    llama_server: str = ""
    gguf_dir: str = ""
    ffmpeg: str = ""
    output_dir: str = ""
    comfy_port: int = 8188
    reuse_comfy: bool = False
    installer: str = ""           # installer.exe, copied next to the reader by the bootstrap
    check_updates: bool = True    # tell (never install) when a newer application or template exists
    own_engines: bool = False     # "use my own ComfyUI / llama.cpp": the paths above are the user's

    def problems(self) -> list[str]:
        """Missing or wrong paths, as messages. Nothing is installed here."""
        checks = [
            ("comfyui_dir", "ComfyUI folder", True),
            ("comfyui_python", "ComfyUI Python", False),
            ("comfy_models_dir", "ComfyUI models folder", True),
            ("llama_server", "llama-server.exe", False),
            ("gguf_dir", "GGUF folder", True),
            ("ffmpeg", "ffmpeg", False),
            ("output_dir", "Output folder", True),
        ]
        out = []
        for key, label, is_dir in checks:
            value = getattr(self, key)
            if not value:
                out.append(f"{label} is not set (Settings).")
            elif is_dir and not Path(value).is_dir():
                out.append(f"{label} not found: {value}")
            elif not is_dir and not Path(value).is_file():
                out.append(f"{label} not found: {value}")
        return out


def load(path: Path | None = None) -> Settings:
    path = path or settings_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Settings()
    known = {f.name for f in fields(Settings)}
    return Settings(**{k: v for k, v in raw.items() if k in known})


def save(settings: Settings, path: Path | None = None) -> None:
    """Atomic write (temp file in the same folder, then replace)."""
    path = path or settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".settings-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(asdict(settings), fh, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def get_hf_token() -> str | None:
    try:
        import keyring

        token = keyring.get_password(_KEYRING_SERVICE, _KEYRING_USER)
        if token:
            return token
    except Exception:
        pass
    return os.environ.get("HF_TOKEN") or None


def set_hf_token(token: str | None) -> bool:
    """Store (or clear, with an empty value) the token. False if no keyring."""
    try:
        import keyring

        if token:
            keyring.set_password(_KEYRING_SERVICE, _KEYRING_USER, token)
        else:
            try:
                keyring.delete_password(_KEYRING_SERVICE, _KEYRING_USER)
            except Exception:
                pass
        return True
    except Exception:
        return False
