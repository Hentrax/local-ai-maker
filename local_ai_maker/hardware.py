"""GPU, RAM and disk checks against a template's `requires.hardware`."""
from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Gpu:
    name: str
    vram_mb: int


def parse_nvidia_smi(text: str) -> list[Gpu]:
    """Parse `--query-gpu=name,memory.total --format=csv,noheader,nounits`."""
    gpus = []
    for line in text.splitlines():
        line = line.strip()
        if not line or "," not in line:
            continue
        name, _, mem = line.rpartition(",")
        try:
            gpus.append(Gpu(name.strip(), int(float(mem.strip()))))
        except ValueError:
            continue
    return gpus


def detect_gpus() -> list[Gpu]:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_nvidia_smi(out.stdout) if out.returncode == 0 else []


def ram_gb() -> float:
    import psutil

    return psutil.virtual_memory().total / 1024**3


def free_disk_gb(path: str | Path) -> float:
    p = Path(path) if path else Path.cwd()
    while not p.exists() and p != p.parent:
        p = p.parent
    return shutil.disk_usage(p).free / 1024**3


def compare(required: dict, gpus: list[Gpu], ram: float, free_disk: float) -> list[str]:
    """Readable problems; an empty list means the machine is fine.

    VRAM is compared in decimal GB (a "12 GB" card reports about 12 288 MiB).
    """
    problems = []
    if not gpus:
        problems.append("No Nvidia GPU detected (nvidia-smi found nothing).")
    else:
        need = required.get("vram_gb")
        best = max(g.vram_mb for g in gpus)
        if need and best < need * 1000:
            problems.append(f"Not enough VRAM: {best / 1024:.1f} GB found, {need} GB required.")
    need_ram = required.get("ram_gb")
    if need_ram and ram < need_ram * 0.9:
        problems.append(f"Not enough RAM: {ram:.0f} GB found, {need_ram} GB required.")
    need_disk = required.get("disk_gb")
    if need_disk and free_disk < need_disk:
        problems.append(f"Not enough free disk space: {free_disk:.0f} GB free, about {need_disk} GB needed.")
    return problems


def check(required: dict, models_dir: str) -> tuple[list[str], dict]:
    gpus, ram, free = detect_gpus(), ram_gb(), free_disk_gb(models_dir)
    info = {"gpus": [{"name": g.name, "vram_mb": g.vram_mb} for g in gpus],
            "ram_gb": round(ram, 1), "free_disk_gb": round(free, 1)}
    return compare(required, gpus, ram, free), info
