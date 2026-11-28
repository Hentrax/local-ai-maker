"""shared/ must match the author's pipeline it is copied from.

Runs only on the author's machine: set LAM_PROGRAM_DIR to the pipeline's folder (a local,
unversioned pre-commit hook does it). Anywhere else the test is skipped."""
import hashlib
import json
import os
import subprocess
import sys

import pytest

from local_ai_maker.shared_loader import SHARED_DIR

PROGRAM = os.environ.get("LAM_PROGRAM_DIR", "")

_EXPECTED = r"""
import hashlib, json
from core.shared_package import MODULES
from scripts.export_core import collect
print(json.dumps({p: hashlib.sha256(d).hexdigest() for p, d in collect(".", MODULES).items()}))
"""


@pytest.mark.skipif(not PROGRAM or not os.path.isdir(PROGRAM), reason="LAM_PROGRAM_DIR not set")
def test_shared_is_up_to_date_with_the_pipeline():
    out = subprocess.run([sys.executable, "-c", _EXPECTED], cwd=PROGRAM, capture_output=True,
                         text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    expected = json.loads(out.stdout)
    manifest = json.loads((SHARED_DIR / "MANIFEST.json").read_text(encoding="utf-8"))
    current = {f["path"]: f["sha256"] for f in manifest["files"]}
    stale = sorted(p for p in set(expected) | set(current) if expected.get(p) != current.get(p))
    assert not stale, ("shared/ is behind the pipeline, re-run its scripts/export_core.py: "
                       + ", ".join(stale[:10]))
