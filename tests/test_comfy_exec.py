"""ComfyRunner against a fake ComfyUI HTTP server: post, wait, outputs from /history, interrupt on Stop."""
import http.server
import json
import threading

import pytest

from local_ai_maker import shared_loader
from local_ai_maker.comfy_exec import Cancelled, ComfyRunner

shared_loader.load_shared()


class FakeComfyUI:
    def __init__(self, completed=True, outputs=None):
        self.completed, self.outputs = completed, outputs or {}
        self.posted, self.interrupts = [], 0
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, data):
                body = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                payload = self.rfile.read(length)
                if self.path == "/interrupt":
                    outer.interrupts += 1
                    return self._json({})
                outer.posted.append(json.loads(payload))
                self._json({"prompt_id": "p1"})

            def do_GET(self):
                if self.path == "/history/p1":
                    status = {"completed": True, "status_str": "success"} if outer.completed else {}
                    return self._json({"p1": {"status": status, "outputs": outer.outputs}})
                self.send_response(404)
                self.end_headers()

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()


@pytest.fixture
def comfy(tmp_path):
    (tmp_path / "output" / "sub").mkdir(parents=True)
    servers = []

    def make(**kw):
        servers.append(FakeComfyUI(**kw))
        return servers[-1]
    yield make
    for s in servers:
        s.httpd.shutdown()


def test_execute_returns_the_files_of_the_history_that_start_with_the_stem(comfy, tmp_path):
    (tmp_path / "output" / "sub" / "lam_x_00001_.png").write_bytes(b"png")
    (tmp_path / "output" / "other_00001_.png").write_bytes(b"png")
    server = comfy(outputs={"9": {"images": [
        {"filename": "lam_x_00001_.png", "subfolder": "sub", "type": "output"},
        {"filename": "other_00001_.png", "subfolder": "", "type": "output"},
        {"filename": "lam_x_temp.png", "subfolder": "", "type": "temp"}]}})
    runner = ComfyRunner(server.url, str(tmp_path))
    files = runner.execute({"prompt": {"1": {"class_type": "SaveImage"}}}, "lam_x")
    assert files == [str(tmp_path / "output" / "sub" / "lam_x_00001_.png")]
    assert server.posted == [{"prompt": {"1": {"class_type": "SaveImage"}}}]


def test_execute_falls_back_to_a_glob_when_history_has_no_outputs(comfy, tmp_path):
    (tmp_path / "output" / "lam_y_00001_.flac").write_bytes(b"x")
    runner = ComfyRunner(comfy().url, str(tmp_path))
    assert runner.execute({"prompt": {}}, "lam_y") == [str(tmp_path / "output" / "lam_y_00001_.flac")]


def test_stop_interrupts_comfyui_and_raises(comfy, tmp_path):
    server = comfy(completed=False)
    stop = threading.Event()
    stop.set()
    runner = ComfyRunner(server.url, str(tmp_path), stop)
    with pytest.raises(Cancelled):
        runner.execute({"prompt": {}}, "lam_z")
    assert server.interrupts == 1


def test_a_timeout_interrupts_and_returns_nothing(comfy, tmp_path):
    server = comfy(completed=False)
    runner = ComfyRunner(server.url, str(tmp_path))
    runner.timeout_s = 0
    assert runner.execute({"prompt": {}}, "lam_t") == []
    assert server.interrupts == 1
