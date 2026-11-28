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


class ComfyRunner:
    """Talks to a ComfyUI we (or the user) started, through the shared `generation.comfy_client`."""

    timeout_s = 1800      # set per kind of generation by the pipeline (image, video, music)

    def __init__(self, base_url: str, comfy_dir: str, stop: threading.Event | None = None, proc=None):
        self.base_url = base_url
        self.comfy_dir = comfy_dir
        self.stop = stop or threading.Event()
        self.proc = proc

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

        prompt_id = comfy_client.post_prompt(self.base_url, workflow)
        log(f"Workflow sent to ComfyUI ({stem})")
        if not self._wait(prompt_id):
            return []
        files = self._history_files(prompt_id, stem)
        if not files:        # older ComfyUI: no usable /history outputs
            files = sorted(glob.glob(os.path.join(self.output_dir, glob.escape(stem) + "*")),
                           key=os.path.getmtime)
        return files
