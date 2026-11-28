import copy
import hashlib
import http.server
import re
import threading

import pytest

from local_ai_maker import settings as _settings


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """Isolate settings, journal and sha cache from the real user profile."""
    monkeypatch.setenv("LOCAL_AI_MAKER_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.setattr(_settings, "get_hf_token", lambda: None)
    return tmp_path / "home"


SAMPLE = {
    "format_version": "1.0",
    "name": "sample_template",
    "description": "synthetic",
    "content_type": "image",
    "template": {"schema_version": 2},
    "workflows": {"image": {}},
    "models": [
        {"role": "image", "file": "unet.safetensors", "comfy_folder": "diffusion_models",
         "hf_repo": "someorg/somerepo", "hf_path": "sub/unet.safetensors",
         "url": "https://huggingface.co/someorg/somerepo/resolve/main/sub/unet.safetensors",
         "sha256": "0" * 64, "size": 10, "license_url": "https://example.org/license", "gated": False},
        {"role": "image", "file": "gated.safetensors", "comfy_folder": "vae", "hf_repo": "org/gated",
         "hf_path": "gated.safetensors", "sha256": None, "size": 5,
         "license_url": "https://example.org/gated-license", "gated": True},
    ],
    "llm": {"gguf": {"role": "llm", "file": "m.gguf", "comfy_folder": None, "hf_repo": "org/llm",
                     "hf_path": "m.gguf", "sha256": None, "size": 7, "license_url": None, "gated": False},
            "server_args": "--threads 4", "ctx": 8192},
    "custom_nodes": [],
    "measured": None,
    "requires": {"format_version": "1.0", "reader_min": "0.1.0",
                 "stack": {"comfyui": "abc1234 (2026-01-01)", "llamacpp": "1000", "custom_nodes": []},
                 "hardware": {"gpu": "nvidia", "vram_gb": 12, "ram_gb": 32, "disk_gb": 20}},
}


@pytest.fixture
def sample_doc():
    return copy.deepcopy(SAMPLE)


@pytest.fixture
def user_settings(tmp_path):
    for d in ("comfy/models", "ggufs", "out"):
        (tmp_path / d).mkdir(parents=True)
    return _settings.Settings(comfyui_dir=str(tmp_path / "comfy"), comfy_models_dir=str(tmp_path / "comfy/models"),
                              gguf_dir=str(tmp_path / "ggufs"), output_dir=str(tmp_path / "out"))


class FileServer:
    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.requests: list[dict] = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                data = outer.files.get(self.path)
                outer.requests.append({"path": self.path, "range": self.headers.get("Range"),
                                       "auth": self.headers.get("Authorization")})
                if data is None:
                    self.send_response(404); self.end_headers(); return
                rng = self.headers.get("Range")
                start = 0
                if rng and (m := re.match(r"bytes=(\d+)-", rng)):
                    start = int(m.group(1))
                    if start >= len(data):
                        self.send_response(416); self.end_headers(); return
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{len(data)-1}/{len(data)}")
                else:
                    self.send_response(200)
                body = data[start:]
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def add(self, path: str, data: bytes) -> str:
        self.files[path] = data
        return hashlib.sha256(data).hexdigest()


@pytest.fixture
def server():
    s = FileServer()
    yield s
    s.httpd.shutdown()
