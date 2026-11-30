"""The application's screens: installation assistant, template sheet, generation of N, gallery.

The installer is replaced by tests/fake_installer.py, which prints the same JSON events. No GPU,
no network, no engine is started.
"""
import json
import re
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("httpx")
from fastapi.testclient import TestClient

from local_ai_maker import app as app_module
from local_ai_maker import gallery, installer_run, pipeline, setup
from local_ai_maker import settings as _settings
from local_ai_maker.app import create_app

FAKE = str(Path(__file__).with_name("fake_installer.py"))


@pytest.fixture
def fake_installer(monkeypatch):
    monkeypatch.setattr(installer_run, "installer_argv", lambda settings: [sys.executable, FAKE])


@pytest.fixture
def client(user_settings):
    _settings.save(user_settings)
    return TestClient(create_app())


def wait(client, path, done=("done", "error", "stopped"), timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        data = client.get(path).json()
        if data["state"] in done:
            return data
        time.sleep(0.05)
    raise AssertionError(f"still running: {data}")


# ---------- installation assistant ----------

def test_without_an_installer_the_app_falls_back_to_the_settings_screen(client):
    status = client.get("/api/setup/status").json()
    assert status["mode"] == "source" and status["needs_setup"] is False and status["components"] == []


def test_status_lists_the_three_engines_by_what_they_do(client, fake_installer):
    status = client.get("/api/setup/status").json()
    assert status["mode"] == "installer" and status["needs_setup"] is True and status["blocked"] is False
    assert [c["name"] for c in status["components"]] == ["Windows libraries (Microsoft Visual C++)", "Text (llama.cpp)",
                                                         "Images, video & music (ComfyUI)", "Editing (ffmpeg)"]
    system, text, engine, editing = status["components"]
    assert system["state"] == "done"                                                # most PCs already have it
    assert [s["id"] for s in engine["steps"]] == ["comfyui", "comfyui-env"]           # ComfyUI and its environment: one line
    assert engine["size"] == 13819219 + 1990139798 and engine["version"] == "5f0d863" and engine["state"] == "todo"
    assert text["version"] == "b12418" and editing["version"] == "9.1"
    assert status["total_bytes"] == sum(c["size"] for c in status["components"] if c["state"] == "todo")
    labels = [r["label"] for r in status["machine"]["rows"]]
    assert labels == ["Graphics card", "Video memory", "Nvidia driver", "Memory (RAM)", "Free disk space"]
    assert all(r["ok"] for r in status["machine"]["rows"]) and status["verdict"]["level"] == "ok"
    assert status["machine"]["rows"][-1]["need"] == "200 GB free"


def test_the_verdict_names_the_problem_and_the_install_is_refused(client, fake_installer, monkeypatch):
    monkeypatch.setenv("FAKE_PROBLEMS", "1")
    status = client.get("/api/setup/status").json()
    assert status["blocked"] is True and status["verdict"]["level"] == "blocked"
    assert "VRAM" in status["verdict"]["problems"][0]
    vram = next(r for r in status["machine"]["rows"] if r["label"] == "Video memory")
    assert vram["ok"] is False and vram["found"] == "8.0 GB" and vram["need"] == "12 GB"
    r = client.post("/api/setup/install", json={"force": True})                      # there is no way around it
    assert r.status_code == 400 and "VRAM" in r.json()["detail"]["message"]
    assert client.get("/api/setup/progress").json()["state"] == "idle"


def test_nothing_to_install_when_everything_is_there(client, fake_installer, monkeypatch):
    monkeypatch.setenv("FAKE_ALL_DONE", "1")
    assert client.get("/api/setup/status").json()["needs_setup"] is False
    assert client.post("/api/setup/install", json={}).status_code == 400


def test_use_my_own_engines_skips_the_assistant(client, fake_installer):
    assert client.get("/api/setup/status").json()["needs_setup"] is True
    assert client.post("/api/setup/own", json={"own": True}).json()["ok"]
    status = client.get("/api/setup/status", params={"refresh": True}).json()
    assert status["mode"] == "own" and status["needs_setup"] is False
    assert client.get("/api/settings").json()["own_engines"] is True


def test_installing_everything_reports_each_component(client, fake_installer):
    client.get("/api/setup/status")
    assert client.post("/api/setup/install", json={}).json()["ok"]
    job = wait(client, "/api/setup/progress")
    assert job["state"] == "done" and job["error"] is None
    steps = {s["id"]: s for s in job["steps"]}
    assert list(steps) == ["llamacpp", "comfyui", "comfyui-env", "ffmpeg"]
    assert all(s["state"] == "done" for s in steps.values())
    assert job["total"] == sum(s["size"] for s in steps.values()) and job["done"] == job["total"]
    assert "Installing stack 1" in job["log"]
    # once the install is done the next status asks the installer again
    assert client.get("/api/setup/progress").json()["state"] == "done"


def test_the_status_read_right_after_done_sees_the_new_engines(client, fake_installer, monkeypatch, tmp_path):
    """The page asks for the status as soon as the job says done, while installer.exe is still closing:
    that status must come from the installer, not the one cached before the install (bouton Install
    resté affiché, 29/11/2026)."""
    monkeypatch.setenv("FAKE_DB", str(tmp_path / "installed.json"))
    monkeypatch.setenv("FAKE_LINGER", "3")
    assert client.get("/api/setup/status").json()["needs_setup"] is True
    client.post("/api/setup/install", json={})
    assert wait(client, "/api/setup/progress")["state"] == "done"
    status = client.get("/api/setup/status", params={"refresh": True}).json()
    assert status["needs_setup"] is False
    assert all(c["state"] == "done" for c in status["components"])


def test_progress_while_running_has_bytes_speed_and_time_left(client, fake_installer, monkeypatch):
    monkeypatch.setenv("FAKE_SLOW", "1")
    client.get("/api/setup/status")
    client.post("/api/setup/install", json={})
    end = time.time() + 10
    running = None
    while time.time() < end:
        job = client.get("/api/setup/progress").json()
        running = next((s for s in job["steps"] if s["state"] == "running" and s["speed"] > 0 and s["done"] > 0), None)
        if running:
            break
        time.sleep(0.05)
    assert running and running["total"] == running["size"] and 0 < running["done"] < running["total"]
    assert running["eta_s"] > 0 and job["eta_s"] > 0 and job["state"] == "running"
    waiting = [s for s in job["steps"] if s["state"] == "pending"]
    assert waiting                                                    # the others wait their turn
    client.post("/api/setup/stop")
    assert wait(client, "/api/setup/progress")["state"] == "stopped"


def test_an_error_names_the_step_and_retry_resumes(client, fake_installer, monkeypatch):
    """Retry pressed while installer.exe is still closing after its error must start a new run,
    not answer "already running" and leave the error on screen."""
    monkeypatch.setenv("FAKE_FAIL", "comfyui-env")
    monkeypatch.setenv("FAKE_LINGER", "1")
    client.get("/api/setup/status")
    client.post("/api/setup/install", json={})
    job = wait(client, "/api/setup/progress")
    assert job["state"] == "error"
    assert job["error"]["id"] == "comfyui-env" and "connection reset" in job["error"]["message"]
    assert job["error"]["hint"] == "Check your connection."
    states = {s["id"]: s["state"] for s in job["steps"]}
    assert states["comfyui"] == "done" and states["comfyui-env"] == "error"

    monkeypatch.delenv("FAKE_FAIL")
    monkeypatch.delenv("FAKE_LINGER")
    assert client.post("/api/setup/install", json={}).json() == {"ok": True}
    assert wait(client, "/api/setup/progress")["state"] == "done"


def test_an_installer_that_dies_without_a_word_is_reported(client, fake_installer, monkeypatch):
    monkeypatch.setenv("FAKE_CRASH", "1")
    client.get("/api/setup/status")
    client.post("/api/setup/install", json={})
    job = wait(client, "/api/setup/progress")
    assert job["state"] == "error" and "unexpectedly" in job["error"]["message"] and "Retry" in job["error"]["hint"]


def test_force_is_passed_only_when_asked(user_settings, fake_installer):
    argv = setup.install_argv(user_settings, ["comfyui", "ffmpeg"], force=False)
    assert argv[-2:] == ["--only", "comfyui,ffmpeg"] and "--json" in argv and "--force" not in argv
    assert setup.install_argv(user_settings, ["ffmpeg"], force=True)[-1] == "--force"


def test_links_open_in_the_system_browser_and_only_https(client, monkeypatch):
    seen = []
    monkeypatch.setattr(app_module.webbrowser, "open", seen.append)
    assert client.post("/api/open-url", json={"url": "https://github.com/Hentrax/local-ai-maker"}).json()["ok"]
    for bad in ("file:///C:/Windows/system32/calc.exe", "http://example.org", "javascript:alert(1)", "https://x.org/a b"):
        assert client.post("/api/open-url", json={"url": bad}).status_code == 400
    assert seen == ["https://github.com/Hentrax/local-ai-maker"]


def test_a_missing_installer_is_explained(client, monkeypatch):
    def broken(settings):
        raise installer_run.InstallerMissing("installer.exe was not found next to the application.")
    monkeypatch.setattr(installer_run, "installer_argv", broken)
    status = client.get("/api/setup/status").json()
    assert status["mode"] == "source" and not status["needs_setup"]


# ---------- the job state alone ----------

def test_job_adds_up_the_files_of_one_step():
    job = installer_run.Job()
    job.reset([{"id": "llamacpp", "title": "llama.cpp", "size": 4000}])
    job.apply({"event": "step_start", "id": "llamacpp", "title": "llama.cpp"})
    job.apply({"event": "progress", "id": "llamacpp", "label": "llama.cpp", "done": 1000, "total": 1000, "speed": 100})
    job.apply({"event": "progress", "id": "llamacpp", "label": "CUDA runtime", "done": 500, "total": 3000, "speed": 100})
    step = job.snapshot()["steps"][0]
    assert step["done"] == 1500 and step["total"] == 4000 and step["label"] == "CUDA runtime"
    assert step["eta_s"] == pytest.approx(25)
    job.apply({"event": "step_done", "id": "llamacpp"})
    assert job.snapshot()["steps"][0]["done"] == 4000


def test_job_knows_steps_it_was_not_told_about_and_skipped_ones():
    job = installer_run.Job("fetch")
    job.apply({"event": "step_start", "id": "a.bin", "title": "a.bin"})
    job.apply({"event": "step_skipped", "id": "b.bin"})
    snap = job.snapshot()
    assert [(s["id"], s["state"]) for s in snap["steps"]] == [("a.bin", "running"), ("b.bin", "skipped")]


def test_a_token_in_the_installer_output_never_reaches_the_page():
    job = installer_run.Job()
    job.apply({"event": "log", "message": "Authorization: Bearer hf_abcdefghijklmnop"})
    job.apply({"event": "error", "message": "denied (hf_abcdefghijklmnop)"})
    snap = job.snapshot()
    assert "hf_abcdefghijklmnop" not in json.dumps(snap)


# ---------- models through the installer ----------

@pytest.fixture
def opened(client, sample_doc, tmp_path):
    p = tmp_path / "t.laim"
    p.write_text(json.dumps(sample_doc))
    assert client.post("/api/template/open", json={"path": str(p)}).status_code == 200
    return p


def test_fetch_goes_through_the_installer_and_reports_each_file(client, fake_installer, opened, monkeypatch):
    monkeypatch.setattr(_settings, "get_hf_token", lambda: "hf_secrettoken123456")
    assert client.post("/api/models/download").json()["ok"]
    job = wait(client, "/api/models/progress")
    assert job["state"] == "done"
    assert [s["id"] for s in job["steps"]] == ["unet.safetensors", "gated.safetensors", "m.gguf"]
    assert all(s["state"] == "done" for s in job["steps"])
    assert "token present: True" in job["log"] and "hf_secrettoken123456" not in json.dumps(job)


def test_fetch_falls_back_to_the_built_in_downloader_without_an_installer(client, opened, monkeypatch):
    called = []
    monkeypatch.setattr(app_module.models, "download_missing", lambda *a, **k: called.append(1))
    assert client.post("/api/models/download").json()["ok"]
    for _ in range(50):
        if called:
            break
        time.sleep(0.05)
    assert called
    assert set(client.get("/api/models/progress").json()) >= {"state", "steps", "done", "total", "error"}


def test_the_sheet_links_each_model_to_its_hugging_face_page(client, opened):
    rows = {m["file"]: m for m in client.get("/api/template").json()["models"]}
    assert rows["unet.safetensors"]["hf_url"] == "https://huggingface.co/someorg/somerepo"
    assert rows["unet.safetensors"]["license_url"] == "https://example.org/license"
    assert rows["gated.safetensors"]["license_url"] == "https://huggingface.co/org/gated"   # gated: accept it there
    assert rows["m.gguf"]["hf_url"] == "https://huggingface.co/org/llm"
    assert "measured" not in client.get("/api/template").json()


def test_an_old_template_that_still_carries_measured_views_opens(client, sample_doc, tmp_path):
    sample_doc["measured"] = {"median_views": 1, "n": 3}
    path = tmp_path / "old.laim"
    path.write_text(json.dumps(sample_doc))
    r = client.post("/api/template/open", json={"path": str(path)})
    assert r.status_code == 200 and "measured" not in r.json()


# ---------- template: upload (drag and drop) ----------

def test_a_dropped_template_is_kept_and_opened(client, sample_doc):
    r = client.post("/api/template/upload", json={"name": "my template (1).laim", "text": json.dumps(sample_doc)})
    assert r.status_code == 200 and r.json()["name"] == "sample_template"
    saved = list((_settings.app_dir() / "templates").glob("*.laim"))
    assert [p.name for p in saved] == ["my_template_1_.laim"]
    assert client.get("/api/template").json()["name"] == "sample_template"


def test_a_dropped_file_that_is_not_a_template_is_refused_and_not_kept(client, sample_doc):
    assert client.post("/api/template/upload", json={"name": "x.laim", "text": "not json"}).status_code == 400
    sample_doc["requires"]["reader_min"] = "9.0.0"
    r = client.post("/api/template/upload", json={"name": "new.laim", "text": json.dumps(sample_doc)})
    assert r.status_code == 400 and "9.0.0" in r.json()["detail"]["message"]
    assert not list((_settings.app_dir() / "templates").glob("*.laim"))


# ---------- generation of N ----------

def fake_run_many(items_plan):
    """items_plan: list of ("done"|"error", text) per publication."""
    def run_many(doc, settings, count, progress, stop, engines=None, rng=None, on_item=None):
        results = []
        for k, (state, text) in enumerate(items_plan[:count]):
            on_item(k, {"state": "running", "message": "Generating the image"})
            progress(f"Publication {k + 1} of {count}", (k + 1) / count)
            if state == "done":
                on_item(k, {"state": "done", "message": "Done", "dir": f"/out/{k}", "files": ["image.png"], "caption": text})
                results.append({"index": k, "state": "done", "dir": f"/out/{k}", "files": ["image.png"], "caption": text, "error": ""})
            else:
                on_item(k, {"state": "error", "message": text})
                results.append({"index": k, "state": "error", "dir": "", "files": [], "caption": "", "error": text})
        return results
    return run_many


def test_generate_n_reports_every_publication(client, opened, monkeypatch):
    monkeypatch.setattr(pipeline, "run_many", fake_run_many([("done", "one"), ("error", "ComfyUI ran out of memory"), ("done", "three")]))
    assert client.post("/api/generate", json={"count": 3}).json()["ok"]
    g = wait(client, "/api/generate/status")
    assert g["state"] == "done" and g["count"] == 3
    assert [i["state"] for i in g["items"]] == ["done", "error", "done"]
    assert g["items"][1]["error"] == "ComfyUI ran out of memory" and g["items"][2]["caption"] == "three"
    assert g["fraction"] == 1.0


def test_generate_where_every_publication_failed_is_an_error(client, opened, monkeypatch):
    monkeypatch.setattr(pipeline, "run_many", fake_run_many([("error", "boom"), ("error", "boom")]))
    client.post("/api/generate", json={"count": 2})
    g = wait(client, "/api/generate/status")
    assert g["state"] == "error" and g["message"] == "boom"


def test_the_count_is_kept_between_1_and_20(client, opened, monkeypatch):
    seen = []

    def spy(doc, settings, count, *a, **k):
        seen.append(count)
        return []
    monkeypatch.setattr(pipeline, "run_many", spy)
    for asked in (0, 99, "abc", 4):
        client.post("/api/generate", json={"count": asked})
        wait(client, "/api/generate/status")
    assert seen == [1, 20, 1, 4]


def test_stop_during_generation(client, opened, monkeypatch):
    def slow(doc, settings, count, progress, stop, engines=None, rng=None, on_item=None):
        while not stop.is_set():
            time.sleep(0.02)
        raise app_module.Cancelled()
    monkeypatch.setattr(pipeline, "run_many", slow)
    client.post("/api/generate", json={"count": 2})
    assert client.get("/api/generate/status").json()["state"] == "running"
    client.post("/api/generate/stop")
    assert wait(client, "/api/generate/status")["state"] == "stopped"


def test_an_engine_failure_marks_the_waiting_publications(client, opened, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("The text engine did not start: llama-server exited early")
    monkeypatch.setattr(pipeline, "run_many", broken)
    client.post("/api/generate", json={"count": 2})
    g = wait(client, "/api/generate/status")
    assert g["state"] == "error" and all(i["state"] == "error" and "text engine" in i["error"] for i in g["items"])


def test_a_good_generation_validates_the_stack_in_use(client, opened, monkeypatch):
    (_settings.app_dir()).mkdir(parents=True, exist_ok=True)
    (_settings.app_dir() / "current.json").write_text(json.dumps({"stack": 3, "previous": 2}))
    monkeypatch.setattr(pipeline, "run_many", fake_run_many([("done", "x")]))
    client.post("/api/generate", json={"count": 1})
    wait(client, "/api/generate/status")
    assert json.loads((_settings.app_dir() / "validated.json").read_text()) == {"stack": 3}


# ---------- gallery ----------

def make_publication(root, template, stamp, files, caption="A caption", error=None):
    d = root / template / stamp
    d.mkdir(parents=True)
    for name, data in files.items():
        (d / name).write_bytes(data)
    if caption is not None:
        (d / "caption.txt").write_text(caption, encoding="utf-8")
    (d / "log.txt").write_text("log\n", encoding="utf-8")
    if error:
        (d / "error.txt").write_text(error, encoding="utf-8")
    return d


@pytest.fixture
def out(user_settings):
    return Path(user_settings.output_dir)


def test_the_gallery_lists_what_was_generated_newest_first(client, out):
    make_publication(out, "tpl_a", "20261120-100000", {"video.mp4": b"v" * 10, "story.json": b"{}"}, "Video caption")
    make_publication(out, "tpl_b", "20261127-083000-02", {"slide_00.jpg": b"j", "slide_00.mp4": b"m", "slide_01.jpg": b"j",
                                                          "slide_02.jpg": b"j"}, "Carousel")
    make_publication(out, "tpl_a", "20261125-120000", {"image.png": b"p", "video.mp4": b"v"}, "Image with music")
    make_publication(out, "tpl_a", "20261126-090000", {}, caption=None, error="ComfyUI did not return the image.")
    (out / "tpl_a" / "20261121-000000").mkdir()                      # an empty folder is not a publication
    items = client.get("/api/gallery").json()["items"]
    assert [i["id"] for i in items] == ["tpl_b/20261127-083000-02", "tpl_a/20261126-090000",
                                        "tpl_a/20261125-120000", "tpl_a/20261120-100000"]
    carousel, failed, image_music, video = items
    assert [(m["name"], m["kind"]) for m in carousel["media"]] == [("slide_00.mp4", "video"), ("slide_01.jpg", "image"), ("slide_02.jpg", "image")]
    assert carousel["caption"] == "Carousel" and carousel["template"] == "tpl_b" and carousel["created"].startswith("2026-11-27T08:30")
    assert failed["state"] == "error" and failed["error"] == "ComfyUI did not return the image."
    assert [m["name"] for m in image_music["media"]] == ["video.mp4"]
    assert video["state"] == "done" and video["url_prefix"] == "/media/tpl_a/20261120-100000"


def test_an_empty_or_missing_output_folder_gives_an_empty_gallery(client, user_settings):
    assert client.get("/api/gallery").json() == {"items": []}
    user_settings.output_dir = ""
    _settings.save(user_settings)
    assert client.get("/api/gallery").json() == {"items": []}


def test_media_are_served_with_range_requests(client, out):
    data = bytes(range(256)) * 40
    make_publication(out, "t", "20261120-100000", {"video.mp4": data})
    url = "/media/t/20261120-100000/video.mp4"
    full = client.get(url)
    assert full.status_code == 200 and full.content == data and full.headers["accept-ranges"] == "bytes"
    assert full.headers["content-type"] == "video/mp4"
    part = client.get(url, headers={"Range": "bytes=100-199"})
    assert part.status_code == 206 and part.content == data[100:200]
    assert part.headers["content-range"] == f"bytes 100-199/{len(data)}" and part.headers["content-length"] == "100"
    tail = client.get(url, headers={"Range": f"bytes={len(data) - 10}-"})
    assert tail.status_code == 206 and tail.content == data[-10:]
    suffix = client.get(url, headers={"Range": "bytes=-5"})
    assert suffix.status_code == 206 and suffix.content == data[-5:]
    assert client.get(url, headers={"Range": f"bytes={len(data)}-"}).status_code == 416
    assert client.get(url, headers={"Range": "bytes=abc"}).status_code == 416


def test_media_never_leave_the_output_folder_and_only_media_are_served(client, out, tmp_path):
    make_publication(out, "t", "20261120-100000", {"image.png": b"png"})
    (tmp_path / "secret.png").write_bytes(b"secret")
    assert client.get("/media/t/20261120-100000/image.png").status_code == 200
    assert client.get("/media/t/20261120-100000/caption.txt").status_code == 404         # not a media file
    assert client.get("/media/t/20261120-100000/story.json").status_code == 404
    assert client.get("/media/..%2F..%2Fsecret.png").status_code == 404
    assert client.get("/media/t/%2E%2E/%2E%2E/secret.png").status_code == 404
    assert gallery.resolve(out, "../secret.png") is None and gallery.resolve(out, "t/../../secret.png") is None


def test_open_folder_opens_that_publication_only(client, out, monkeypatch):
    opened_paths = []
    monkeypatch.setattr(app_module, "open_path", opened_paths.append)
    d = make_publication(out, "t", "20261120-100000", {"image.png": b"p"})
    assert client.post("/api/gallery/open", json={"id": "t/20261120-100000"}).json()["ok"]
    assert Path(opened_paths[0]) == d
    assert client.post("/api/gallery/open", json={"id": "../.."}).status_code == 404
    assert client.post("/api/gallery/open", json={"id": "nope/20260101-000000"}).status_code == 404
    assert len(opened_paths) == 1


# ---------- the page itself ----------

def test_the_page_never_puts_text_from_a_template_in_html():
    js = (Path(app_module.__file__).parent / "web" / "app.js").read_text(encoding="utf-8")
    assert js.count("innerHTML") == 1                       # icon(): static strings only
    assert "insertAdjacentHTML" not in js and "document.write" not in js and "eval(" not in js
    html = (Path(app_module.__file__).parent / "web" / "index.html").read_text(encoding="utf-8")
    assert re.findall(r"https?://[^\"\s<]+", html) == ["https://github.com/Hentrax/local-ai-maker"]   # no CDN
    assert not re.search(r"fetch\([\"']https?", js)                  # the page only talks to its own server
    assert "by Hentrax" in html                                        # the credits


def test_the_page_is_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "Local AI Maker" in r.text
    assert client.get("/static/app.js").status_code == 200 and client.get("/static/style.css").status_code == 200


def test_a_warning_lets_the_install_go_on(client, fake_installer, monkeypatch):
    monkeypatch.setenv("FAKE_WARNINGS", "1")
    status = client.get("/api/setup/status").json()
    assert status["blocked"] is False and status["verdict"]["level"] == "warn"
    assert "not tested" in status["verdict"]["warnings"][0] and status["verdict"]["problems"] == []


def test_a_missing_visual_cpp_runtime_is_a_line_to_install(client, fake_installer, monkeypatch):
    monkeypatch.setenv("FAKE_NO_VCREDIST", "1")
    status = client.get("/api/setup/status").json()
    system = status["components"][0]
    assert system["id"] == "system" and system["state"] == "todo" and system["steps"][0]["id"] == "vcredist"


def test_test_mode_lets_a_blocked_machine_install_with_force(client, fake_installer, monkeypatch):
    monkeypatch.setenv("FAKE_PROBLEMS", "1")
    monkeypatch.setenv("LAM_TEST_IGNORE_HARDWARE", "1")
    status = client.get("/api/setup/status").json()
    assert status["blocked"] is True and status["test_mode"] is True       # the screen still says what fails
    assert client.post("/api/setup/install", json={}).status_code == 200


def test_a_step_without_progress_reports_how_long_it_has_been_quiet(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(installer_run.time, "time", lambda: now[0])
    job = installer_run.Job()
    job.reset([{"id": "comfyui-env", "title": "ComfyUI environment", "size": 4000}])
    job.apply({"event": "step_start", "id": "comfyui-env", "title": "ComfyUI environment"})
    job.apply({"event": "progress", "id": "comfyui-env", "label": "torch", "done": 4000, "total": 4000, "speed": 100})
    assert job.snapshot()["steps"][0]["quiet_s"] == 0
    now[0] += 30                                     # downloaded, now unpacking: the screen animates the bar
    assert job.snapshot()["steps"][0]["quiet_s"] == 30


def test_without_a_token_the_gated_model_waits_for_its_licence_and_the_others_come(client, fake_installer, opened, monkeypatch):
    monkeypatch.setattr(_settings, "get_hf_token", lambda: None)
    sheet = client.get("/api/template").json()
    rows = {m["file"]: m for m in sheet["models"]}
    assert rows["gated.safetensors"]["needs_token"] is True and rows["unet.safetensors"]["needs_token"] is False
    assert sheet["has_token"] is False
    client.post("/api/models/download")
    job = wait(client, "/api/models/progress")
    steps = {s["id"]: s for s in job["steps"]}
    assert steps["unet.safetensors"]["state"] == "done" and steps["m.gguf"]["state"] == "done"   # not stopped by it
    assert steps["gated.safetensors"]["state"] == "error" and steps["gated.safetensors"]["reason"] == "licence"


def test_one_model_can_be_downloaded_alone(client, fake_installer, opened, monkeypatch):
    monkeypatch.setattr(_settings, "get_hf_token", lambda: "hf_x")
    assert client.post("/api/models/download", json={"files": ["m.gguf"]}).json()["ok"]
    job = wait(client, "/api/models/progress")
    assert [s["id"] for s in job["steps"] if s["state"] == "done"] == ["m.gguf"]
    assert client.post("/api/models/download", json={"files": ["nope.bin"]}).status_code == 400


def test_a_dropped_json_is_refused_before_being_read(client, sample_doc):
    r = client.post("/api/template/upload", json={"name": "export.json", "text": json.dumps(sample_doc)})
    assert r.status_code == 400 and ".laim" in r.json()["detail"]["message"]
    assert not (_settings.app_dir() / "templates").exists() or not list((_settings.app_dir() / "templates").iterdir())


# ---------- template given at start (double-click on a .laim) ----------

def test_a_template_given_at_start_is_open_when_the_page_loads(user_settings, sample_doc, tmp_path):
    _settings.save(user_settings)
    p = tmp_path / "given.laim"
    p.write_text(json.dumps(sample_doc), encoding="utf-8")
    state = app_module.State()
    app_module.open_at_launch(state, str(p))
    client = TestClient(create_app(state))
    assert client.get("/api/template/launch").json() == {"open": True, "error": None}
    assert client.get("/api/template").json()["name"] == "sample_template"


def test_a_file_given_at_start_that_cannot_open_says_why(user_settings, sample_doc, tmp_path):
    _settings.save(user_settings)
    p = tmp_path / "given.json"
    p.write_text(json.dumps(sample_doc), encoding="utf-8")
    state = app_module.State()
    app_module.open_at_launch(state, str(p))
    launch = TestClient(create_app(state)).get("/api/template/launch").json()
    assert launch["open"] is False and ".laim" in launch["error"]["message"] and launch["error"]["action"]
