"""Generation of one publication from a template.

The real implementation (prompt writing, workflow filling, montage) comes from
the shared package. Until it is copied into `shared/`, `run` refuses cleanly.
"""
from __future__ import annotations

from typing import Callable

Progress = Callable[[str, float], None]   # (step label, fraction 0..1)


def run(doc: dict, settings, progress: Progress) -> dict:
    """Generate one publication; returns {"files": [...], "caption": "..."}.

    Will: write the text with llama-server, render image/video/music with
    ComfyUI, assemble with ffmpeg, save into settings.output_dir. Never posts.
    """
    raise NotImplementedError("pipeline arrives with the shared package")
