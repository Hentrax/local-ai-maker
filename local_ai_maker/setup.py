"""The installation assistant: what is missing, what it is for, and whether this machine can run it."""
from __future__ import annotations

from pathlib import Path

from . import installer_run
from . import settings as _settings

# What the user sees for each component the assistant installs (the installer's step ids).
COMPONENTS = {
    "comfyui": {
        "name": "ComfyUI",
        "purpose": "The engine that generates the images, the videos and the music.",
    },
    "comfyui-env": {
        "name": "ComfyUI environment",
        "purpose": "The libraries ComfyUI runs on: PyTorch for your Nvidia card (CUDA), SageAttention for speed, "
                   "and the other pinned dependencies.",
    },
    "llamacpp": {
        "name": "llama.cpp",
        "purpose": "The engine that writes the text: the caption, the slides, the prompts for the images.",
    },
    "ffmpeg": {
        "name": "ffmpeg",
        "purpose": "The tool that assembles the video, adds the music and renders the slides.",
    },
}
ORDER = list(COMPONENTS)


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
    rows.append(check_row("Free disk space", f"{free:.0f} GB", f"{need.get('disk_gb', 0)} GB + models",
                          free >= need.get("disk_gb", 0)))
    return rows


def _driver_ok(have: str, want: str) -> bool:
    def parts(v: str) -> list[int]:
        return [int(p) if p.isdigit() else 0 for p in v.split(".")]
    return not want or parts(have) >= parts(want)


def verdict(machine: dict) -> dict:
    problems = machine.get("problems") or []
    if not problems:
        return {"level": "ok", "title": "This computer can run Local AI Maker.",
                "detail": "Everything the engines need is there."}
    return {"level": "blocked", "title": "This computer does not meet the requirements.",
            "detail": problems[0] + (" You can try anyway: some templates may run, slowly or not at all."
                                     if len(problems) == 1 else " You can try anyway."),
            "problems": problems}


def build(status: dict | None, settings: _settings.Settings, error: str = "") -> dict:
    """What the setup screen shows. `status` is the installer's `status --json` (None when unavailable)."""
    base = {"mode": "installer", "needs_setup": False, "components": [], "machine": None, "verdict": None,
            "total_bytes": 0, "error": error}
    if settings.own_engines:
        return {**base, "mode": "own"}
    if status is None:
        installer_known = bool(settings.installer) and Path(settings.installer).is_file()
        # running from source, or the installer was moved: the paths of the settings screen decide
        return {**base, "mode": "installer" if installer_known else "source"}
    comps = []
    for c in status.get("components") or []:
        meta = COMPONENTS.get(c["id"])
        if not meta:
            continue
        comps.append({"id": c["id"], "name": meta["name"], "purpose": meta["purpose"], "version": c.get("version", ""),
                      "size": c.get("size", 0), "state": "done" if c.get("state") == "ok" else "todo"})
    comps.sort(key=lambda c: ORDER.index(c["id"]))
    machine = status.get("machine") or {}
    todo = [c for c in comps if c["state"] == "todo"]
    return {**base, "components": comps, "needs_setup": bool(todo), "machine": {"rows": hardware_rows(machine)},
            "verdict": verdict(machine), "total_bytes": sum(c["size"] for c in todo),
            "stack": status.get("stack"), "installed": status.get("installed", False)}


def install_argv(settings: _settings.Settings, ids: list[str], force: bool) -> list[str]:
    """`installer install --json --only ...` for the components to install."""
    argv = installer_run.installer_argv(settings) + ["install", "--json", "--no-pause", "--no-shortcut",
                                                     "--only", ",".join(ids)]
    return argv + (["--force"] if force else [])


def fetch_argv(settings: _settings.Settings, manifest: str) -> list[str]:
    return installer_run.installer_argv(settings) + ["fetch", "--json", "--no-pause", "--manifest", manifest]
