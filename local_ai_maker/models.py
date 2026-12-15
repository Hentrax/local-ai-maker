"""Models a template needs: destination, state, resumable verified download."""
from __future__ import annotations

import hashlib
import json
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

import requests

from . import settings as _settings
from .journal import log

CHUNK = 1024 * 1024


class DownloadError(Exception):
    pass


class ChecksumError(DownloadError):
    pass


class NotEnoughDisk(DownloadError):
    pass


@dataclass
class Item:
    """One file to place on disk."""
    role: str
    file: str                 # file name shown to the user
    rel_dir: str              # folder under the models folder (or GGUF folder)
    rel_path: str             # path of the file under rel_dir (a name, or sub/dir/name)
    url: str
    sha256: str | None
    size: int | None
    license_url: str | None
    gated: bool
    hf_repo: str | None = None
    is_llm: bool = False

    @property
    def license_page(self) -> str | None:
        """A gated model sends the user to its Hugging Face page to accept the licence."""
        if self.gated and self.hf_repo:
            return f"https://huggingface.co/{self.hf_repo}"
        return self.license_url


def _hf_url(repo: str | None, path: str) -> str:
    return f"https://huggingface.co/{repo}/resolve/main/{path}" if repo else ""


def _items_of(entry: dict, is_llm: bool = False) -> list[Item]:
    common = dict(role=entry.get("role", ""), license_url=entry.get("license_url"),
                  gated=bool(entry.get("gated")), hf_repo=entry.get("hf_repo"), is_llm=is_llm)
    folder = "" if is_llm else (entry.get("comfy_folder") or "")
    if entry.get("files"):
        # snapshot: several files in a sub-folder named after `file`
        sub = entry.get("file", "")
        base = (entry.get("hf_path") or "").strip("/")
        items = []
        for f in entry["files"]:
            path = f.get("path") or f.get("file")
            rel = f"{sub}/{path}" if sub else path
            url = f.get("url") or _hf_url(entry.get("hf_repo"), f"{base}/{path}" if base else path)
            items.append(Item(file=rel, rel_dir=folder, rel_path=rel, url=url,
                              sha256=f.get("sha256"), size=f.get("size"), **common))
        return items
    if entry.get("parts"):
        # format 1.1: a GGUF split in several parts, all in the same folder; the first one is the
        # file llama-server loads, the others are found next to it
        items = []
        for part in entry["parts"]:
            item_common = {**common, "hf_repo": part.get("hf_repo") or entry.get("hf_repo")}
            url = part.get("url") or _hf_url(item_common["hf_repo"], part.get("hf_path") or part["file"])
            items.append(Item(file=part["file"], rel_dir=folder, rel_path=part["file"], url=url,
                              sha256=part.get("sha256"), size=part.get("size"), **item_common))
        return items
    url = entry.get("url") or _hf_url(entry.get("hf_repo"), entry.get("hf_path") or entry["file"])
    return [Item(file=entry["file"], rel_dir=folder, rel_path=entry["file"], url=url,
                 sha256=entry.get("sha256"), size=entry.get("size"), **common)]


def expand_items(doc: dict) -> list[Item]:
    """Every file of `models[]` plus the LLM GGUF, in template order."""
    items: list[Item] = []
    for entry in doc.get("models") or []:
        items.extend(_items_of(entry))
    gguf = (doc.get("llm") or {}).get("gguf")
    if gguf:
        items.extend(_items_of(gguf, is_llm=True))
    return items


def destination(settings: _settings.Settings, item: Item) -> Path:
    base = Path(settings.gguf_dir if item.is_llm else settings.comfy_models_dir)
    if item.rel_dir:
        base = base / item.rel_dir
    return base / Path(*item.rel_path.split("/"))


# ---------- sha256 cache (path + size + mtime) ----------

_cache_lock = threading.Lock()


def _cache_path() -> Path:
    return _settings.app_dir() / "sha_cache.json"


def _cache_load() -> dict:
    try:
        return json.loads(_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _cache_store(cache: dict) -> None:
    p = _cache_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache), encoding="utf-8")
    os.replace(tmp, p)


def sha256_of(path: Path, progress=None) -> str:
    h = hashlib.sha256()
    done = 0
    with open(path, "rb") as fh:
        while chunk := fh.read(CHUNK):
            h.update(chunk)
            done += len(chunk)
            if progress:
                progress(done)
    return h.hexdigest()


def verified_sha(path: Path) -> str:
    """sha256 of a file, computed once per (path, size, mtime) and remembered."""
    st = path.stat()
    key = str(path)
    stamp = [st.st_size, st.st_mtime_ns]
    with _cache_lock:
        cache = _cache_load()
        hit = cache.get(key)
        if hit and hit.get("stamp") == stamp:
            return hit["sha256"]
    digest = sha256_of(path)
    with _cache_lock:
        cache = _cache_load()
        cache[key] = {"stamp": stamp, "sha256": digest}
        _cache_store(cache)
    return digest


def check_state(item: Item, dest: Path, verify: bool = True) -> str:
    """'absent' | 'wrong_size' | 'corrupt' | 'present'."""
    if not dest.is_file():
        return "absent"
    if item.size is not None and dest.stat().st_size != item.size:
        return "wrong_size"
    if verify and item.sha256 and verified_sha(dest).lower() != item.sha256.lower():
        return "corrupt"
    return "present"


# ---------- download ----------

def auth_headers(item: Item, url: str, token: str | None) -> dict:
    """The token goes only to a gated model, only over https, only to huggingface.co."""
    host = (urlparse(url).hostname or "").lower()
    if (token and item.gated and url.lower().startswith("https://")
            and (host == "huggingface.co" or host.endswith(".huggingface.co"))):
        return {"Authorization": f"Bearer {token}"}
    return {}


@dataclass
class Progress:
    """Thread-safe progress shared with the UI."""
    total: int = 0
    done: int = 0
    current: str = ""
    state: str = "idle"       # idle | running | done | error
    error: str = ""
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def snapshot(self) -> dict:
        with self.lock:
            return {"total": self.total, "done": self.done, "current": self.current,
                    "state": self.state, "error": self.error}


def bytes_needed(items: list[Item], dests: list[Path]) -> int:
    need = 0
    for item, dest in zip(items, dests):
        if check_state(item, dest, verify=False) == "present":
            continue
        part = dest.with_name(dest.name + ".part")
        have = part.stat().st_size if part.is_file() else 0
        need += max((item.size or 0) - have, 0)
    return need


def download_item(item: Item, dest: Path, token: str | None = None, on_bytes=None,
                  session: requests.Session | None = None) -> None:
    """Download with resume (Range, `.part`), verify sha256, then rename."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    http = session or requests
    start = part.stat().st_size if part.is_file() else 0
    if item.size and start > item.size:
        part.unlink()
        start = 0
    headers = auth_headers(item, item.url, token)
    if start:
        headers["Range"] = f"bytes={start}-"
    complete = bool(item.size and start == item.size)
    if not complete:
        with http.get(item.url, headers=headers, stream=True, timeout=60) as resp:
            if resp.status_code == 416 and start:      # nothing left to send
                complete = True
            else:
                if resp.status_code in (401, 403):
                    raise DownloadError(
                        f"Access refused for {item.file}. "
                        "Accept the licence on its Hugging Face page and set your token in Settings.")
                if resp.status_code not in (200, 206):
                    raise DownloadError(f"{item.file}: HTTP {resp.status_code}")
                if resp.status_code == 200 and start:   # server ignored Range: restart
                    start = 0
                done = start
                if on_bytes:
                    on_bytes(done, reset=True)
                with open(part, "ab" if start else "wb") as fh:
                    for chunk in resp.iter_content(CHUNK):
                        if chunk:
                            fh.write(chunk)
                            done += len(chunk)
                            if on_bytes:
                                on_bytes(done)
    if item.size and part.stat().st_size != item.size:
        raise DownloadError(f"{item.file}: incomplete download ({part.stat().st_size} of {item.size} bytes); run again to resume.")
    if item.sha256:
        digest = sha256_of(part)
        if digest.lower() != item.sha256.lower():
            part.unlink(missing_ok=True)
            raise ChecksumError(f"{item.file}: sha256 mismatch, the partial file was deleted.")
    os.replace(part, dest)


def download_missing(items: list[Item], settings: _settings.Settings, progress: Progress,
                     token: str | None = None) -> None:
    """Download every item that is not present. Disk space is checked first."""
    dests = [destination(settings, i) for i in items]
    todo = [(i, d) for i, d in zip(items, dests) if check_state(i, d) != "present"]
    with progress.lock:
        progress.state, progress.error, progress.done = "running", "", 0
        progress.total = sum(i.size or 0 for i, _ in todo)
    try:
        from .hardware import free_disk_gb

        need = bytes_needed([i for i, _ in todo], [d for _, d in todo])
        if todo:
            free = free_disk_gb(todo[0][1].parent)
            if need > free * 1024**3:
                raise NotEnoughDisk(f"Not enough disk space: {need / 1024**3:.1f} GB needed, {free:.1f} GB free.")
        finished = 0
        for item, dest in todo:
            with progress.lock:
                progress.current = item.file
            log(f"Downloading {item.file}")

            def on_bytes(done, reset=False, base=finished):
                with progress.lock:
                    progress.done = base + done

            download_item(item, dest, token, on_bytes)
            finished += item.size or 0
            log(f"Downloaded and verified {item.file}")
        with progress.lock:
            progress.state, progress.current = "done", ""
    except Exception as exc:
        log(f"Download failed: {exc}")
        with progress.lock:
            progress.state, progress.error = "error", str(exc)
        raise
