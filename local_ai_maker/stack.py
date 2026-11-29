"""Installed ComfyUI / llama.cpp versions compared with `requires.stack`.

Informative only: nothing is ever updated automatically.
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class StackStatus:
    name: str
    required: str
    installed: str
    status: str          # "up to date" | "different" | "unknown"


def parse_comfy_required(text: str) -> tuple[str, str]:
    """'5f0d863 (2026-11-27)' -> ('5f0d863', '2026-11-27')."""
    m = re.match(r"\s*([0-9a-fA-F]{4,40})\s*(?:\((.*?)\))?", text or "")
    return (m.group(1).lower(), m.group(2) or "") if m else ("", "")


def parse_llama_build(text: str) -> str:
    """'version: 12418 (abc1234)' -> '12418'."""
    m = re.search(r"version:\s*(\d+)", text or "") or re.search(r"\bb?(\d{3,})\b", text or "")
    return m.group(1) if m else ""


def _run(cmd: list[str], cwd: str | None = None) -> str:
    # git must read the repository in `cwd`, never one named by the caller's GIT_DIR (a git hook sets it)
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=20, cwd=cwd, env=env)
    except (OSError, subprocess.SubprocessError):
        return ""
    return (out.stdout + out.stderr).strip() if out.returncode == 0 else ""


def installed_comfyui(comfy_dir: str) -> tuple[str, str]:
    """(short commit, date) of the ComfyUI checkout, or ('', '')."""
    if not comfy_dir or not Path(comfy_dir).is_dir():
        return "", ""
    commit = _run(["git", "rev-parse", "--short", "HEAD"], comfy_dir).splitlines()
    date = _run(["git", "log", "-1", "--format=%cs"], comfy_dir).splitlines()
    return (commit[0] if commit else ""), (date[0] if date else "")


def installed_llama_build(llama_server: str) -> str:
    if not llama_server or not Path(llama_server).is_file():
        return ""
    return parse_llama_build(_run([llama_server, "--version"]))


def compare_comfy(required: str, commit: str, date: str) -> StackStatus:
    req_commit, req_date = parse_comfy_required(required)
    shown = f"{commit} ({date})" if commit else ""
    if not commit:
        status = "unknown"
    elif req_commit and (commit.lower().startswith(req_commit) or req_commit.startswith(commit.lower())):
        status = "up to date"
    else:
        status = "different"
    return StackStatus("ComfyUI", required, shown, status)


def compare_build(name: str, required: str, installed: str) -> StackStatus:
    if not installed:
        status = "unknown"
    else:
        status = "up to date" if str(required).strip() == installed else "different"
    return StackStatus(name, str(required), installed, status)


def check(requires_stack: dict, settings) -> list[StackStatus]:
    out = []
    stack = requires_stack or {}
    if stack.get("comfyui"):
        commit, date = installed_comfyui(settings.comfyui_dir)
        out.append(compare_comfy(stack["comfyui"], commit, date))
    if stack.get("llamacpp"):
        out.append(compare_build("llama.cpp", stack["llamacpp"], installed_llama_build(settings.llama_server)))
    for node in stack.get("custom_nodes") or []:
        repo = node.get("repo", "")
        folder = Path(settings.comfyui_dir or ".") / "custom_nodes" / repo.rstrip("/").split("/")[-1].removesuffix(".git")
        commit = ""
        if folder.is_dir():
            commit = (_run(["git", "rev-parse", "HEAD"], str(folder)).splitlines() or [""])[0]
        want = node.get("commit", "")
        status = "unknown" if not commit else ("up to date" if want and commit.startswith(want[:7]) else "different")
        out.append(StackStatus(f"custom node {folder.name}", want[:7], commit[:7], status))
    return out
