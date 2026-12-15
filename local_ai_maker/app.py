"""Local web app (FastAPI on 127.0.0.1) shown in a pywebview window."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import webbrowser
from dataclasses import asdict
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, gallery, hardware, installer_run, models, pipeline, setup, stack, template_file, updates
from .comfy_exec import Cancelled
from . import settings as _settings
from .journal import log, tail

WEB = Path(__file__).parent / "web"
CHUNK = 1024 * 512
STATUS_TTL_S = 20


class State:
    def __init__(self):
        self.doc: dict | None = None
        self.path: str = ""
        self.progress = models.Progress()
        self.gen = self.idle_gen()
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.install_job = installer_run.Job("install")
        self.install = installer_run.Runner(self.install_job)
        self.fetch_job = installer_run.Job("fetch")
        self.fetch = installer_run.Runner(self.fetch_job)
        self.status: dict | None = None
        self.status_error = ""
        self.status_at = 0.0
        self.launch_error: dict | None = None    # the .laim given at start could not be opened

    @staticmethod
    def idle_gen() -> dict:
        return {"state": "idle", "message": "", "result": None, "count": 0, "items": [], "fraction": 0.0,
                "label": ""}


def open_at_launch(state: State, path: str) -> None:
    """The template given on the command line (a double-click on a .laim file): opened before the
    window shows, or the reason it could not be, for the page to say."""
    try:
        doc = template_file.load_template(path)
    except template_file.TemplateError as exc:
        state.launch_error = {"message": str(exc), "action": exc.action}
        log(f"Could not open {path}: {exc}")
        return
    state.doc, state.path = doc, str(path)
    log(f"Opened template {doc.get('name', '')}")
    updates.remember_opened(doc)


def _gib(n) -> float | None:
    return round(n / 1024**3, 2) if n else None


def open_path(path: str) -> None:
    """Show a folder in the file manager (replaced in tests)."""
    if sys.platform == "win32":
        os.startfile(path)                          # noqa: S606 - a folder of ours, not user input
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def build_summary(doc: dict, settings: _settings.Settings, verify: bool = False) -> dict:
    """Everything the template sheet shows. `verify` also hashes present files."""
    requires = doc.get("requires") or {}
    items = models.expand_items(doc)
    token = _settings.get_hf_token()
    rows = []
    for it in items:
        dest = models.destination(settings, it) if (settings.comfy_models_dir or it.is_llm) else None
        state = models.check_state(it, dest, verify) if dest else "absent"
        rows.append({"role": it.role, "file": it.file, "size_gb": _gib(it.size), "size": it.size or 0,
                     "state": state, "gated": it.gated, "license_url": it.license_page,
                     # a gated model cannot be downloaded without a Hugging Face token
                     "needs_token": bool(it.gated and not token),
                     "hf_url": f"https://huggingface.co/{it.hf_repo}" if it.hf_repo else None,
                     "dest": str(dest) if dest else ""})
    problems, info = hardware.check(requires.get("hardware") or {}, settings.comfy_models_dir)
    return {
        "name": doc.get("name", ""), "description": doc.get("description", ""),
        "format": doc.get("content_type", ""),
        "hardware": {"problems": problems, "info": info, "required": requires.get("hardware") or {}},
        "models": rows,
        "missing_gb": _gib(sum(i.size or 0 for i, r in zip(items, rows) if r["state"] != "present")),
        "stack": [asdict(s) for s in stack.check(requires.get("stack") or {}, settings)],
        "setting_problems": settings.problems(),
        "has_token": bool(token),
    }


def validate_current_stack() -> None:
    """After a generation worked, tell the installer the stack in use is good (it removes the old one)."""
    try:
        current = json.loads((_settings.app_dir() / "current.json").read_text(encoding="utf-8"))
        number = int(current["stack"])
    except (OSError, ValueError, KeyError, TypeError):
        return
    try:
        (_settings.app_dir() / "validated.json").write_text(json.dumps({"stack": number}), encoding="utf-8")
    except OSError:
        pass


def ranged_response(path: Path, request: Request) -> Response:
    """A file with HTTP Range support, so a video plays and can be dragged."""
    size = path.stat().st_size
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "no-store"}
    rng = request.headers.get("range")
    start, end, status = 0, size - 1, 200
    if rng:
        m = re.match(r"bytes=(\d*)-(\d*)$", rng.strip())
        if not m or (not m.group(1) and not m.group(2)):
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        if m.group(1):
            start = int(m.group(1))
            end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
        else:                                       # the last N bytes
            start = max(size - int(m.group(2)), 0)
        if start >= size or start > end:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        status = 206
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    length = end - start + 1
    headers["Content-Length"] = str(length)

    def body():
        with open(path, "rb") as fh:
            fh.seek(start)
            left = length
            while left > 0:
                chunk = fh.read(min(CHUNK, left))
                if not chunk:
                    break
                left -= len(chunk)
                yield chunk

    return StreamingResponse(body(), status_code=status, headers=headers, media_type=gallery.content_type(path))


def create_app(state: State | None = None) -> FastAPI:
    state = state or State()
    app = FastAPI(title="Local AI Maker")
    app.state.maker = state

    def need_template():
        if state.doc is None:
            raise HTTPException(404, {"message": "No template open.", "action": ""})

    @app.get("/")
    def index():
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})

    app.mount("/static", StaticFiles(directory=WEB), name="static")

    @app.get("/api/version")
    def version():
        return {"version": __version__}

    # ---------- update notifications (nothing is downloaded or installed) ----------
    @app.get("/api/updates")
    def get_updates():
        """Answers from the last check; reads the web at most once a day."""
        return updates.check()

    @app.post("/api/updates/check")
    def post_updates_check():
        return updates.check(force=True)

    # ---------- settings ----------
    @app.get("/api/settings")
    def get_settings():
        data = asdict(_settings.load())
        data["has_hf_token"] = bool(_settings.get_hf_token())   # never the token itself
        return data

    @app.post("/api/settings")
    def post_settings(body: dict = Body(...)):
        token = body.pop("hf_token", None)
        current = _settings.load()
        for key in asdict(current):
            if key in body:
                setattr(current, key, type(getattr(current, key))(body[key]))
        _settings.save(current)
        if token is not None:
            if not _settings.set_hf_token(token):
                log("No keyring available: the Hugging Face token was not saved.")
        state.status_at = 0.0
        log("Settings saved")
        return {"ok": True, "problems": current.problems()}

    # ---------- installation assistant ----------
    def refresh_status(force: bool = False) -> None:
        import time

        settings = _settings.load()
        if settings.own_engines:
            return
        if not force and state.status_at and time.time() - state.status_at < STATUS_TTL_S:
            return
        try:
            state.status, state.status_error = installer_run.read_status(settings), ""
        except installer_run.InstallerMissing:
            state.status, state.status_error = None, ""
        except RuntimeError as exc:
            state.status, state.status_error = None, str(exc)
            log(f"Installer status failed: {exc}")
        state.status_at = time.time()

    @app.get("/api/setup/status")
    def setup_status(refresh: bool = False):
        # The job says "done" before installer.exe has closed: from then on its status can be read.
        if not state.install.running or state.install_job.snapshot()["state"] == "done":
            refresh_status(force=refresh)
        return setup.build(state.status, _settings.load(), state.status_error)

    @app.post("/api/setup/install")
    def setup_install():
        settings = _settings.load()
        if state.install.busy:
            return {"ok": True, "already": True}
        built = setup.build(state.status, settings)
        if built["blocked"] and not setup.test_mode():
            raise HTTPException(400, {"message": "This computer does not meet the requirements: "
                                      + " ".join(built["verdict"]["problems"]), "action": ""})
        todo = [(c, st) for c in built["components"] for st in c["steps"] if st["state"] == "todo"]
        if not todo:
            raise HTTPException(400, {"message": "Everything is already installed.", "action": ""})
        ids = [st["id"] for _, st in todo]
        planned = [{"id": st["id"], "title": c["name"], "size": st["size"]} for c, st in todo]
        try:
            argv = setup.install_argv(settings, ids, force=built["blocked"] and setup.test_mode())
        except installer_run.InstallerMissing as exc:
            raise HTTPException(400, {"message": str(exc), "action": "Use your own ComfyUI and llama.cpp instead."})
        state.install.start(argv, planned)
        return {"ok": True}

    @app.get("/api/setup/progress")
    def setup_progress():
        snap = state.install_job.snapshot()
        if snap["state"] == "done":
            state.status_at = 0.0
        return snap

    @app.post("/api/setup/stop")
    def setup_stop():
        state.install.stop()
        return {"ok": True}

    @app.post("/api/setup/own")
    def setup_own(body: dict = Body(...)):
        current = _settings.load()
        current.own_engines = bool(body.get("own"))
        _settings.save(current)
        return {"ok": True, "problems": current.problems()}

    # ---------- template ----------
    def adopt(doc: dict, path: str):
        state.doc, state.path = doc, path
        log(f"Opened template {doc.get('name', '')}")
        updates.remember_opened(doc)
        return build_summary(doc, _settings.load())

    @app.post("/api/template/open")
    def open_template(body: dict = Body(...)):
        try:
            doc = template_file.load_template(body.get("path", ""))
        except template_file.TemplateError as exc:
            raise HTTPException(400, {"message": str(exc), "action": exc.action})
        return adopt(doc, body["path"])

    @app.get("/api/template/launch")
    def launch_result():
        """What became of the template given at start: open, or why not."""
        return {"open": state.doc is not None, "error": state.launch_error}

    @app.post("/api/template/upload")
    def upload_template(body: dict = Body(...)):
        """A template dropped on the window: the page sends its text, it is kept in the app folder."""
        text = body.get("text", "")
        dropped = Path(str(body.get("name") or ""))
        if dropped.suffix.lower() != template_file.EXTENSION:
            raise HTTPException(400, {"message": template_file.NOT_LAIM, "action": template_file.NOT_LAIM_ACTION})
        try:
            doc = json.loads(text)
            if not isinstance(doc, dict):
                raise ValueError
        except ValueError:
            raise HTTPException(400, {"message": "The file is not a template (not a JSON object).", "action": ""})
        folder = _settings.app_dir() / "templates"
        folder.mkdir(parents=True, exist_ok=True)
        name = re.sub(r"[^\w.-]+", "_", dropped.stem) or "template"
        path = folder / f"{name}{template_file.EXTENSION}"
        path.write_text(text, encoding="utf-8")
        try:
            doc = template_file.load_template(path)
        except template_file.TemplateError as exc:
            path.unlink(missing_ok=True)
            raise HTTPException(400, {"message": str(exc), "action": exc.action})
        return adopt(doc, str(path))

    @app.get("/api/template")
    def current_template(verify: bool = False):
        need_template()
        return build_summary(state.doc, _settings.load(), verify)

    # ---------- models ----------
    def fetch_snapshot() -> dict:
        if state.fetch.running or state.fetch_job.snapshot()["state"] != "idle":
            snap = state.fetch_job.snapshot()
            return {**snap, "current": snap["current"]}
        old = state.progress.snapshot()
        return {"kind": "python", "state": old["state"], "error": ({"message": old["error"], "hint": "", "id": ""}
                                                                   if old["error"] else None),
                "steps": [], "done": old["done"], "total": old["total"], "eta_s": None, "log": [],
                "current": old["current"], "elapsed_s": 0}

    @app.post("/api/models/download")
    def download(body: dict = Body(default={})):
        need_template()
        files = [str(f) for f in ((body or {}).get("files") or [])]
        settings = _settings.load()
        bad = [p for p in settings.problems() if "models folder" in p or "GGUF" in p]
        if bad:
            raise HTTPException(400, {"message": bad[0], "action": "Set the folder in Settings."})
        if state.fetch.busy or state.progress.snapshot()["state"] == "running":
            return {"ok": True, "already": True}
        token = _settings.get_hf_token()
        items = models.expand_items(state.doc)
        if files:
            items = [it for it in items if it.file in files]
            if not items:
                raise HTTPException(400, {"message": "This file is not in the template.", "action": ""})
        dests = [models.destination(settings, it) for it in items]
        todo = [(it, d) for it, d in zip(items, dests) if models.check_state(it, d, False) != "present"]
        try:
            if settings.own_engines:
                raise installer_run.InstallerMissing("own engines")
            argv = setup.fetch_argv(settings, state.path, files)
        except installer_run.InstallerMissing:
            argv = None
        if argv:
            planned = [{"id": it.file, "title": it.file, "size": it.size or 0} for it, _ in todo]
            state.fetch.start(argv, planned, {"HF_TOKEN": token} if token else None)
            return {"ok": True}

        def work():
            try:
                models.download_missing(items, settings, state.progress, token)
            except Exception:
                pass    # recorded in progress.error and the journal

        threading.Thread(target=work, daemon=True).start()
        return {"ok": True}

    @app.get("/api/models/progress")
    def progress():
        return fetch_snapshot()

    @app.post("/api/models/stop")
    def models_stop():
        state.fetch.stop()
        return {"ok": True}

    # ---------- generation ----------
    @app.post("/api/generate")
    def generate(body: dict = Body(default={})):
        need_template()
        try:
            count = int(body.get("count") or 1)
        except (TypeError, ValueError):
            count = 1
        count = max(1, min(count, pipeline.MAX_PUBLICATIONS))
        with state.lock:
            if state.gen["state"] == "running":
                return {"ok": True, "already": True}
            state.gen = {**State.idle_gen(), "state": "running", "count": count, "message": "Starting",
                         "items": [{"index": k, "state": "queued", "message": "Waiting", "dir": "", "files": [],
                                    "caption": "", "error": ""} for k in range(count)]}
            state.stop.clear()
        doc, settings = state.doc, _settings.load()

        def on_progress(label: str, fraction: float = 0.0):
            log(label)
            with state.lock:
                state.gen["label"], state.gen["fraction"] = label, fraction

        def on_item(index: int, info: dict):
            with state.lock:
                item = state.gen["items"][index]
                item.update(info)
                if info.get("state") == "error":
                    item["error"] = info.get("message", "")

        def work():
            try:
                results = pipeline.run_many(doc, settings, count, on_progress, state.stop, on_item=on_item)
                good = [r for r in results if r["state"] == "done"]
                if good:
                    validate_current_stack()
                with state.lock:
                    state.gen.update(state="done" if good else "error", fraction=1.0, results=results,
                                     message="" if good else (results[0]["error"] if results else "Nothing was generated."))
            except Cancelled:
                with state.lock:
                    state.gen.update(state="stopped", message="Stopped.")
            except Exception as exc:
                log(f"Generate failed: {exc}")
                with state.lock:
                    for item in state.gen["items"]:
                        if item["state"] in ("queued", "running"):
                            item.update(state="error", message=str(exc), error=str(exc))
                    state.gen.update(state="error", message=str(exc))

        threading.Thread(target=work, daemon=True).start()
        return {"ok": True}

    @app.post("/api/generate/stop")
    def generate_stop():
        state.stop.set()
        with state.lock:
            if state.gen["state"] == "running":
                state.gen["message"] = "Stopping..."
        return {"ok": True}

    @app.get("/api/generate/status")
    def generate_status():
        with state.lock:
            return json.loads(json.dumps(state.gen))

    # ---------- gallery ----------
    @app.get("/api/gallery")
    def get_gallery():
        return {"items": gallery.list_publications(_settings.load().output_dir)}

    @app.get("/media/{rel:path}")
    def media(rel: str, request: Request):
        path = gallery.resolve(_settings.load().output_dir, rel)
        if path is None or path.suffix.lower() not in gallery.VIDEO | gallery.IMAGE:
            raise HTTPException(404, {"message": "File not found.", "action": ""})
        return ranged_response(path, request)

    @app.post("/api/gallery/open")
    def gallery_open(body: dict = Body(...)):
        root = _settings.load().output_dir
        probe = gallery.resolve(root, str(body.get("id", "")) + "/log.txt") or \
            gallery.resolve(root, str(body.get("id", "")) + "/caption.txt")
        if probe is None:
            raise HTTPException(404, {"message": "This publication is gone.", "action": ""})
        open_path(str(probe.parent))
        return {"ok": True}

    @app.post("/api/open-url")
    def open_url(body: dict = Body(...)):
        """Open a link in the system browser (never inside the application window)."""
        url = str(body.get("url", ""))
        if not re.match(r"https://[\w.-]+(/\S*)?$", url):
            raise HTTPException(400, {"message": "Only https links are opened.", "action": ""})
        webbrowser.open(url)
        return {"ok": True}

    @app.get("/api/log")
    def get_log():
        return {"lines": tail(300)}

    return app
