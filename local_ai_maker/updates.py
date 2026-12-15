"""Update notifications. Nothing is downloaded or installed here: the reader only *tells* the user
that a newer application or a newer version of a template they opened exists.

The comparison functions are pure (no network, no disk); `check` is the one place that reads the web
and the application folder. Any network failure is silent (one line in the log).
"""
from __future__ import annotations

import json
import os
import time

import requests

from . import __version__
from . import settings as _settings
from .journal import log

RELEASE_API = "https://api.github.com/repos/Hentrax/local-ai-maker/releases/latest"
TEMPLATES_INDEX = "https://hentrax.github.io/local_ai/templates/index.json"
DEFAULT_PACK_URL = "https://hentrax.github.io/local_ai/"
INTERVAL_S = 24 * 3600
TIMEOUT_S = 6


# ---------- pure ----------

def parse_version(text) -> tuple[int, ...] | None:
    """`"v0.2.1"` -> (0, 2, 1); None when it is not a plain dotted number."""
    try:
        return tuple(int(p) for p in str(text).strip().lstrip("vV").split("."))
    except ValueError:
        return None


def _padded(a: tuple[int, ...], b: tuple[int, ...]):
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)), b + (0,) * (n - len(b))


def is_newer(latest, current) -> bool:
    """True when `latest` is a strictly higher version than `current` (`0.2` equals `0.2.0`)."""
    a, b = parse_version(latest), parse_version(current)
    if a is None or b is None:
        return False
    a, b = _padded(a, b)
    return a > b


def app_update(release: dict | None, current: str = __version__) -> dict | None:
    """`{"version", "url"}` when the latest GitHub release is newer than the installed application."""
    if not isinstance(release, dict):
        return None
    tag = str(release.get("tag_name") or "")
    if not is_newer(tag, current):
        return None
    url = str(release.get("html_url") or "")
    return {"version": tag.lstrip("vV"), "url": url if url.startswith("https://") else ""}


def newer_templates(opened: dict, index: dict | None, reader_version: str = __version__) -> list[dict]:
    """The templates the user opened that the public index has in another version.

    `opened`: `{name: meta_prompt_id}`. A template is newer when the index lists its name and none of
    the listed entries has the opened `meta_prompt_id`. `needs_reader_update`: the new version
    requires a more recent application than the installed one."""
    if not isinstance(index, dict) or not isinstance(opened, dict):
        return []
    found: dict[str, list[tuple[dict, dict]]] = {}
    for pack in index.get("packs") or []:
        if not isinstance(pack, dict):
            continue
        for tpl in pack.get("templates") or []:
            if isinstance(tpl, dict) and tpl.get("name"):
                found.setdefault(tpl["name"], []).append((pack, tpl))
    out = []
    for name, local_id in opened.items():
        entries = found.get(name)
        if not entries or any(t.get("meta_prompt_id") == local_id for _, t in entries):
            continue
        pack, tpl = entries[0]
        url = str(pack.get("url") or "")
        reader_min = str(tpl.get("reader_min") or "")
        out.append({"name": name, "url": url if url.startswith("https://") else DEFAULT_PACK_URL,
                    "needs_reader_update": bool(reader_min and is_newer(reader_min, reader_version))})
    return out


def is_due(last_checked: float | None, now: float, interval: float = INTERVAL_S) -> bool:
    return not last_checked or now - last_checked >= interval or now < last_checked


def build_view(state: dict, opened: dict, reader_version: str = __version__) -> dict:
    """What the page shows, from the remembered answers of the last check."""
    return {"app": app_update(state.get("release"), reader_version),
            "templates": newer_templates(opened, state.get("index"), reader_version),
            "checked_at": state.get("checked_at") or 0}


# ---------- disk (the application folder) ----------

def _path(name: str):
    return _settings.app_dir() / name


def _read(name: str) -> dict:
    try:
        data = json.loads(_path(name).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(name: str, data: dict) -> None:
    p = _path(name)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, p)
    except OSError:
        pass


def remember_opened(doc: dict) -> None:
    """Keep the name and version of a template the user opened, for the update check."""
    name = doc.get("name")
    mid = (doc.get("exported_from") or {}).get("meta_prompt_id")
    if not name or not mid:
        return
    opened = _read("opened_templates.json")
    if opened.get(name) != mid:
        opened[name] = mid
        _write("opened_templates.json", opened)


def opened_templates() -> dict:
    return _read("opened_templates.json")


# ---------- network ----------

def _get_json(url: str):
    resp = requests.get(url, timeout=TIMEOUT_S, headers={"Accept": "application/json"})
    resp.raise_for_status()
    return resp.json()


def check(force: bool = False, now: float | None = None, fetch=_get_json) -> dict:
    """The update view. Reads the web at most once a day when the setting is on; a click (`force`) always checks.
    Returns `{"app", "templates", "checked_at", "ok"}`; `ok` is False when nothing could be read."""
    now = time.time() if now is None else now
    state = _read("updates.json")
    ok = True
    enabled = bool(_settings.load().check_updates)
    if force or (enabled and is_due(state.get("checked_at"), now)):
        ok = False
        for key, url in (("release", RELEASE_API), ("index", TEMPLATES_INDEX)):
            try:
                state[key] = fetch(url)
                ok = True
            except Exception as exc:          # noqa: BLE001 - never bother the user
                log(f"Update check ({key}) failed: {exc}")
        state["checked_at"] = now
        _write("updates.json", state)
    view = build_view(state, opened_templates())
    view["ok"] = ok
    view["enabled"] = enabled
    return view
