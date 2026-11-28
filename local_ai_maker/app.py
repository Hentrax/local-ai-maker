"""Local web app (FastAPI on 127.0.0.1) shown in a pywebview window."""
from __future__ import annotations

import threading
from dataclasses import asdict
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, hardware, models, pipeline, stack, template_file
from .comfy_exec import Cancelled
from . import settings as _settings
from .journal import log, tail

WEB = Path(__file__).parent / "web"


class State:
    def __init__(self):
        self.doc: dict | None = None
        self.path: str = ""
        self.progress = models.Progress()
        self.gen = {"state": "idle", "message": "", "result": None}
        self.lock = threading.Lock()
        self.stop = threading.Event()


def _gib(n) -> float | None:
    return round(n / 1024**3, 2) if n else None


def build_summary(doc: dict, settings: _settings.Settings, verify: bool = False) -> dict:
    """Everything the template sheet shows. `verify` also hashes present files."""
    requires = doc.get("requires") or {}
    items = models.expand_items(doc)
    rows = []
    for it in items:
        dest = models.destination(settings, it) if (settings.comfy_models_dir or it.is_llm) else None
        state = models.check_state(it, dest, verify) if dest else "absent"
        rows.append({"role": it.role, "file": it.file, "size_gb": _gib(it.size), "state": state,
                     "gated": it.gated, "license_url": it.license_page,
                     "dest": str(dest) if dest else ""})
    problems, info = hardware.check(requires.get("hardware") or {}, settings.comfy_models_dir)
    measured = doc.get("measured")
    return {
        "name": doc.get("name", ""), "description": doc.get("description", ""),
        "format": doc.get("content_type", ""),
        "measured": measured if measured else None,
        "hardware": {"problems": problems, "info": info, "required": requires.get("hardware") or {}},
        "models": rows,
        "missing_gb": _gib(sum(i.size or 0 for i, r in zip(items, rows) if r["state"] != "present")),
        "stack": [asdict(s) for s in stack.check(requires.get("stack") or {}, settings)],
        "setting_problems": settings.problems(),
    }


def create_app(state: State | None = None) -> FastAPI:
    state = state or State()
    app = FastAPI(title="Local AI Maker")
    app.state.maker = state

    @app.get("/")
    def index():
        return FileResponse(WEB / "index.html")

    app.mount("/static", StaticFiles(directory=WEB), name="static")

    @app.get("/api/version")
    def version():
        return {"version": __version__}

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
        log("Settings saved")
        return {"ok": True, "problems": current.problems()}

    @app.post("/api/template/open")
    def open_template(body: dict = Body(...)):
        try:
            doc = template_file.load_template(body.get("path", ""))
        except template_file.TemplateError as exc:
            raise HTTPException(400, {"message": str(exc), "action": exc.action})
        state.doc, state.path = doc, body["path"]
        log(f"Opened template {doc.get('name', '')}")
        return build_summary(doc, _settings.load())

    @app.get("/api/template")
    def current_template(verify: bool = False):
        if state.doc is None:
            raise HTTPException(404, {"message": "No template open.", "action": ""})
        return build_summary(state.doc, _settings.load(), verify)

    @app.post("/api/models/download")
    def download():
        if state.doc is None:
            raise HTTPException(404, {"message": "No template open.", "action": ""})
        settings = _settings.load()
        bad = [p for p in settings.problems() if "models folder" in p or "GGUF" in p]
        if bad:
            raise HTTPException(400, {"message": bad[0], "action": "Set the folder in Settings."})
        if state.progress.snapshot()["state"] == "running":
            return {"ok": True, "already": True}
        items = models.expand_items(state.doc)
        token = _settings.get_hf_token()

        def work():
            try:
                models.download_missing(items, settings, state.progress, token)
            except Exception:
                pass    # recorded in progress.error and the journal

        threading.Thread(target=work, daemon=True).start()
        return {"ok": True}

    @app.get("/api/models/progress")
    def progress():
        return state.progress.snapshot()

    @app.post("/api/generate")
    def generate():
        if state.doc is None:
            raise HTTPException(404, {"message": "No template open.", "action": ""})
        with state.lock:
            if state.gen["state"] == "running":
                return {"ok": True, "already": True}
            state.gen = {"state": "running", "message": "", "result": None}
            state.stop.clear()
        doc, settings = state.doc, _settings.load()

        def step(label: str, fraction: float = 0.0):
            log(label)
            with state.lock:
                state.gen["message"] = label

        def work():
            try:
                result = pipeline.run(doc, settings, step, state.stop)
                with state.lock:
                    state.gen = {"state": "done", "message": "", "result": result}
            except Cancelled:
                with state.lock:
                    state.gen = {"state": "stopped", "message": "Stopped.", "result": None}
            except Exception as exc:
                log(f"Generate failed: {exc}")
                with state.lock:
                    state.gen = {"state": "error", "message": str(exc), "result": None}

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
            return dict(state.gen)

    @app.get("/api/log")
    def get_log():
        return {"lines": tail(300)}

    return app
