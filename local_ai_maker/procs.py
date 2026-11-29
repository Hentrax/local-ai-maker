"""Small helpers shared by the two servers we launch ourselves."""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import requests


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def spawn(cmd: list[str], cwd: str | None = None, log_file: Path | None = None) -> subprocess.Popen:
    """`log_file`: where the server's own output goes (rewritten at each start), so a crash leaves
    its cause on disk. Python servers write it unbuffered and in UTF-8."""
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    if log_file is None:
        return subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=flags)
    log_file.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    with open(log_file, "wb") as out:      # the child keeps its own handle
        return subprocess.Popen(cmd, cwd=cwd, stdout=out, stderr=subprocess.STDOUT, env=env,
                                creationflags=flags)


def tail(log_file: Path | None, n: int = 8) -> list[str]:
    """The last non-empty lines of a server log ([] when there is none)."""
    if log_file is None:
        return []
    try:
        with open(log_file, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 16384))
            text = fh.read().decode("utf-8", "replace")
    except OSError:
        return []
    return [ln.rstrip() for ln in text.splitlines() if ln.strip()][-n:]


def log_tail(log_file: Path | None, n: int = 8) -> None:
    """Copy the end of a server log into the journal, after a failure."""
    from .journal import log

    lines = tail(log_file, n)
    if lines:
        log(f"Last lines of {log_file.name} ({log_file}):")
        for line in lines:
            log("  " + line)


def stop(proc: subprocess.Popen | None, grace: float = 10) -> None:
    """Stop a process WE started, and its children. Never touches anything else."""
    if proc is None or proc.poll() is not None:
        return
    import psutil

    try:
        children = psutil.Process(proc.pid).children(recursive=True)
    except psutil.Error:
        children = []
    proc.terminate()
    try:
        proc.wait(grace)
    except subprocess.TimeoutExpired:
        proc.kill()
    for child in children:
        try:
            child.kill()
        except psutil.Error:
            pass


def wait_http(url: str, timeout: float, proc: subprocess.Popen | None = None) -> None:
    """Wait for a 200 on `url`; fail early if the process we launched died."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(f"The server exited early (code {proc.returncode}).")
        try:
            if requests.get(url, timeout=2).status_code == 200:
                return
        except requests.RequestException:
            pass
        time.sleep(0.5)
    raise TimeoutError(f"No answer from {url} after {timeout:.0f}s.")
