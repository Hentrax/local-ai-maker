"""A stand-in for installer.exe in machine mode: prints the same JSON events, touches nothing.

Behaviour is chosen with environment variables:
  FAKE_FAIL=<step id>   that step ends with an error event
  FAKE_SLOW=1           long pauses (to test Stop)
  FAKE_CRASH=1          exits without any final event
  FAKE_PROBLEMS=1       the machine check reports a problem
  FAKE_DB=<file>        remembers the installed steps between runs (default: nothing is remembered)
  FAKE_HOLD=<id>:<f>    that step stops at fraction f of its real size and waits (screenshots)
  FAKE_LINGER=<s>       the install stays alive s seconds after its "done" event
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


DB = os.environ.get("FAKE_DB")


def installed():
    try:
        return set(json.load(open(DB))) if DB else set()
    except OSError:
        return set()


def remember(sid):
    if DB:
        json.dump(sorted(installed() | {sid}), open(DB, "w"))


SIZES = {"comfyui": 13819219, "comfyui-env": 1990139798, "llamacpp": 629766566, "ffmpeg": 119467219}

if cmd == "status":
    problems = ["Not enough VRAM: 8.0 GB found on Fake GPU, 12 GB required."] if os.environ.get("FAKE_PROBLEMS") else []
    comps = [("python", "Private Python 3.11", "3.11.18", 49096635, "ok"), ("uv", "uv", "0.11.8", 23530194, "ok"),
             ("reader", "reader", "0.1.0", 0, "ok"),
             ("comfyui", "ComfyUI", "5f0d863", 13819219, "missing"),
             ("comfyui-env", "ComfyUI environment", "2.11.0+cu130", 1990139798, "missing"),
             ("llamacpp", "llama.cpp", "b12418", 629766566, "missing"), ("ffmpeg", "ffmpeg", "9.1", 119467219, "missing"),
             ("vcredist", "Microsoft Visual C++ runtime", "14.52.37029.0", 18863624,
              "missing" if os.environ.get("FAKE_NO_VCREDIST") else "ok")]
    comps = [(a, b, c, d, "ok" if a in installed() else st) for a, b, c, d, st in comps]
    if os.environ.get("FAKE_ALL_DONE"):
        comps = [(a, b, c, d, "ok") for a, b, c, d, _ in comps]
    emit(event="status", root="C:/fake", stack=1, installed=True,
         machine={"gpus": [{"name": "Fake GPU", "vram_gb": 8.0 if problems else 16.0, "driver": "581.15"}],
                  "ram_gb": 32.0, "free_gb": 500.0, "problems": problems,
                  "warnings": ["Fake GPU (RTX 30 series or similar) is not tested."] if os.environ.get("FAKE_WARNINGS") else [],
                  "need": {"vram_gb": 12, "ram_gb": 32, "disk_gb": 200, "driver": "580.0"}},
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
            time.sleep(float(os.environ.get("FAKE_LINGER") or 0))
            sys.exit(1)
        hold = os.environ.get("FAKE_HOLD", "")
        if hold.split(":")[0] == sid:
            size = SIZES[sid]
            for part in (0.0, float(hold.split(":")[1])):
                emit(event="progress", id=sid, label=sid, done=int(size * part), total=size, speed=24_000_000.0)
            time.sleep(120)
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
        remember(sid)
        emit(event="step_done", id=sid)
    emit(event="done")
    time.sleep(float(os.environ.get("FAKE_LINGER") or 0))   # the real installer takes a moment to close
elif cmd == "fetch":
    manifest = json.load(open(args[args.index("--manifest") + 1], encoding="utf-8"))
    names = [m["file"] for m in manifest.get("models", [])]
    gguf = (manifest.get("llm") or {}).get("gguf")
    if gguf:
        names.append(gguf["file"])
    if "--only" in args:
        names = [n for n in names if n in args[args.index("--only") + 1].split(",")]
    emit(event="log", level="INFO", message="token present: %s" % bool(os.environ.get("HF_TOKEN")))
    gated = {m["file"] for m in manifest.get("models", []) if m.get("gated")}
    failed = []
    for n, name in enumerate(names, 1):
        emit(event="step_start", id=name, title=name, index=n, total=len(names))
        if name in gated and not os.environ.get("HF_TOKEN"):
            emit(event="file_failed", id=name, reason="licence", message=name + " needs its licence accepted",
                 page="https://huggingface.co/org/gated")
            failed.append(name)
            continue
        for done in (0, 5, 10):
            emit(event="progress", id=name, label=name, done=done, total=10, speed=5.0)
            pause(0.02)
        emit(event="step_done", id=name)
    if failed:
        emit(event="error", message="%d files could not be downloaded: %s" % (len(failed), ", ".join(failed)))
        sys.exit(1)
    emit(event="done")
else:
    emit(event="error", message="unknown command")
    sys.exit(2)
