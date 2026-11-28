"""A stand-in for installer.exe in machine mode: prints the same JSON events, touches nothing.

Behaviour is chosen with environment variables:
  FAKE_FAIL=<step id>   that step ends with an error event
  FAKE_SLOW=1           long pauses (to test Stop)
  FAKE_CRASH=1          exits without any final event
  FAKE_PROBLEMS=1       the machine check reports a problem
"""
import json
import os
import sys
import time

args = sys.argv[1:]
cmd = args[0] if args else ""


def emit(**ev):
    print(json.dumps(ev), flush=True)


def pause(s):
    time.sleep(s * (30 if os.environ.get("FAKE_SLOW") else 1))


if cmd == "status":
    problems = ["Not enough VRAM: 8.0 GB found on Fake GPU, 12 GB required."] if os.environ.get("FAKE_PROBLEMS") else []
    comps = [("python", "Private Python 3.11", "3.11.18", 49096635, "ok"), ("uv", "uv", "0.11.8", 23530194, "ok"),
             ("reader", "reader", "0.1.0", 0, "ok"),
             ("comfyui", "ComfyUI", "5f0d863", 13819219, "missing"),
             ("comfyui-env", "ComfyUI environment", "2.11.0+cu130", 1990139798, "missing"),
             ("llamacpp", "llama.cpp", "b12418", 629766566, "missing"), ("ffmpeg", "ffmpeg", "9.1", 119467219, "missing")]
    if os.environ.get("FAKE_ALL_DONE"):
        comps = [(a, b, c, d, "ok") for a, b, c, d, _ in comps]
    emit(event="status", root="C:/fake", stack=1, installed=True,
         machine={"gpus": [{"name": "Fake GPU", "vram_gb": 8.0 if problems else 16.0, "driver": "581.15"}],
                  "ram_gb": 32.0, "free_gb": 500.0, "problems": problems,
                  "need": {"vram_gb": 12, "ram_gb": 32, "disk_gb": 22, "driver": "580.0"}},
         components=[{"id": i, "title": t, "version": v, "size": z, "state": st} for i, t, v, z, st in comps])
elif cmd == "install":
    only = args[args.index("--only") + 1].split(",")
    emit(event="log", level="INFO", message="Installing stack 1")
    if os.environ.get("FAKE_CRASH"):
        sys.exit(3)
    for n, sid in enumerate(only, 1):
        emit(event="step_start", id=sid, title="Title " + sid, index=n, total=len(only))
        if sid == os.environ.get("FAKE_FAIL"):
            emit(event="error", id=sid, message="Download failed: connection reset", hint="Check your connection.")
            sys.exit(1)
        if sid == "llamacpp":                         # two downloads in one step
            for label, size in (("llama.cpp", 1000), ("CUDA runtime", 3000)):
                for done in (0, size // 2, size):
                    emit(event="progress", id=sid, label=label, done=done, total=size, speed=1000.0)
                    pause(0.02)
        else:
            for done in (0, 500, 1000):
                emit(event="progress", id=sid, label=sid, done=done, total=1000, speed=500.0)
                pause(0.02)
        emit(event="log", level="INFO", message="      done")
        emit(event="step_done", id=sid)
    emit(event="done")
elif cmd == "fetch":
    manifest = json.load(open(args[args.index("--manifest") + 1], encoding="utf-8"))
    names = [m["file"] for m in manifest.get("models", [])]
    gguf = (manifest.get("llm") or {}).get("gguf")
    if gguf:
        names.append(gguf["file"])
    emit(event="log", level="INFO", message="token present: %s" % bool(os.environ.get("HF_TOKEN")))
    for n, name in enumerate(names, 1):
        emit(event="step_start", id=name, title=name, index=n, total=len(names))
        for done in (0, 5, 10):
            emit(event="progress", id=name, label=name, done=done, total=10, speed=5.0)
            pause(0.02)
        emit(event="step_done", id=name)
    emit(event="done")
else:
    emit(event="error", message="unknown command")
    sys.exit(2)
