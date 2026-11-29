"""The installation assistant: what is missing, what it is for, and whether this machine can run it."""
from __future__ import annotations

import os
from pathlib import Path

from . import installer_run
from . import settings as _settings

# What the user sees: one line per engine, named by what it does. `steps` are the installer's step ids.
COMPONENTS = {
    # Windows usually has it already (games and drivers bring it); otherwise Windows asks for permission.
    "system": {"name": "Windows libraries (Microsoft Visual C++)", "steps": ["vcredist"]},
    "text": {"name": "Text (llama.cpp)", "steps": ["llamacpp"]},
    "engine": {"name": "Images, video & music (ComfyUI)", "steps": ["comfyui", "comfyui-env"]},
    "editing": {"name": "Editing (ffmpeg)", "steps": ["ffmpeg"]},
}
ORDER = list(COMPONENTS)
# Test mode, for checking the whole graphical installation on a machine without the hardware
# (Windows Sandbox): the requirement screen still shows what fails, but offers to go on, and the
# installer runs with --force. Never shown to users: only this environment variable turns it on.
TEST_MODE_ENV = "LAM_TEST_IGNORE_HARDWARE"


def test_mode() -> bool:
    return os.environ.get(TEST_MODE_ENV) == "1"


VERSION_FROM = {"system": "vcredist", "text": "llamacpp", "engine": "comfyui", "editing": "ffmpeg"}


def check_row(label: str, found: str, need: str, ok: bool) -> dict:
    return {"label": label, "found": found, "need": need, "ok": ok}


def hardware_rows(machine: dict) -> list[dict]:
    """The machine as rows with a verdict each (GPU, VRAM, driver, RAM, disk)."""
    need = machine.get("need") or {}
    gpus = machine.get("gpus") or []
    best = max(gpus, key=lambda g: g["vram_gb"]) if gpus else None
    rows = []
    rows.append(check_row("Graphics card", best["name"] if best else "No Nvidia GPU found", "Nvidia GPU", bool(best)))
    if best:
        rows.append(check_row("Video memory", f"{best['vram_gb']:.1f} GB", f"{need.get('vram_gb', 0)} GB",
                              best["vram_gb"] * 1024 >= need.get("vram_gb", 0) * 1000))
        rows.append(check_row("Nvidia driver", best.get("driver") or "unknown", f"{need.get('driver', '')} or newer",
                              _driver_ok(best.get("driver", ""), need.get("driver", ""))))
    ram = machine.get("ram_gb") or 0
    rows.append(check_row("Memory (RAM)", f"{ram:.0f} GB", f"{need.get('ram_gb', 0)} GB",
                          ram >= need.get("ram_gb", 0) * 0.9))
    free = machine.get("free_gb") or 0
    rows.append(check_row("Free disk space", f"{free:.0f} GB", f"{need.get('disk_gb', 0)} GB free",
                          free >= need.get("disk_gb", 0)))
    return rows


def _driver_ok(have: str, want: str) -> bool:
    def parts(v: str) -> list[int]:
        return [int(p) if p.isdigit() else 0 for p in v.split(".")]
    return not want or parts(have) >= parts(want)


def verdict(machine: dict) -> dict:
    """`ok`, `warn` (outside the tested configuration, the install goes on) or `blocked`."""
    problems = machine.get("problems") or []
    warnings = machine.get("warnings") or []
    if problems:
        return {"level": "blocked", "title": "This computer cannot run Local AI Maker yet.",
                "detail": "The installation stops here. Fix the points below, then check again.",
                "problems": problems, "warnings": warnings}
    if warnings:
        return {"level": "warn", "title": "Your computer can run Local AI Maker.",
                "detail": "It is outside the tested configuration (Nvidia RTX 40 or 50 series).",
                "problems": [], "warnings": warnings}
    return {"level": "ok", "title": "Your computer is ready.",
            "detail": "Everything the engines need is there.", "problems": [], "warnings": []}


def build(status: dict | None, settings: _settings.Settings, error: str = "") -> dict:
    """What the setup screen shows. `status` is the installer's `status --json` (None when unavailable)."""
    base = {"mode": "installer", "needs_setup": False, "components": [], "machine": None, "verdict": None,
            "total_bytes": 0, "blocked": False, "error": error}
    if settings.own_engines:
        return {**base, "mode": "own"}
    if status is None:
        installer_known = bool(settings.installer) and Path(settings.installer).is_file()
        # running from source, or the installer was moved: the paths of the settings screen decide
        return {**base, "mode": "installer" if installer_known else "source"}
    by_step = {c["id"]: c for c in status.get("components") or []}
    comps = []
    for gid in ORDER:
        meta = COMPONENTS[gid]
        steps = [by_step[i] for i in meta["steps"] if i in by_step]
        if len(steps) != len(meta["steps"]):
            continue
        version = by_step[VERSION_FROM[gid]].get("version", "")
        comps.append({"id": gid, "name": meta["name"], "version": version,
                      "size": sum(c.get("size", 0) for c in steps),
                      "steps": [{"id": c["id"], "size": c.get("size", 0), "state": "done" if c.get("state") == "ok" else "todo"}
                                for c in steps],
                      "state": "done" if all(c.get("state") == "ok" for c in steps) else "todo"})
    machine = status.get("machine") or {}
    todo = [c for c in comps if c["state"] == "todo"]
    v = verdict(machine)
    return {**base, "components": comps, "needs_setup": bool(todo), "machine": {"rows": hardware_rows(machine)},
            "verdict": v, "blocked": v["level"] == "blocked", "test_mode": test_mode(),
            "total_bytes": sum(s["size"] for c in todo for s in c["steps"] if s["state"] == "todo"),
            "stack": status.get("stack"), "installed": status.get("installed", False)}


def install_argv(settings: _settings.Settings, ids: list[str], force: bool = False) -> list[str]:
    """`installer install --json --only ...` for the steps to run (`force` is for development only)."""
    argv = installer_run.installer_argv(settings) + ["install", "--json", "--no-pause", "--no-shortcut",
                                                     "--only", ",".join(ids)]
    return argv + (["--force"] if force else [])


def fetch_argv(settings: _settings.Settings, manifest: str, files: list[str] | None = None) -> list[str]:
    """`installer fetch` for the template's models (`files`: only those)."""
    argv = installer_run.installer_argv(settings) + ["fetch", "--json", "--no-pause", "--manifest", manifest]
    return argv + (["--only", ",".join(files)] if files else [])
