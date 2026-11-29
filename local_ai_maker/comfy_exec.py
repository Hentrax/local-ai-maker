"""Runs one ComfyUI workflow and returns the files it wrote.

The shared package's cores call `execute(workflow, stem) -> [paths]`: send the workflow, wait for the
end of the execution, return the output files whose name starts with `stem` (an empty list when ComfyUI
failed or timed out). Nothing here starts or stops ComfyUI: see `comfy_server.ComfyServer`.
"""
from __future__ import annotations

import glob
import os
import threading
import time

import requests

from .journal import log


class Cancelled(Exception):
    """The user pressed Stop."""


# What we tell the user, by cause. The technical lines stay in the journal.
PLAIN = {
    "ram": ("The computer ran out of memory (RAM) while loading the models. Close other programs and "
            "try again; if it fails again, this template needs more RAM than this computer has."),
    "vram": ("The graphics card ran out of memory (VRAM). Close other programs that use it (games, "
             "video, other AI tools) and try again."),
    "crash": ("ComfyUI stopped suddenly. The most common cause is the computer running out of memory "
              "(RAM) while loading the models: close other programs and try again."),
    # Windows error 1455: RAM + paging file (the "virtual memory") is used up, whatever the RAM.
    "pagefile": ("Windows ran out of virtual memory (the RAM plus the paging file) while loading the models. "
                 "Let Windows manage the paging file, or set it to at least 64 GB: search Windows for "
                 "\"Adjust the appearance and performance of Windows\", tab Advanced, Virtual memory, Change. "
                 "Then try again."),
}

_VRAM_SIGNS = ("cuda out of memory", "cuda error: out of memory", "allocation on device",
               "torch.outofmemoryerror", "cudaerrormemoryallocation")
# The text of error 1455 is in the language of Windows: the code is the reliable part.
_PAGEFILE_SIGNS = ("os error 1455", "error 1455", "winerror 1455", "paging file")
_RAM_SIGNS = ("defaultcpuallocator", "unable to allocate", "memoryerror", "not enough memory", "bad_alloc")


def memory_problem(text: str) -> str | None:
    """`"vram"`, `"pagefile"`, `"ram"` or None, read from a ComfyUI error message or the end of its output."""
    t = (text or "").lower()
    if any(s in t for s in _VRAM_SIGNS):      # before RAM: "OutOfMemoryError" contains "memoryerror"
        return "vram"
    if any(s in t for s in _PAGEFILE_SIGNS):
        return "pagefile"
    if any(s in t for s in _RAM_SIGNS):
        return "ram"
    return None


class ComfyRunner:
    """Talks to a ComfyUI we (or the user) started, through the shared `generation.comfy_client`."""

    timeout_s = 1800      # set per kind of generation by the pipeline (image, video, music)

    def __init__(self, base_url: str, comfy_dir: str, stop: threading.Event | None = None, proc=None,
                 log_file=None):
        self.base_url = base_url
        self.comfy_dir = comfy_dir
        self.stop = stop or threading.Event()
        self.proc = proc
        self.log_file = log_file      # ComfyUI's own output, when we started it
        self.failure = ""             # why the last execute returned nothing, in plain words

    @property
    def input_dir(self) -> str:
        return os.path.join(self.comfy_dir, "input")

    @property
    def output_dir(self) -> str:
        return os.path.join(self.comfy_dir, "output")

    def interrupt(self) -> None:
        try:
            requests.post(self.base_url + "/interrupt", timeout=5)
        except requests.RequestException:
            pass

    def _wait(self, prompt_id: str) -> bool:
        from generation import comfy_client

        deadline = time.time() + self.timeout_s
        while True:
            if self.stop.is_set():
                self.interrupt()
                raise Cancelled()
            done = comfy_client.wait_comfyui_prompt_done(self.base_url, prompt_id, timeout_s=3, proc=self.proc)
            if done is not None:
                return done
            if time.time() > deadline:
                log(f"ComfyUI did not finish within {self.timeout_s}s: interrupted.")
                self.interrupt()
                return False

    def failure_text(self, what: str) -> str:
        """The error shown to the user when a step got nothing back: what is missing, then why."""
        return f"ComfyUI did not return {what}." + (f" {self.failure}" if self.failure else "")

    def _explain(self, prompt_id: str) -> None:
        """Find why ComfyUI returned nothing (it stopped, or a node raised an error): the technical
        detail goes to the journal, a plain sentence to `self.failure`."""
        from . import procs

        if self.proc is not None and self.proc.poll() is not None:
            log(f"ComfyUI stopped (exit code {self.proc.returncode}) while running the workflow.")
            lines = procs.tail(self.log_file, 40)
            procs.log_tail(self.log_file)
            self.failure = PLAIN[memory_problem("\n".join(lines)) or "crash"]
            return
        try:
            entry = requests.get(f"{self.base_url}/history/{prompt_id}", timeout=10).json().get(prompt_id) or {}
        except (requests.RequestException, ValueError):
            return
        for message in (entry.get("status") or {}).get("messages") or []:
            if not (isinstance(message, list) and len(message) == 2 and message[0] == "execution_error"):
                continue
            data = message[1] if isinstance(message[1], dict) else {}
            kind = str(data.get("exception_type") or "error")
            text = " ".join(str(data.get("exception_message") or "").split())[:500]
            log(f"ComfyUI error in node {data.get('node_type') or '?'} ({data.get('node_id') or '?'}): "
                f"{kind}: {text}")
            problem = memory_problem(f"{kind} {text}")
            self.failure = PLAIN[problem] if problem else f"ComfyUI reported: {text or kind}"

    def _history_files(self, prompt_id: str, stem: str) -> list[str]:
        try:
            entry = requests.get(f"{self.base_url}/history/{prompt_id}", timeout=10).json().get(prompt_id) or {}
        except (requests.RequestException, ValueError):
            return []
        found = []
        for node in (entry.get("outputs") or {}).values():
            for items in node.values():
                if not isinstance(items, list):
                    continue
                for item in items:
                    if isinstance(item, dict) and item.get("type") == "output" and item.get("filename"):
                        path = os.path.join(self.output_dir, item.get("subfolder") or "", item["filename"])
                        if os.path.basename(path).startswith(stem) and os.path.isfile(path):
                            found.append(path)
        return found

    def execute(self, workflow: dict, stem: str) -> list[str]:
        from generation import comfy_client

        self.failure = ""
        prompt_id = comfy_client.post_prompt(self.base_url, workflow)
        log(f"Workflow sent to ComfyUI ({stem})")
        if not self._wait(prompt_id):
            self._explain(prompt_id)
            return []
        files = self._history_files(prompt_id, stem)
        if not files:        # older ComfyUI: no usable /history outputs
            files = sorted(glob.glob(os.path.join(self.output_dir, glob.escape(stem) + "*")),
                           key=os.path.getmtime)
        return files
