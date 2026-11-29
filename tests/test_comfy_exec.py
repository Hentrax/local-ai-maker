"""ComfyRunner against a fake ComfyUI HTTP server: post, wait, outputs from /history, interrupt on Stop."""
import http.server
import json
import threading

import pytest

from local_ai_maker import shared_loader
from local_ai_maker import journal
from local_ai_maker.comfy_exec import PLAIN, Cancelled, ComfyRunner, memory_problem

shared_loader.load_shared()


class FakeComfyUI:
    def __init__(self, completed=True, outputs=None, messages=None):
        self.completed, self.outputs, self.messages = completed, outputs or {}, messages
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
                    if outer.messages is not None:
                        status = {"status_str": "error", "completed": False, "messages": outer.messages}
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


def _error(kind, text):
    return [["execution_start", {}], ["execution_error", {"node_id": "12", "node_type": "KSampler",
                                                          "exception_type": kind, "exception_message": text}]]


@pytest.mark.parametrize("text, expected", [
    ("torch.OutOfMemoryError: CUDA out of memory. Tried to allocate 2.00 GiB", "vram"),
    ("Allocation on device 0 would exceed allowed memory. (out of memory)", "vram"),
    ("RuntimeError: [enforce fail at alloc_cpu.cpp] DefaultCPUAllocator: not enough memory", "ram"),
    ("OSError: The paging file is too small for this operation to complete. (os error 1455)", "pagefile"),
    ("OSError: Le fichier de pagination est insuffisant pour terminer cette opération. (os error 1455)", "pagefile"),
    ("MemoryError", "ram"),
    ("ValueError: Value not in list: ckpt_name", None),
])
def test_memory_problem_tells_ram_from_vram(text, expected):
    assert memory_problem(text) == expected


def test_a_vram_error_becomes_a_plain_sentence_and_the_detail_goes_to_the_journal(comfy, tmp_path):
    server = comfy(completed=False, messages=_error("torch.OutOfMemoryError", "CUDA out of memory."))
    runner = ComfyRunner(server.url, str(tmp_path))
    assert runner.execute({"prompt": {}}, "lam_v") == []
    assert runner.failure_text("the video clip") == "ComfyUI did not return the video clip. " + PLAIN["vram"]
    assert any("KSampler (12): torch.OutOfMemoryError" in line for line in journal.tail())


def test_another_node_error_is_quoted_as_comfyui_reported_it(comfy, tmp_path):
    server = comfy(completed=False, messages=_error("ValueError", "Value not in list:\n ckpt_name"))
    runner = ComfyRunner(server.url, str(tmp_path))
    runner.execute({"prompt": {}}, "lam_e")
    assert runner.failure == "ComfyUI reported: Value not in list: ckpt_name"


class DeadProcess:
    returncode = 3221225477

    def poll(self):
        return self.returncode


def test_a_comfyui_that_died_reads_the_cause_from_its_log(comfy, tmp_path):
    log_file = tmp_path / "comfyui.log"
    log_file.write_text("loading model\nRuntimeError: DefaultCPUAllocator: not enough memory\n", encoding="utf-8")
    runner = ComfyRunner(comfy(completed=False).url, str(tmp_path), proc=DeadProcess(), log_file=log_file)
    assert runner.execute({"prompt": {}}, "lam_d") == []
    assert runner.failure == PLAIN["ram"]
    lines = journal.tail()
    assert any("exit code 3221225477" in line for line in lines)
    assert any("DefaultCPUAllocator" in line for line in lines)


def test_a_comfyui_that_died_without_a_log_still_says_something_plain(comfy, tmp_path):
    runner = ComfyRunner(comfy(completed=False).url, str(tmp_path), proc=DeadProcess())
    runner.execute({"prompt": {}}, "lam_c")
    assert runner.failure == PLAIN["crash"]
