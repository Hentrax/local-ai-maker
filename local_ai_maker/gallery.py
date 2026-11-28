"""The generated publications, read from the output folder: output/<template>/<stamp>[-NN]/.

Each folder holds the media, `caption.txt`, `story.json`, `log.txt` and, for a failure, `error.txt`.
Nothing here writes or posts anything.
"""
from __future__ import annotations

import mimetypes
import re
from datetime import datetime
from pathlib import Path

VIDEO = {".mp4", ".webm", ".mov"}
IMAGE = {".png", ".jpg", ".jpeg", ".webp"}
STAMP = re.compile(r"^(\d{8})-(\d{6})")


def parse_stamp(name: str) -> datetime | None:
    m = STAMP.match(name)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
    except ValueError:
        return None


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def media_of(folder: Path) -> list[dict]:
    """What to show, in order: the video if there is one, else the slides (an animated first slide
    replaces its still), else the image."""
    files = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in VIDEO | IMAGE)
    names = {p.name for p in files}
    if "video.mp4" in names:
        chosen = [p for p in files if p.name == "video.mp4"]
    elif any(n.startswith("slide_") for n in names):
        slides = [p for p in files if p.name.startswith("slide_")]
        stills = {p.stem: p for p in slides if p.suffix.lower() in IMAGE}
        chosen = []
        for p in slides:
            if p.suffix.lower() in VIDEO:
                stills.pop(p.stem, None)
                chosen.append(p)
        chosen = sorted(chosen + list(stills.values()), key=lambda p: p.stem)
    else:
        chosen = [p for p in files if p.suffix.lower() in IMAGE and p.name == "image.png"] or \
                 [p for p in files if p.suffix.lower() in IMAGE]
    return [{"name": p.name, "kind": "video" if p.suffix.lower() in VIDEO else "image"} for p in chosen]


def publication(output_dir: Path, folder: Path) -> dict:
    rel = folder.relative_to(output_dir).as_posix()
    created = parse_stamp(folder.name) or datetime.fromtimestamp(folder.stat().st_mtime)
    error = _read(folder / "error.txt").strip()
    caption = _read(folder / "caption.txt")
    media = media_of(folder)
    state = "error" if error or (not media and not caption) else "done"
    return {"id": rel, "template": folder.parent.name, "created": created.isoformat(timespec="seconds"),
            "state": state, "caption": caption, "error": error, "media": media,
            "url_prefix": "/media/" + rel}


def list_publications(output_dir: str | Path) -> list[dict]:
    """Newest first. A folder that is not a publication (no media, no caption, no log) is ignored."""
    root = Path(output_dir) if output_dir else None
    if root is None or not root.is_dir():
        return []
    out = []
    for tpl in root.iterdir():
        if not tpl.is_dir():
            continue
        for folder in tpl.iterdir():
            if not folder.is_dir() or folder.name == "work":
                continue
            if not any((folder / n).exists() for n in ("caption.txt", "error.txt", "log.txt")) and not media_of(folder):
                continue
            try:
                out.append(publication(root, folder))
            except OSError:
                continue
    out.sort(key=lambda p: (p["created"], p["id"]), reverse=True)
    return out


def resolve(output_dir: str | Path, rel: str) -> Path | None:
    """The file under the output folder, or None (never outside it)."""
    if not output_dir or not rel:
        return None
    root = Path(output_dir).resolve()
    try:
        target = (root / rel).resolve()
        target.relative_to(root)
    except (ValueError, OSError):
        return None
    return target if target.is_file() else None


def content_type(path: Path) -> str:
    return mimetypes.guess_type(path.name)[0] or "application/octet-stream"
