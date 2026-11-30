"""Runs `installer.exe` in machine mode (--json) and follows its events.

The installer prints one JSON object per line on stdout (step_start, progress, log, step_done,
step_skipped, error, done). A `Job` turns that stream into a state the pages can poll: one entry per
step (a component to install, or a model file to download), its bytes, speed and time left.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

from . import settings as _settings
from .journal import log, redact

STATUS_TIMEOUT_S = 90
SMOOTHING = 0.3          # weight of the newest speed sample


class InstallerMissing(RuntimeError):
    pass


def installer_argv(settings: _settings.Settings) -> list[str]:
    """The command that starts the installer (replaced in tests)."""
    path = settings.installer
    if not path or not Path(path).is_file():
        raise InstallerMissing("installer.exe was not found next to the application.")
    return [path]


def _flags() -> int:
    return subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def read_status(settings: _settings.Settings) -> dict:
    """`installer status --json`: the machine and the state of every component."""
    argv = installer_argv(settings) + ["status", "--json", "--no-pause"]
    try:
        out = subprocess.run(argv, capture_output=True, text=True, timeout=STATUS_TIMEOUT_S,
                             creationflags=_flags(), encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"Could not run the installer: {exc}") from exc
    for line in reversed(out.stdout.splitlines()):
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("event") == "status":
            return data
        if isinstance(data, dict) and data.get("event") == "error":
            raise RuntimeError(data.get("message") or "The installer reported an error.")
    raise RuntimeError("The installer did not answer (see install.log).")


class Job:
    """State of one installer run. Thread-safe: `apply` from the reader thread, `snapshot` from the pages."""

    def __init__(self, kind: str = "install"):
        self.kind = kind
        self.lock = threading.Lock()
        self.reset([])

    def reset(self, planned: list[dict]) -> None:
        """`planned`: [{"id", "title", "size"}] known before the run starts (sizes for the bars)."""
        with self.lock:
            self.state = "idle"                    # idle | running | done | error | stopped
            self.error: dict | None = None
            self.log: deque[str] = deque(maxlen=400)
            self.order = [p["id"] for p in planned]
            self.steps = {p["id"]: {"id": p["id"], "title": p.get("title", p["id"]), "state": "pending",
                                    "size": int(p.get("size") or 0), "done": 0, "total": int(p.get("size") or 0),
                                    "speed": 0.0, "eta_s": None, "label": "", "_base": 0, "_label": ""}
                          for p in planned}
            self.started = 0.0
            self.current = ""

    # --- events from the installer ---
    def apply(self, ev: dict) -> None:
        kind = ev.get("event")
        with self.lock:
            if kind == "log":
                self.log.append(redact(str(ev.get("message", ""))))
            elif kind == "step_start":
                step = self._step(ev.get("id", ""), ev.get("title"))
                step.update(state="running", done=0, speed=0.0, eta_s=None, _base=0, _label="", _moved=time.time())
                self.current = step["id"]
            elif kind == "progress":
                self._progress(ev)
            elif kind == "step_done":
                step = self._step(ev.get("id", ""))
                step.update(state="done", eta_s=0, speed=0.0)
                if step["size"]:
                    step["done"] = step["total"] = step["size"]
            elif kind == "step_skipped":
                step = self._step(ev.get("id", ""))
                step.update(state="skipped", eta_s=0, speed=0.0)
                if step["size"]:
                    step["done"] = step["total"] = step["size"]
            elif kind == "file_failed":            # one model file not downloaded; the others go on
                step = self._step(ev.get("id", ""))
                step.update(state="error", eta_s=0, speed=0.0, reason=str(ev.get("reason", "error")),
                            message=redact(str(ev.get("message", ""))), page=str(ev.get("page", "")))
            elif kind == "error":
                step = self.steps.get(ev.get("id") or self.current)
                if step and step["state"] == "running":     # a finished step keeps its own outcome
                    step["state"] = "error"
                self.error = {"message": redact(str(ev.get("message", "The installer failed."))),
                              "hint": redact(str(ev.get("hint", ""))), "id": ev.get("id") or self.current}
                self.state = "error"
            elif kind == "done":
                if self.state != "error":
                    self.state = "done"

    def _step(self, sid: str, title: str | None = None) -> dict:
        if sid not in self.steps:                  # a step the plan did not know (a model file)
            self.steps[sid] = {"id": sid, "title": title or sid, "state": "pending", "size": 0, "done": 0,
                               "total": 0, "speed": 0.0, "eta_s": None, "label": "", "_base": 0, "_label": ""}
            self.order.append(sid)
        if title:
            self.steps[sid]["title"] = title
        return self.steps[sid]

    def _progress(self, ev: dict) -> None:
        step = self._step(ev.get("id") or self.current or "?")
        step["_moved"] = time.time()
        label, done, total = str(ev.get("label", "")), int(ev.get("done") or 0), int(ev.get("total") or 0)
        if step["_label"] and label != step["_label"]:
            step["_base"] += step["_last_total"]  # the previous file of this step is finished
        step["_label"], step["_last_total"] = label, total
        whole = step["_base"] + done
        step["label"] = label
        # a step with several downloads: the bar is bytes of every file done over the step's pinned size
        step["total"] = max(step["size"], step["_base"] + total)
        step["done"] = min(whole, step["total"] - 1) if step["total"] else whole
        speed = float(ev.get("speed") or 0)
        if speed > 0:
            step["speed"] = speed if not step["speed"] else SMOOTHING * speed + (1 - SMOOTHING) * step["speed"]
            step["eta_s"] = max(0, (step["total"] - step["done"]) / step["speed"])

    # --- what the pages read ---
    def snapshot(self) -> dict:
        with self.lock:
            now = time.time()
            steps = [{**{k: v for k, v in self.steps[i].items() if not k.startswith("_")},
                      # seconds without a byte of progress: a running step that stays quiet is unpacking
                      "quiet_s": now - self.steps[i]["_moved"] if self.steps[i].get("_moved") else 0}
                     for i in self.order]
            total = sum(s["size"] or s["total"] for s in steps if s["state"] != "skipped")
            done = sum((s["size"] or s["total"]) if s["state"] == "done" else s["done"]
                       for s in steps if s["state"] != "skipped")
            speeds = [s["speed"] for s in steps if s["state"] == "running" and s["speed"]]
            eta = None
            if self.state == "running" and speeds and total:
                eta = max(0.0, (total - done) / sum(speeds))
            return {"kind": self.kind, "state": self.state, "error": self.error, "steps": steps,
                    "done": done, "total": total, "eta_s": eta, "log": list(self.log), "current": self.current,
                    "elapsed_s": (time.time() - self.started) if self.started else 0}


class Runner:
    """Starts the installer for a `Job` and follows its stdout in a thread."""

    def __init__(self, job: Job):
        self.job = job
        self.proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def busy(self) -> bool:
        """Running and not yet ended: after its last event the installer still takes a moment to close."""
        with self.job.lock:
            ended = self.job.state in ("done", "error", "stopped")
        return self.running and not ended

    def start(self, argv: list[str], planned: list[dict], env_extra: dict | None = None) -> None:
        if self.busy:
            return
        if self.running:                       # the previous run has ended and is closing: let it close
            self._thread.join(10)
            if self.running:
                return
        self.job.reset(planned)
        with self.job.lock:
            self.job.state, self.job.started = "running", time.time()
        env = dict(os.environ)
        env.update(env_extra or {})
        safe = " ".join(argv)
        log(f"Running: {safe}")
        try:
            self.proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                                         creationflags=_flags(), encoding="utf-8", errors="replace", bufsize=1)
        except OSError as exc:
            self.job.apply({"event": "error", "message": f"Could not start the installer: {exc}"})
            return
        self._thread = threading.Thread(target=self._follow, args=(self.proc,), daemon=True)
        self._thread.start()

    def _follow(self, proc: subprocess.Popen) -> None:
        seen_end = False
        for line in proc.stdout:
            line = line.rstrip("\r\n")
            if not line:
                continue
            try:
                ev = json.loads(line)
                if not isinstance(ev, dict):
                    raise ValueError
            except ValueError:
                ev = {"event": "log", "message": line}
            if ev.get("event") in ("done", "error"):
                seen_end = True
            if ev.get("event") == "log":
                log(str(ev.get("message", "")))
            self.job.apply(ev)
        code = proc.wait()
        with self.job.lock:
            stopped = self.job.state == "stopped"
        if not seen_end and not stopped:
            self.job.apply({"event": "error", "message": f"The installer stopped unexpectedly (code {code}).",
                            "hint": "Press Retry: it resumes where it stopped."})

    def stop(self) -> None:
        """Interrupt the run. Downloads are resumable: Retry continues where it stopped."""
        proc = self.proc
        if proc is None or proc.poll() is not None:
            return
        with self.job.lock:
            self.job.state = "stopped"
        from . import procs

        procs.stop(proc, grace=5)

    def wait(self, timeout: float = 30) -> None:
        if self._thread:
            self._thread.join(timeout)
