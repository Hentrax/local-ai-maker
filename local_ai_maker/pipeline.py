"""Generation of one publication from an exported template.

The steps come from the shared package (`generation.publication_plan.steps`) and each one calls a core
of the shared package (`generation.{publication_writer,image_core,video_core,music_core,audio_mux,
slide_render,video_loop,video_assembly}`): this module only starts the engines, passes them what they
need and moves files. Never posts anything.

Engines: llama-server runs for the text only and is stopped BEFORE ComfyUI starts (12 GB of VRAM);
ComfyUI is started once for every image, video and music step, then stopped.
"""
from __future__ import annotations

import contextlib
import copy
import json
import math
import os
import random
import re
import shutil
import threading
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Callable

from . import models, shared_loader
from . import settings as _settings
from .comfy_exec import Cancelled, ComfyRunner
from .comfy_server import ComfyServer
from .journal import log
from .llm_server import LlamaServer

Progress = Callable[[str, float], None]   # (step label, fraction 0..1)

IMAGE_TIMEOUT_S = 900
VIDEO_TIMEOUT_S = 2400
MUSIC_TIMEOUT_S = 900
DEFAULT_MUSIC_S = 20          # still image or static carousel: no clip to measure
FONT_SIZE, FONT_COLOR, GRADIENT_ALPHA = 62, "#FFFFFF", 180   # slide text, as the author's pipeline defaults
MUSIC_VOLUME, DUCK_DB, DUCK_RELEASE_MS = 0.6, -12.0, 1200

LABELS = {
    "story": "Writing the text",
    "image": "Generating the image",
    "image_slide": "Generating slide {n} of {total}",
    "carousel": "Rendering the slides",
    "carousel_slide_video": "Animating the first slide",
    "video_scene_image": "Generating the first frame",
    "video_scene": "Generating the video clip",
    "video_assembly": "Assembling the video",
    "music": "Generating the music",
    "postprocess_rebuild": "Adding the music",
}
COMFY_STEPS = {"image", "image_slide", "carousel_slide_video", "video_scene_image", "video_scene", "music"}


# ---------- engines (replaceable in tests) ----------

class Engines:
    """Starts and stops llama-server and ComfyUI around the steps that need them."""

    @contextlib.contextmanager
    def llm(self, doc: dict, settings, stop: threading.Event):
        """Yields `llm_generate(prompt, schema, images) -> str`."""
        spec = doc.get("llm") or {}
        gguf = models.destination(settings, models._items_of(spec["gguf"], is_llm=True)[0])
        server = LlamaServer(settings.llama_server, str(gguf), int(spec.get("ctx") or 8192),
                             spec.get("server_args") or "")
        no_think = bool((doc.get("template") or {}).get("no_think"))
        server.start()

        def generate(prompt, schema, images=None):
            box: dict = {}

            def call():
                try:
                    box["text"] = server.chat(prompt, schema, no_think=no_think)
                except BaseException as exc:          # noqa: BLE001 - handed back to the caller
                    box["error"] = exc

            thread = threading.Thread(target=call, daemon=True)
            thread.start()
            while thread.is_alive():
                thread.join(0.5)
                if stop.is_set():
                    server.stop()                      # the pending request fails: nothing more to wait for
                    raise Cancelled()
            if "error" in box:
                raise box["error"]
            return box["text"]

        try:
            yield generate
        finally:
            server.stop()

    @contextlib.contextmanager
    def comfy(self, doc: dict, settings, stop: threading.Event):
        """Yields a `ComfyRunner`; ComfyUI starts with the arguments the template was tested with."""
        stack = (doc.get("requires") or {}).get("stack") or {}
        server = ComfyServer(settings, stack.get("comfyui_args") or ())
        server.start()
        try:
            yield ComfyRunner(server.base_url, settings.comfyui_dir, stop, server.proc)
        finally:
            server.stop()


class ComfySession:
    """ONE ComfyUI for every image / video / music step: started at first use, closed explicitly.

    A failed start is remembered, so a batch does not retry it for each publication."""

    def __init__(self, engines: Engines, doc: dict, settings, stop: threading.Event):
        self.engines, self.doc, self.settings, self.stop = engines, doc, settings, stop
        self._stack = contextlib.ExitStack()
        self._runner: ComfyRunner | None = None
        self._error: BaseException | None = None

    @property
    def active(self) -> bool:
        return self._runner is not None

    def runner(self, timeout_s: int) -> ComfyRunner:
        if self._runner is None:
            if self._error is not None:
                raise self._error
            try:
                self._runner = self._stack.enter_context(self.engines.comfy(self.doc, self.settings, self.stop))
            except Cancelled:
                raise
            except Exception as exc:
                self._error = exc
                raise
        self._runner.timeout_s = timeout_s
        return self._runner

    def close(self) -> None:
        """Stop ComfyUI (frees the VRAM); a later `runner()` starts it again."""
        self._stack.close()
        self._runner = None


# ---------- helpers ----------

def _cores() -> SimpleNamespace:
    """Loads `shared/` and plugs the reader's settings into the shared modules."""
    shared_loader.load_shared()
    import importlib

    names = ("core.pipeline_settings", "content.paths", "content.emoji", "generation.exported_template",
             "generation.publication_plan", "generation.image_core", "generation.video_core",
             "generation.music_core", "generation.audio_mux", "generation.slide_render",
             "generation.video_loop", "generation.video_assembly", "generation.formats",
             "generation.prompt_fields")
    ns = SimpleNamespace()
    for name in names:
        setattr(ns, name.split(".")[-1], importlib.import_module(name))
    return ns


def _ffmpeg_finder(settings):
    ffmpeg = settings.ffmpeg

    def find(name: str = "ffmpeg") -> str:
        if name == "ffmpeg":
            return ffmpeg
        sibling = Path(ffmpeg).with_name(name + Path(ffmpeg).suffix)
        return str(sibling) if sibling.is_file() else name
    return find


def _truncate_hashtags(text: str, limit: int = 10) -> str:
    count = 0

    def keep(m):
        nonlocal count
        count += 1
        return m.group() if count <= limit else ""
    return re.sub(r"[ \t]+", " ", re.sub(r"#\w+", keep, text)).strip()


def expand(steps: list[dict], slides: int = 1, scenes: int = 1) -> list[dict]:
    """The plan with each `per` step repeated: [{"step", "index", "of"}]."""
    out = []
    for s in steps:
        count = {"post": 1, "slide": slides, "scene": scenes}[s["per"]]
        out += [{"step": s["step"], "index": i, "of": count} for i in range(count)]
    return out


class _Run:
    def __init__(self, doc, settings, progress, stop, engines, rng, session=None, tag=""):
        self.doc, self.settings, self.progress, self.stop = doc, settings, progress, stop
        self.engines, self.rng = engines, rng
        self.session = session or ComfySession(engines, doc, settings, stop)
        self.tpl = doc["template"]
        self.c = _cores()
        self.c.pipeline_settings.register(load_config=lambda: {}, ffmpeg_path=_ffmpeg_finder(settings))
        self.c.emoji.CACHE_DIR = str(_settings.app_dir() / "emoji_cache")
        self.content_type = self.c.prompt_fields.content_type_of(self.tpl)
        self.story: dict = {}
        self.token = f"{datetime.now():%H%M%S}{self.rng.randint(0, 999):03d}{tag}"
        self.paths: dict[str, str] = {}         # workflow files, by kind
        self.video: str | None = None           # current video (assembled, looped, then with music)
        self.anim: str | None = None            # first-slide clip of a carousel
        self.wav: str | None = None
        self.log_lines: list[str] = []

    # --- plumbing ---
    def say(self, message: str) -> None:
        log(message)
        self.log_lines.append(f"[{datetime.now():%H:%M:%S}] {message}")

    def check(self) -> None:
        if self.stop.is_set():
            raise Cancelled()

    def seed(self) -> int:
        seed = self.rng.randint(1, 2**31 - 1)
        self.say(f"Random seed {seed}")
        return seed

    def stem(self, label: str) -> str:
        return f"lam_{self.token}_{label}"

    def comfy_runner(self, timeout_s: int) -> ComfyRunner:
        return self.session.runner(timeout_s)

    def size(self, destination: str) -> tuple:
        return self.c.formats.size_for(destination)

    def move_output(self, produced: str, dest: Path) -> str:
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            dest.unlink()
        shutil.move(produced, dest)
        return str(dest)

    def prepare(self, work: Path) -> None:
        work.mkdir(parents=True, exist_ok=True)
        for kind in ("image", "video", "music"):
            graph = (self.doc.get("workflows") or {}).get(kind)
            if graph:
                path = work / f"workflow_{kind}.json"
                path.write_text(json.dumps(graph), encoding="utf-8")
                self.paths[kind] = str(path)

    # --- steps ---
    def write_text(self, llm_generate):
        writer = self.c.exported_template.writer_for(self.doc)
        return writer.write(llm_generate=llm_generate, should_continue=lambda: not self.stop.is_set(), index=1)

    def step_story(self, llm_generate=None) -> None:
        """Write the text. A batch passes the `llm_generate` of its one llama-server."""
        if llm_generate is None:
            with self.engines.llm(self.doc, self.settings, self.stop) as generate:
                parsed, stopped = self.write_text(generate)
        else:
            parsed, stopped = self.write_text(llm_generate)
        if stopped or self.stop.is_set():
            raise Cancelled()
        if not parsed:
            raise RuntimeError("The model did not produce a valid publication (see the journal).")
        field = "caption" if self.content_type == "carousel" else "story"
        if (parsed.get(field) or "").strip().lower() in ("useless", "published"):
            raise RuntimeError("The model declined to write this publication.")
        parsed[field] = _truncate_hashtags(parsed.get(field) or "")
        music = (parsed.get("music_prompt") or "").replace("<", "").replace(">", "").strip()
        parsed["music_prompt"] = music or str(self.tpl.get("music_prompt") or "").strip()
        parsed["content_type"] = self.content_type
        self.story = parsed
        self.say(f"Text written ({len(parsed[field])} characters)")

    def txt2img(self, dest: Path, *, slide=None, scene=None, label: str) -> str:
        ic = self.c.image_core
        prompt, destination = ic.image_request(self.story, self.content_type, slide_index=slide, scene_index=scene)
        runner = self.comfy_runner(IMAGE_TIMEOUT_S)
        stem = self.stem(label)
        produced = ic.txt2img(self.paths["image"], prompt=prompt, stem=stem, destination=destination,
                              execute=runner.execute, seed=self.seed())
        if not produced:
            raise RuntimeError("ComfyUI did not return the image.")
        return self.move_output(produced, dest)

    def step_image(self, work: Path) -> None:
        self.paths["image_file"] = self.txt2img(work / "image.png", label="image")

    def step_slide_image(self, work: Path, i: int) -> None:
        self.paths[f"raw_{i}"] = self.txt2img(work / f"raw_{i:02d}.png", slide=i, label=f"slide{i}")

    def slide_text(self, i: int) -> str:
        if not self.tpl.get("carousel_text_overlay", True):
            return ""
        return ((self.story.get("slides") or [])[i].get("text") or "")

    def step_carousel(self, out: Path) -> None:
        w, h = self.size("carousel_slide")
        for i in range(len(self.story["slides"])):
            dest = out / f"slide_{i:02d}.jpg"
            if not self.c.slide_render.render_slide(self.paths[f"raw_{i}"], str(dest), self.slide_text(i), w, h,
                                                    FONT_SIZE, FONT_COLOR, GRADIENT_ALPHA, None, None):
                raise RuntimeError(f"Slide {i + 1} could not be rendered.")
            self.paths[f"slide_{i}"] = str(dest)

    def run_video_workflow(self, image: str, prompt: str, label: str, work: Path) -> str:
        """Pose `image` in ComfyUI/input, run the video workflow, return the clip in `work`."""
        vc = self.c.video_core
        model = self.tpl.get("video_model") or ""
        graph = self.c.image_core.load_workflow(self.paths["video"])
        error, fl2v = vc.check_inputs(graph, model=model)
        if error:
            raise RuntimeError(error)
        runner = self.comfy_runner(VIDEO_TIMEOUT_S)
        os.makedirs(runner.input_dir, exist_ok=True)
        target = os.path.join(runner.input_dir, vc.INPUT_IMAGE_NAME)
        shutil.copyfile(image, target)
        stem = self.stem(label)
        graph = vc.prepare_video_workflow(graph, prompt=prompt, stem=stem, model=model,
                                          has_audio=False, fl2v_duration=fl2v, seed=self.seed())
        try:
            produced = runner.execute(graph, stem)
        finally:
            with contextlib.suppress(OSError):
                os.remove(target)
        if not produced:
            raise RuntimeError("ComfyUI did not return the video clip.")
        return self.move_output(produced[-1], work / f"{label}.mp4")

    def scene(self) -> dict:
        return (self.story.get("scenes") or [{}])[0]

    def step_scene_image(self, work: Path) -> None:
        self.paths["scene_image"] = self.txt2img(work / "scene_00.png", scene=0, label="scene")

    def step_scene_video(self, work: Path) -> None:
        prompt = self.c.video_core.single_scene_prompt(self.tpl, self.scene(), self.tpl.get("video_model") or "")
        self.paths["scene_clip"] = self.run_video_workflow(self.paths["scene_image"], prompt, "clip", work)

    def loop_kind(self) -> str:
        kind = str(self.tpl.get("video_loop") or "").strip()
        return kind if kind in self.c.video_loop.LOOP_KINDS else ""

    def loop(self, src: str, dst: str) -> str:
        kind = self.loop_kind()
        if not kind:
            return src
        fade = float(self.tpl.get("video_loop_crossfade_s") or self.c.video_loop.DEFAULT_CROSSFADE_S)
        self.c.video_loop.apply_loop(src, dst, kind, fade)
        return dst

    def step_assembly(self, work: Path) -> None:
        assembled = str(work / "assembled.mp4")
        self.c.video_assembly.concat_videos([self.paths["scene_clip"]], assembled)
        self.video = self.loop(assembled, str(work / "looped.mp4"))

    def step_slide_video(self, work: Path) -> None:
        """First slide of a carousel: the image alone is animated, the text laid back over the clip."""
        sr, vc, fm = self.c.slide_render, self.c.video_core, self.c.formats
        w, h = self.size("carousel_slide")
        slide = (self.story.get("slides") or [{}])[0]
        clean, overlay = str(work / "clean_00.jpg"), str(work / "overlay_00.png")
        layered = sr.render_slide_layers(self.paths["raw_0"], clean, overlay, self.slide_text(0), w, h,
                                         FONT_SIZE, FONT_COLOR, GRADIENT_ALPHA, None, None)
        source = fm.pad_to_video_ratio(clean, str(work / "padded_00.jpg")) or clean
        model = self.tpl.get("video_model") or ""
        prompt = vc.single_scene_prompt(self.tpl, {"image_prompt": slide.get("image_prompt"),
                                                   "video_prompt": slide.get("video_prompt")}, model)
        clip = self.run_video_workflow(source, prompt, "slide0", work)
        ratio = w / h
        chain = (f"[0:v]crop='min(iw,ih*{ratio:.6f})':'min(ih,iw/{ratio:.6f})',scale={w}:{h}[v0];"
                 + ("[v0][1:v]overlay=0:0[v]" if layered else "[v0]null[v]"))
        cmd = [self.c.pipeline_settings.ffmpeg_path(), "-y", "-i", clip]
        if layered:
            cmd += ["-i", overlay]
        dressed = str(work / "slide0_anim.mp4")
        cmd += ["-filter_complex", chain, "-map", "[v]", "-map", "0:a?", "-c:v", "libx264", "-preset", "fast",
                "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", dressed]
        self.c.audio_mux.ffmpeg_run(cmd, error_msg="ffmpeg could not lay the slide text over the clip")
        self.anim = self.loop(dressed, str(work / "slide0_loop.mp4"))

    def music_seconds(self) -> int:
        clip = self.video or self.anim
        seconds = self.c.paths.get_mp4_duration(clip) if clip else None
        return math.ceil(seconds) if seconds else DEFAULT_MUSIC_S

    def step_music(self, work: Path) -> None:
        runner = self.comfy_runner(MUSIC_TIMEOUT_S)
        wav = str(work / "music.wav")
        prompt = self.story.get("music_prompt") or "calm background music"
        graph = json.loads(Path(self.paths["music"]).read_text(encoding="utf-8"))
        seconds = self.music_seconds()
        self.c.music_core.render_comfy_music(graph, prompt=prompt, duration=seconds, stem=self.stem("music"),
                                             output_wav=wav, execute=runner.execute, seed=self.seed())
        self.c.audio_mux.normalize_wav_lufs(wav)
        self.wav = wav
        self.say(f"Music generated ({seconds}s)")

    def step_rebuild(self, work: Path, out: Path) -> None:
        am, paths = self.c.audio_mux, self.c.paths
        if self.content_type == "story":
            w, h = self.size("post_image")
            am.still_with_music(self.paths["image_file"], self.wav, str(out / "video.mp4"), resolution=f"{w}x{h}")
        elif self.content_type == "video":
            muxed = str(work / "with_music.mp4")
            am.mux_audio_into_video(self.video, self.wav, muxed, audio_volume=MUSIC_VOLUME,
                                    video_has_audio=paths.video_has_audio_stream(self.video),
                                    duck_existing_db=DUCK_DB, duck_release_ms=DUCK_RELEASE_MS)
            self.video = muxed
        else:
            w, h = self.size("carousel_slide")
            target = str(out / "slide_00.mp4")
            if self.anim:
                am.slide_with_music(self.wav, target, animation=self.anim,
                                    animation_has_audio=paths.video_has_audio_stream(self.anim), resolution=f"{w}x{h}")
            else:
                am.slide_with_music(self.wav, target, still=self.paths["slide_0"], resolution=f"{w}x{h}")

    # --- orchestration ---
    def execute_step(self, step: dict, work: Path, out: Path) -> None:
        name, i = step["step"], step["index"]
        if name == "story":
            self.step_story()
        elif name == "image":
            self.step_image(work)
        elif name == "image_slide":
            self.step_slide_image(work, i)
        elif name == "carousel":
            self.step_carousel(out)
        elif name == "carousel_slide_video":
            self.step_slide_video(work)
        elif name == "video_scene_image":
            self.step_scene_image(work)
        elif name == "video_scene":
            self.step_scene_video(work)
        elif name == "video_assembly":
            self.step_assembly(work)
        elif name == "music":
            self.step_music(work)
        elif name == "postprocess_rebuild":
            self.step_rebuild(work, out)
        else:
            raise RuntimeError(f"Unknown step {name!r}.")

    def finish(self, out: Path) -> list[str]:
        if self.content_type == "story":
            shutil.copyfile(self.paths["image_file"], out / "image.png")
        elif self.content_type == "video":
            shutil.copyfile(self.video, out / "video.mp4")
        elif self.anim and not (out / "slide_00.mp4").exists():
            shutil.copyfile(self.anim, out / "slide_00.mp4")
        text = self.story.get("caption" if self.content_type == "carousel" else "story") or ""
        (out / "caption.txt").write_text(text, encoding="utf-8")
        (out / "story.json").write_text(json.dumps(self.story, indent=2, ensure_ascii=False), encoding="utf-8")
        (out / "log.txt").write_text("\n".join(self.log_lines) + "\n", encoding="utf-8")
        return sorted(p.name for p in out.iterdir() if p.is_file() and p.name not in ("log.txt",))


def run(doc: dict, settings, progress: Progress, stop: threading.Event | None = None,
        engines: Engines | None = None, rng: random.Random | None = None) -> dict:
    """Generate one publication; returns {"dir", "files": [names], "caption"}.

    Raises `Cancelled` after Stop (engines stopped), `RuntimeError` for a failure explained in the message."""
    stop = stop or threading.Event()
    problems = settings.problems()
    if problems:
        raise RuntimeError(problems[0])
    run_ = _Run(doc, settings, progress, stop, engines or Engines(), rng or random.Random())
    c = run_.c
    c.exported_template.check_version(doc)
    plan = c.publication_plan.steps(run_.tpl)
    name = re.sub(r"[^\w.-]+", "_", doc.get("name") or "template")
    out = Path(settings.output_dir) / name / f"{datetime.now():%Y%m%d-%H%M%S}"
    work = out / "work"
    out.mkdir(parents=True, exist_ok=True)
    run_.prepare(work)
    run_.say(f"Generating one publication of {doc.get('name', '')} into {out}")

    steps = expand(plan)
    i = 0
    ok = False
    try:
        while i < len(steps):
            step = steps[i]
            run_.check()
            label = LABELS[step["step"]].format(n=step["index"] + 1, total=step["of"])
            text = f"Step {i + 1} of {len(steps)}: {label}"
            run_.say(text)
            progress(text, i / len(steps))
            run_.execute_step(step, work, out)
            if step["step"] == "story":          # the number of slides is known now
                steps = steps[:1] + expand(plan[1:], slides=len(run_.story.get("slides") or [1]))
            i += 1
            if run_.session.active and not any(s["step"] in COMFY_STEPS for s in steps[i:]):
                run_.session.close()             # ComfyUI is not needed any more: free the VRAM
        files = run_.finish(out)
        ok = True
    except Cancelled:
        run_.say("Stopped by the user.")
        raise
    except Exception as exc:
        run_.say(f"Failed: {exc}")
        raise
    finally:
        run_.session.close()
        if not ok:
            with contextlib.suppress(OSError):
                (out / "log.txt").write_text("\n".join(run_.log_lines) + "\n", encoding="utf-8")
    shutil.rmtree(work, ignore_errors=True)
    progress("Done", 1.0)
    return {"dir": str(out), "files": files, "caption": run_.story.get(
        "caption" if run_.content_type == "carousel" else "story") or ""}


MAX_PUBLICATIONS = 20
ItemCallback = Callable[[int, dict], None]   # (publication index from 0, {"state", "message", ...})


def _publication_dirs(settings, doc: dict, count: int) -> list[Path]:
    name = re.sub(r"[^\w.-]+", "_", doc.get("name") or "template")
    now = f"{datetime.now():%Y%m%d-%H%M%S}"
    base = Path(settings.output_dir) / name
    for attempt in range(1000):               # two batches in the same second must not share a folder
        stamp = now if attempt == 0 else f"{now}x{attempt}"
        dirs = [base / (stamp if count == 1 else f"{stamp}-{k + 1:02d}") for k in range(count)]
        if not any(d.exists() for d in dirs):
            break
    return dirs


def _reason(exc: BaseException) -> str:
    return str(exc) or type(exc).__name__


class _Pub:
    """One publication of a batch: its run, its folder, the steps still to do."""

    def __init__(self, index: int, run_: _Run, out: Path):
        self.index, self.run, self.out, self.work = index, run_, out, out / "work"
        self.todo: list[dict] = []
        self.alive = True


def run_many(doc: dict, settings, count: int, progress: Progress, stop: threading.Event | None = None,
             engines: Engines | None = None, rng: random.Random | None = None,
             on_item: ItemCallback | None = None) -> list[dict]:
    """Generate `count` publications of one template with the engines started only once.

    1. the text of every publication (llama-server started once, then stopped),
    2. one ComfyUI session for the images, videos and music of all of them (the montages in between
       run as they come), closed as soon as no publication needs it any more.

    A publication that fails is marked in error and the others go on. Returns one dict per publication:
    {"index", "state": "done"|"error", "dir", "files", "caption", "error"}.
    Raises `Cancelled` after Stop (engines stopped; `on_item` already reported what was finished) and
    `RuntimeError` when no publication could be attempted (a setting is missing, the text engine did not start).
    """
    stop = stop or threading.Event()
    engines = engines or Engines()
    rng = rng or random.Random()
    count = max(1, min(int(count), MAX_PUBLICATIONS))
    emit = on_item or (lambda index, info: None)
    problems = settings.problems()
    if problems:
        raise RuntimeError(problems[0])

    session = ComfySession(engines, doc, settings, stop)
    pubs = [_Pub(k, _Run(doc, settings, progress, stop, engines, rng, session, tag=f"{k:02d}"), out)
            for k, out in enumerate(_publication_dirs(settings, doc, count))]
    pubs[0].run.c.exported_template.check_version(doc)
    plan = pubs[0].run.c.publication_plan.steps(pubs[0].run.tpl)
    results: dict[int, dict] = {}
    done_steps, total_steps = 0, count

    shown = 0.0

    def report(text: str) -> None:
        nonlocal shown
        shown = max(shown, min(done_steps / max(total_steps, 1), 0.999))   # never goes back when the total grows
        progress(text, shown)

    def fail(pub: _Pub, exc: BaseException) -> None:
        pub.alive = False
        pub.run.say(f"Failed: {exc}")
        results[pub.index] = {"index": pub.index, "state": "error", "dir": str(pub.out), "files": [],
                              "caption": "", "error": _reason(exc)}
        with contextlib.suppress(OSError):
            pub.out.mkdir(parents=True, exist_ok=True)
            (pub.out / "log.txt").write_text("\n".join(pub.run.log_lines) + "\n", encoding="utf-8")
            (pub.out / "error.txt").write_text(_reason(exc) + "\n", encoding="utf-8")
        shutil.rmtree(pub.work, ignore_errors=True)
        emit(pub.index, {"state": "error", "message": _reason(exc), "dir": str(pub.out)})

    def stopped() -> None:
        for pub in pubs:
            if pub.index not in results:
                emit(pub.index, {"state": "stopped", "message": "Stopped."})

    for pub in pubs:
        emit(pub.index, {"state": "queued", "message": "Waiting"})
    pubs[0].run.say(f"Generating {count} publication(s) of {doc.get('name', '')}")
    try:
        # 1. the texts
        try:
            with engines.llm(doc, settings, stop) as generate:
                for pub in pubs:
                    pub.run.check()
                    text = f"Publication {pub.index + 1} of {count}: {LABELS['story']}"
                    emit(pub.index, {"state": "running", "message": LABELS["story"]})
                    report(text)
                    try:
                        pub.run.step_story(generate)
                    except Cancelled:
                        raise
                    except Exception as exc:
                        fail(pub, exc)
                    done_steps += 1
        except (Cancelled, RuntimeError) as exc:
            if isinstance(exc, Cancelled) or results:
                raise
            for pub in pubs:                  # the text engine itself did not start
                fail(pub, exc)
            raise RuntimeError(f"The text engine did not start: {exc}") from exc

        # 2. images, videos, music and montages
        for pub in pubs:
            if pub.alive:
                slides = len(pub.run.story.get("slides") or [1])
                pub.work.mkdir(parents=True, exist_ok=True)
                pub.run.prepare(pub.work)
                pub.todo = expand(plan[1:], slides=slides)
                total_steps += len(pub.todo)
        report("Starting the image engine")
        for pub in pubs:
            if not pub.alive:
                continue
            emit(pub.index, {"state": "running", "message": "Starting"})
            try:
                while pub.todo:
                    pub.run.check()
                    step = pub.todo[0]
                    label = LABELS[step["step"]].format(n=step["index"] + 1, total=step["of"])
                    emit(pub.index, {"state": "running", "message": label})
                    report(f"Publication {pub.index + 1} of {count}: {label}")
                    pub.run.say(f"Step: {label}")
                    pub.run.execute_step(step, pub.work, pub.out)
                    pub.todo.pop(0)
                    done_steps += 1
                    if session.active and not any(s["step"] in COMFY_STEPS
                                                  for p in pubs if p.alive for s in p.todo):
                        session.close()       # ComfyUI is not needed any more: free the VRAM
                files = pub.run.finish(pub.out)
                shutil.rmtree(pub.work, ignore_errors=True)
                caption = pub.run.story.get("caption" if pub.run.content_type == "carousel" else "story") or ""
                results[pub.index] = {"index": pub.index, "state": "done", "dir": str(pub.out), "files": files,
                                      "caption": caption, "error": ""}
                emit(pub.index, {"state": "done", "message": "Done", "dir": str(pub.out), "files": files,
                                 "caption": caption})
            except Cancelled:
                raise
            except Exception as exc:
                done_steps += len(pub.todo)   # what was left of this publication will not run
                fail(pub, exc)
    except Cancelled:
        for pub in pubs:
            if pub.index not in results and pub.out.exists():
                pub.run.say("Stopped by the user.")
                with contextlib.suppress(OSError):
                    (pub.out / "log.txt").write_text("\n".join(pub.run.log_lines) + "\n", encoding="utf-8")
        stopped()
        raise
    finally:
        session.close()
    progress("Done", 1.0)
    return [results[k] for k in sorted(results)]
