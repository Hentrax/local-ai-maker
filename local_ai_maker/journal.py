"""Human-readable journal: a log file plus an in-memory tail shown by the UI."""
from __future__ import annotations

import re
import threading
from collections import deque
from datetime import datetime

from . import settings as _settings

_lock = threading.Lock()
_tail: deque[str] = deque(maxlen=500)
_SECRET = re.compile(r"(hf_[A-Za-z0-9]{8,}|Bearer\s+\S+)")


def redact(text: str) -> str:
    """Remove anything that looks like a Hugging Face token."""
    return _SECRET.sub("[secret]", text)


def log(message: str) -> None:
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {redact(message)}"
    with _lock:
        _tail.append(line)
        try:
            path = _settings.log_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass


def tail(n: int = 200) -> list[str]:
    with _lock:
        return list(_tail)[-n:]
