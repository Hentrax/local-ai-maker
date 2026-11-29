"""ComfyUI: launch our own instance (or reuse one the user opened), stop only ours."""
from __future__ import annotations

import requests

from . import procs
from .journal import log
from .settings import server_log_path


_OWNED = {"--listen", "--port"}      # set here, never taken from a template


def build_command(comfy_python: str, port: int, extra=()) -> list[str]:
    """`extra`: the launch arguments the template was tested with (`requires.stack.comfyui_args`),
    minus the options we set ourselves."""
    args, skip = [], False
    for a in extra or ():
        if skip:
            skip = False
            continue
        if a in _OWNED:
            skip = True
            continue
        args.append(str(a))
    return [comfy_python, "main.py", "--listen", "127.0.0.1", "--port", str(port), *args]


def is_up(port: int) -> bool:
    try:
        return requests.get(f"http://127.0.0.1:{port}/system_stats", timeout=2).status_code == 200
    except requests.RequestException:
        return False


class ComfyServer:
    def __init__(self, settings, extra_args=()):
        self.settings = settings
        self.extra_args = list(extra_args or ())
        self.port = settings.comfy_port
        self.proc = None
        self.owned = False
        self.log_file = server_log_path("comfyui")

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self, timeout: float = 300) -> None:
        if self.settings.reuse_comfy and is_up(self.port):
            log(f"Reusing the ComfyUI already open on port {self.port} (it will be left running)")
            return
        self.port = procs.free_port()
        log(f"Starting ComfyUI on port {self.port} {' '.join(self.extra_args)}".rstrip())
        self.proc = procs.spawn(build_command(self.settings.comfyui_python, self.port, self.extra_args),
                                cwd=self.settings.comfyui_dir, log_file=self.log_file)
        self.owned = True
        try:
            procs.wait_http(self.base_url + "/system_stats", timeout, self.proc)
        except Exception:
            self.stop()
            procs.log_tail(self.log_file)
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
