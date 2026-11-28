"""ComfyUI: launch our own instance (or reuse one the user opened), stop only ours."""
from __future__ import annotations

import requests

from . import procs
from .journal import log


def build_command(comfy_python: str, port: int) -> list[str]:
    return [comfy_python, "main.py", "--listen", "127.0.0.1", "--port", str(port)]


def is_up(port: int) -> bool:
    try:
        return requests.get(f"http://127.0.0.1:{port}/system_stats", timeout=2).status_code == 200
    except requests.RequestException:
        return False


class ComfyServer:
    def __init__(self, settings):
        self.settings = settings
        self.port = settings.comfy_port
        self.proc = None
        self.owned = False

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self, timeout: float = 300) -> None:
        if self.settings.reuse_comfy and is_up(self.port):
            log(f"Reusing the ComfyUI already open on port {self.port} (it will be left running)")
            return
        self.port = procs.free_port()
        log(f"Starting ComfyUI on port {self.port}")
        self.proc = procs.spawn(build_command(self.settings.comfyui_python, self.port),
                                cwd=self.settings.comfyui_dir)
        self.owned = True
        try:
            procs.wait_http(self.base_url + "/system_stats", timeout, self.proc)
        except Exception:
            self.stop()
            raise

    def stop(self) -> None:
        if self.owned:
            procs.stop(self.proc)
        self.proc, self.owned = None, False

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()
