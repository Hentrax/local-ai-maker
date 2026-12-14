"""Builds the reader wheel of a release, with `shared/` copied inside the package.

Usage: python scripts/build_wheel.py <output folder>   (Python 3.11 or newer)
Prints the wheel path, its sha256 and its size: they go into installer/stack.json -> "reader".
"""
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INSIDE = ROOT / "local_ai_maker" / "shared"


def main() -> None:
    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if INSIDE.exists():
        shutil.rmtree(INSIDE)
    shutil.copytree(ROOT / "shared", INSIDE, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    try:
        for d in (ROOT / "build",):
            shutil.rmtree(d, ignore_errors=True)
        subprocess.run([sys.executable, "-m", "pip", "wheel", str(ROOT), "--no-deps", "-w", str(out)],
                       check=True)
    finally:
        shutil.rmtree(INSIDE, ignore_errors=True)
    wheel = max(out.glob("local_ai_maker-*.whl"), key=lambda p: p.stat().st_mtime)
    data = wheel.read_bytes()
    print(wheel)
    print(hashlib.sha256(data).hexdigest())
    print(len(data))


if __name__ == "__main__":
    main()
