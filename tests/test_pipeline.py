"""Pipeline integration: a fake LLM and a fake ComfyUI runner drive the real shared-package cores.

Only what needs a GPU or ffmpeg is replaced (the engines, ffmpeg-backed montage functions): the
plan, the prompts, the workflow filling, the slide rendering and the file layout are the real ones.
Fixtures are synthetic; no account name, no real template.
"""
import contextlib
import json
import math
import os
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from local_ai_maker import pipeline, shared_loader
from local_ai_maker import settings as _settings
from local_ai_maker.comfy_exec import Cancelled

pytest.importorskip("pilmoji")
shared_loader.load_shared()

import generation.audio_mux as audio_mux  # noqa: E402
import generation.music_core as music_core  # noqa: E402
import generation.publication_plan as publication_plan  # noqa: E402
import generation.video_assembly as video_assembly  # noqa: E402
import generation.video_loop as video_loop  # noqa: E402
import content.paths as content_paths  # noqa: E402
from generation.formats import size_for  # noqa: E402

CLIP_SECONDS = 7.2

IMAGE_GRAPH = {
    "1": {"class_type": "CLIPTextEncode", "inputs": {"text": "PROMPT_TO_MODIFY"}},
    "2": {"class_type": "EmptyLatentImage", "inputs": {"width": 1, "height": 1, "batch_size": 1}},
    "3": {"class_type": "KSampler", "inputs": {"seed": 0}},
    "4": {"class_type": "SaveImage", "inputs": {"filename_prefix": "OUTPUT_FILENAME_PLACEHOLDER"}},
}
VIDEO_GRAPH = {
    "1": {"class_type": "LoadImage", "inputs": {"image": "INPUT_IMAGE_PLACEHOLDER"}},
    "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "PROMPT_TO_MODIFY"}},
    "3": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise_seed": 0}},
    "4": {"class_type": "SaveVideo", "inputs": {"filename_prefix": "OUTPUT_FILENAME_PLACEHOLDER"}},
}
MUSIC_GRAPH = {
    "1": {"class_type": "CLIPTextEncode", "inputs": {"text": "PROMPT_TO_MODIFY"}},
    "2": {"class_type": "EmptyLatentAudio", "inputs": {"seconds": 1}},
    "3": {"class_type": "KSampler", "inputs": {"seed": 0}},
    "4": {"class_type": "SaveAudio", "inputs": {"filename_prefix": "OUTPUT_FILENAME_PLACEHOLDER"}},
}

TEXTS = {
    "story": {"story": "A short caption #one #two", "image_prompt": "A synthetic cat on a roof",
              "music_prompt": "calm <ambient> pads"},
    "video": {"story": "A video caption #one", "music_prompt": "tense drums",
              "scenes": [{"image_prompt": "A synthetic cat at dusk", "video_prompt": "The cat jumps."}]},
    "carousel": {"caption": "A carousel caption #one", "music_prompt": "soft piano",
                 "slides": [{"text": "First slide", "image_prompt": "image one", "video_prompt": "it moves"},
                            {"text": "Second slide", "image_prompt": "image two"}]},
}


def make_doc(kind, *, music=False, animate=False):
    tpl = {"schema_version": 2, "name": "synthetic_tpl", "llm": "m.gguf", "image_model": "img",
           "content_type": kind, "gen_music": music}
    if kind == "video":
        tpl.update(video_model="vm", gen_video=True, video_scene_count=1)
    if kind == "carousel" and animate:
        tpl.update(video_model="vm", carousel_animate_first=True)
    return {
        "format_version": "1.0", "name": "synthetic_tpl", "content_type": kind, "template": tpl,
        "levels": {}, "account_text": "A synthetic account.",
        "workflows": {"image": IMAGE_GRAPH, "video": VIDEO_GRAPH, "music": MUSIC_GRAPH},
        "llm": {"gguf": {"role": "llm", "file": "m.gguf", "comfy_folder": None, "hf_repo": "o/r",
                         "hf_path": "m.gguf", "sha256": None, "size": 1, "license_url": None, "gated": False},
                "server_args": "--threads 2", "ctx": 4096},
    }


class FakeRunner:
    def __init__(self, root, stop, events):
        self.input_dir = str(root / "input")
        self.output_dir = str(root / "output")
        os.makedirs(self.input_dir, exist_ok=True)
        os.makedirs(self.output_dir, exist_ok=True)
        self.stop, self.events, self.timeout_s = stop, events, 0
        self.calls = []

    def execute(self, workflow, stem):
        if self.stop.is_set():
            raise Cancelled()
        graph = workflow.get("prompt", workflow)
        classes = {n["class_type"] for n in graph.values()}
        call = {"stem": stem, "graph": graph, "timeout": self.timeout_s,
                "input_files": sorted(os.listdir(self.input_dir))}
        self.calls.append(call)
        self.events.append("exec:" + ("music" if "SaveAudio" in classes else
                                      "video" if "SaveVideo" in classes else "image"))
        if "SaveAudio" in classes:
            out = os.path.join(self.output_dir, f"{stem}_00001_.flac")
            Path(out).write_bytes(b"fLaC")
        elif "SaveVideo" in classes:
            out = os.path.join(self.output_dir, f"{stem}_00001_.mp4")
            Path(out).write_bytes(b"mp4")
        else:
            out = os.path.join(self.output_dir, f"{stem}_00001_.png")
            Image.new("RGB", (96, 128), (40, 90, 160)).save(out)
        return [out]


class FakeEngines:
    def __init__(self, root, stop, texts, stop_in_llm=False):
        self.root, self.stop, self.texts, self.stop_in_llm = root, stop, texts, stop_in_llm
        self.events, self.prompts, self.runner = [], [], None

    @contextlib.contextmanager
    def llm(self, doc, settings, stop):
        self.events.append("llm:start")

        def generate(prompt, schema, images=None):
            self.prompts.append((prompt, schema))
            if self.stop_in_llm:
                stop.set()
                raise Cancelled()
            return json.dumps(self.texts)

        try:
            yield generate
        finally:
            self.events.append("llm:stop")

    @contextlib.contextmanager
    def comfy(self, doc, settings, stop):
        self.events.append("comfy:start")
        self.runner = FakeRunner(self.root, stop, self.events)
        try:
            yield self.runner
        finally:
            self.events.append("comfy:stop")


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Settings pointing to real (empty) files, and the ffmpeg-backed functions recorded."""
    comfy = tmp_path / "comfy"
    for d in ("comfy/models", "ggufs", "out"):
        (tmp_path / d).mkdir(parents=True)
    for f in ("python.exe", "llama-server.exe", "ffmpeg.exe"):
        (tmp_path / f).write_bytes(b"")
    settings = _settings.Settings(
        comfyui_dir=str(comfy), comfyui_python=str(tmp_path / "python.exe"),
        comfy_models_dir=str(comfy / "models"), llama_server=str(tmp_path / "llama-server.exe"),
        gguf_dir=str(tmp_path / "ggufs"), ffmpeg=str(tmp_path / "ffmpeg.exe"), output_dir=str(tmp_path / "out"))

    calls = []

    def writes(name, dst_index):
        def fake(*args, **kwargs):
            calls.append((name, args, kwargs))
            dst = args[dst_index] if len(args) > dst_index else kwargs.get("output_path")
            Path(dst).write_bytes(b"media")
            return dst
        return fake

    monkeypatch.setattr(video_assembly, "concat_videos", writes("concat_videos", 1))
    monkeypatch.setattr(video_loop, "apply_loop", writes("apply_loop", 1))
    monkeypatch.setattr(audio_mux, "mux_audio_into_video", writes("mux_audio_into_video", 2))
    monkeypatch.setattr(audio_mux, "still_with_music", writes("still_with_music", 2))
    monkeypatch.setattr(audio_mux, "slide_with_music", writes("slide_with_music", 1))
    monkeypatch.setattr(audio_mux, "ffmpeg_run", lambda cmd, **kw: (calls.append(("ffmpeg_run", cmd, kw)),
                                                                    Path(cmd[-1]).write_bytes(b"media")))
    monkeypatch.setattr(audio_mux, "normalize_wav_lufs", lambda wav, *a, **k: calls.append(("normalize", wav)))
    monkeypatch.setattr(music_core, "flac_to_wav", lambda flac, wav, *a: Path(wav).write_bytes(b"wav"))
    monkeypatch.setattr(music_core, "validate_wav", lambda wav: 12.0)
    monkeypatch.setattr(content_paths, "get_mp4_duration", lambda path: CLIP_SECONDS)
    monkeypatch.setattr(content_paths, "video_has_audio_stream", lambda path: True)
    return SimpleNamespace(settings=settings, calls=calls, root=comfy)


def run(env, doc, kind, **kw):
    stop = threading.Event()
    texts = kw.pop("texts", TEXTS[kind])
    engines = FakeEngines(env.root, stop, texts, stop_in_llm=kw.pop("stop_in_llm", False))
    labels = []
    result = pipeline.run(doc, env.settings, lambda label, fraction: labels.append(label), stop, engines)
    return result, engines, labels


def test_image_with_music(env):
    doc = make_doc("story", music=True)
    result, engines, labels = run(env, doc, "story")

    assert [l for l in labels if l.startswith("Step")] == [
        "Step 1 of 4: Writing the text", "Step 2 of 4: Generating the image",
        "Step 3 of 4: Generating the music", "Step 4 of 4: Adding the music"]
    assert engines.events == ["llm:start", "llm:stop", "comfy:start", "exec:image", "exec:music", "comfy:stop"]

    image_call, music_call = engines.runner.calls
    graph = image_call["graph"]
    assert graph["1"]["inputs"]["text"] == "A synthetic cat on a roof"
    assert (graph["2"]["inputs"]["width"], graph["2"]["inputs"]["height"]) == size_for("post_image")
    assert graph["4"]["inputs"]["filename_prefix"] == image_call["stem"]
    assert graph["3"]["inputs"]["seed"] > 0
    assert music_call["graph"]["1"]["inputs"]["text"] == "calm ambient pads"      # chevrons removed
    assert music_call["graph"]["2"]["inputs"]["seconds"] == pipeline.DEFAULT_MUSIC_S
    assert image_call["timeout"] == pipeline.IMAGE_TIMEOUT_S and music_call["timeout"] == pipeline.MUSIC_TIMEOUT_S

    name, args, kwargs = next(c for c in env.calls if c[0] == "still_with_music")
    assert args[0].endswith("image.png") and args[1].endswith("music.wav")
    assert kwargs["resolution"] == "%dx%d" % size_for("post_image")

    out = Path(result["dir"])
    assert result["files"] == ["caption.txt", "image.png", "story.json", "video.mp4"]
    assert (out / "caption.txt").read_text(encoding="utf-8") == "A short caption #one #two"
    assert not (out / "work").exists() and (out / "log.txt").read_text(encoding="utf-8")
    assert json.loads((out / "story.json").read_text(encoding="utf-8"))["image_prompt"].startswith("A synthetic")
    assert out.parent.name == "synthetic_tpl"


def test_image_without_music_stops_comfy_after_the_image(env):
    doc = make_doc("story")
    result, engines, _ = run(env, doc, "story")
    assert engines.events == ["llm:start", "llm:stop", "comfy:start", "exec:image", "comfy:stop"]
    assert result["files"] == ["caption.txt", "image.png", "story.json"]


def test_carousel_with_music(env):
    doc = make_doc("carousel", music=True)
    result, engines, labels = run(env, doc, "carousel")

    assert [l for l in labels if l.startswith("Step")] == [
        "Step 1 of 5: Writing the text",        # the number of slides is only known once it is written
        "Step 2 of 6: Generating slide 1 of 2",
        "Step 3 of 6: Generating slide 2 of 2", "Step 4 of 6: Rendering the slides",
        "Step 5 of 6: Generating the music", "Step 6 of 6: Adding the music"]
    assert engines.events == ["llm:start", "llm:stop", "comfy:start", "exec:image", "exec:image",
                              "exec:music", "comfy:stop"]
    assert [c["graph"]["1"]["inputs"]["text"] for c in engines.runner.calls[:2]] == ["image one", "image two"]
    assert (engines.runner.calls[0]["graph"]["2"]["inputs"]["width"],) == (size_for("carousel_slide")[0],)

    out = Path(result["dir"])
    assert result["files"] == ["caption.txt", "slide_00.jpg", "slide_00.mp4", "slide_01.jpg", "story.json"]
    with Image.open(out / "slide_01.jpg") as im:
        assert im.size == size_for("carousel_slide")
    name, args, kwargs = next(c for c in env.calls if c[0] == "slide_with_music")
    assert kwargs["still"].endswith("slide_00.jpg") and "animation" not in kwargs
    assert (out / "caption.txt").read_text(encoding="utf-8") == "A carousel caption #one"


def test_carousel_without_text_overlay_renders_plain_slides(env):
    doc = make_doc("carousel")
    doc["template"]["carousel_text_overlay"] = False
    result, _, _ = run(env, doc, "carousel")
    assert result["files"] == ["caption.txt", "slide_00.jpg", "slide_01.jpg", "story.json"]


def test_carousel_with_an_animated_first_slide(env):
    doc = make_doc("carousel", music=True, animate=True)
    result, engines, labels = run(env, doc, "carousel")

    steps = [l.split(": ", 1)[1] for l in labels if l.startswith("Step")]
    assert steps == ["Writing the text", "Generating slide 1 of 2", "Generating slide 2 of 2",
                     "Rendering the slides", "Animating the first slide", "Generating the music",
                     "Adding the music"]
    video_call = next(c for c in engines.runner.calls if "LoadImage" in {n["class_type"] for n in c["graph"].values()})
    assert video_call["input_files"] == ["input_video_source.png"]            # the first frame was posed
    assert video_call["graph"]["1"]["inputs"]["image"] == "input_video_source.png"
    assert "image one" in video_call["graph"]["2"]["inputs"]["text"] and "it moves" in video_call["graph"]["2"]["inputs"]["text"]
    assert os.listdir(engines.runner.input_dir) == []                          # and removed afterwards
    music_call = engines.runner.calls[-1]
    assert music_call["graph"]["2"]["inputs"]["seconds"] == math.ceil(CLIP_SECONDS)   # the clip's length

    name, args, kwargs = next(c for c in env.calls if c[0] == "slide_with_music")
    assert kwargs["animation"].endswith("slide0_anim.mp4") and kwargs["animation_has_audio"] is True
    assert any(c[0] == "ffmpeg_run" and "overlay=0:0" in " ".join(c[1]) for c in env.calls)
    assert "slide_00.mp4" in result["files"]


def test_video_with_music_and_a_loop(env):
    doc = make_doc("video", music=True)
    doc["template"].update(video_loop="crossfade", video_loop_crossfade_s=0.35)
    result, engines, labels = run(env, doc, "video")

    assert [l.split(": ", 1)[1] for l in labels if l.startswith("Step")] == [
        "Writing the text", "Generating the first frame", "Generating the video clip", "Assembling the video",
        "Generating the music", "Adding the music"]
    assert engines.events == ["llm:start", "llm:stop", "comfy:start", "exec:image", "exec:video",
                              "exec:music", "comfy:stop"]
    scene_call, video_call, music_call = engines.runner.calls
    assert (scene_call["graph"]["2"]["inputs"]["width"],
            scene_call["graph"]["2"]["inputs"]["height"]) == size_for("post_video")
    assert video_call["input_files"] == ["input_video_source.png"]
    assert video_call["graph"]["1"]["inputs"]["image"] == "input_video_source.png"
    assert "The cat jumps." in video_call["graph"]["2"]["inputs"]["text"]
    assert video_call["timeout"] == pipeline.VIDEO_TIMEOUT_S
    assert music_call["graph"]["2"]["inputs"]["seconds"] == math.ceil(CLIP_SECONDS)

    loop = next(c for c in env.calls if c[0] == "apply_loop")
    assert loop[1][2:] == ("crossfade", 0.35)
    name, args, kwargs = next(c for c in env.calls if c[0] == "mux_audio_into_video")
    assert args[0].endswith("looped.mp4") and args[1].endswith("music.wav")
    assert kwargs["video_has_audio"] is True and kwargs["audio_volume"] == pipeline.MUSIC_VOLUME
    assert result["files"] == ["caption.txt", "story.json", "video.mp4"]


def test_video_whose_music_comes_from_the_model_has_no_music_step(env):
    doc = make_doc("video", music=True)
    doc["template"]["minimax_music"] = True
    result, engines, labels = run(env, doc, "video")
    assert not any("music" in l.lower() for l in labels if l.startswith("Step"))
    assert engines.events[-2:] == ["exec:video", "comfy:stop"]
    assert not [c for c in env.calls if c[0] == "mux_audio_into_video"]
    assert result["files"] == ["caption.txt", "story.json", "video.mp4"]


def test_steps_follow_the_shared_plan(env):
    for kind, music, animate in (("story", True, False), ("video", True, False), ("carousel", False, True)):
        doc = make_doc(kind, music=music, animate=animate)
        _, _, labels = run(env, doc, kind)
        plan = publication_plan.steps(doc["template"])
        steps = pipeline.expand(plan, slides=2 if kind == "carousel" else 1)
        expected = [pipeline.LABELS[s["step"]].format(n=s["index"] + 1, total=s["of"]) for s in steps]
        assert [l.split(": ", 1)[1] for l in labels if l.startswith("Step")] == expected


def test_stop_during_the_text_stops_the_engine_and_raises(env):
    doc = make_doc("story", music=True)
    with pytest.raises(Cancelled):
        run(env, doc, "story", stop_in_llm=True)


def test_an_unsupported_format_is_refused_with_a_message(env):
    doc = make_doc("video")
    doc["template"]["gen_video_karaoke"] = True
    with pytest.raises(publication_plan.UnsupportedFormat):
        run(env, doc, "video")


def test_missing_settings_are_reported_before_anything_starts(env):
    env.settings.llama_server = ""
    with pytest.raises(RuntimeError, match="llama-server"):
        run(env, make_doc("story"), "story")


def test_a_failed_step_keeps_the_work_folder_and_the_log(env):
    doc = make_doc("story")
    with pytest.raises(RuntimeError, match="valid publication"):
        run(env, doc, "story", texts={"story": ""})
    out = next(Path(env.settings.output_dir).rglob("log.txt")).parent
    assert (out / "work").is_dir() and "Failed" in (out / "log.txt").read_text(encoding="utf-8")


# ---------- run_many: N publications, engines started once ----------

class SequenceEngines(FakeEngines):
    """A different text per publication; `None` makes the model decline (the text says "useless")."""

    def __init__(self, root, stop, texts_list, **kw):
        super().__init__(root, stop, {}, **kw)
        self.texts_list = texts_list
        self.calls = 0

    @contextlib.contextmanager
    def llm(self, doc, settings, stop):
        self.events.append("llm:start")

        def generate(prompt, schema, images=None):
            text = self.texts_list[self.calls]
            self.calls += 1
            return json.dumps(text if text is not None else {**TEXTS["story"], "story": "useless"})

        try:
            yield generate
        finally:
            self.events.append("llm:stop")


def run_many(env, doc, count, engines=None, kind="story", **kw):
    stop = kw.pop("stop", None) or threading.Event()
    engines = engines or FakeEngines(env.root, stop, TEXTS[kind])
    items, labels = [], []
    results = pipeline.run_many(doc, env.settings, count, lambda label, fraction: labels.append((label, fraction)),
                                stop, engines, on_item=lambda i, info: items.append((i, info["state"])), **kw)
    return results, engines, labels, items


def test_many_start_each_engine_once_and_write_one_folder_per_publication(env):
    doc = make_doc("story", music=True)
    results, engines, labels, items = run_many(env, doc, 3)

    assert engines.events == ["llm:start", "llm:stop", "comfy:start"] + ["exec:image", "exec:music"] * 3 + ["comfy:stop"]
    assert [r["state"] for r in results] == ["done"] * 3
    dirs = [Path(r["dir"]) for r in results]
    assert len({d.name for d in dirs}) == 3 and all(d.name.endswith(f"-0{k}") for k, d in enumerate(dirs, 1))
    assert all(d.parent.name == "synthetic_tpl" and (d / "caption.txt").is_file() and not (d / "work").exists()
               for d in dirs)
    assert results[0]["caption"] == "A short caption #one #two" and "image.png" in results[0]["files"]
    stems = [c["stem"] for c in engines.runner.calls]
    assert len(set(stems)) == len(stems)                                   # no output file shared between two publications
    fractions = [f for _, f in labels]
    assert fractions == sorted(fractions) and fractions[-1] == 1.0
    assert any(l.startswith("Publication 2 of 3") for l, _ in labels)
    states = [st for i, st in items if i == 0]
    assert states[0] == "queued" and states[-1] == "done" and "running" in states


def test_many_with_a_single_publication_keeps_the_plain_folder_name(env):
    results, _, _, _ = run_many(env, make_doc("story"), 1)
    assert not Path(results[0]["dir"]).name.endswith("-01")


def test_many_count_is_bounded(env):
    results, _, _, _ = run_many(env, make_doc("story"), 99)
    assert len(results) == pipeline.MAX_PUBLICATIONS
    results, _, _, _ = run_many(env, make_doc("story"), 0)
    assert len(results) == 1


def test_many_carousel_and_video_formats(env):
    results, engines, _, _ = run_many(env, make_doc("carousel", music=True), 2, kind="carousel")
    assert [r["state"] for r in results] == ["done", "done"]
    assert engines.events.count("comfy:start") == 1 and engines.events.count("exec:image") == 4
    assert "slide_01.jpg" in results[1]["files"]
    results, engines, _, _ = run_many(env, make_doc("video", music=True), 2, kind="video")
    assert engines.events.count("comfy:start") == 1 and engines.events.count("exec:video") == 2
    assert [r["files"] for r in results] == [["caption.txt", "story.json", "video.mp4"]] * 2


def test_many_a_text_that_fails_does_not_stop_the_others(env):
    stop = threading.Event()
    engines = SequenceEngines(env.root, stop, [TEXTS["story"], None, TEXTS["story"]])
    results, engines, _, items = run_many(env, make_doc("story"), 3, engines=engines, stop=stop)

    assert [r["state"] for r in results] == ["done", "error", "done"]
    assert "declined" in results[1]["error"]
    bad = Path(results[1]["dir"])
    assert "declined" in (bad / "error.txt").read_text(encoding="utf-8") and (bad / "log.txt").is_file()
    assert not (bad / "work").exists()
    assert engines.events.count("llm:start") == 1 and engines.events.count("exec:image") == 2
    assert (1, "error") in items


def test_many_a_comfy_step_that_fails_does_not_stop_the_others(env, monkeypatch):
    stop = threading.Event()
    engines = FakeEngines(env.root, stop, TEXTS["story"])
    original = FakeRunner.execute
    seen = []

    def flaky(self, workflow, stem):
        seen.append(stem)
        if len(seen) == 2:
            raise RuntimeError("ComfyUI ran out of memory")
        return original(self, workflow, stem)

    monkeypatch.setattr(FakeRunner, "execute", flaky)
    results, engines, _, _ = run_many(env, make_doc("story"), 3, engines=engines, stop=stop)
    assert [r["state"] for r in results] == ["done", "error", "done"]
    assert results[1]["error"] == "ComfyUI ran out of memory"
    assert engines.events == ["llm:start", "llm:stop", "comfy:start", "exec:image", "exec:image", "comfy:stop"]


def test_a_publication_that_fails_keeps_its_text_and_the_images_already_made(env, monkeypatch):
    """The video clip fails (RAM, 29/11/2026): the first frame and the caption stay in the output."""
    original = FakeRunner.execute

    def no_clip(self, workflow, stem):
        if stem.endswith("_clip"):
            return []
        return original(self, workflow, stem)

    monkeypatch.setattr(FakeRunner, "execute", no_clip)
    results, _, _, _ = run_many(env, make_doc("video"), 1, kind="video")
    assert results[0]["state"] == "error"
    out = Path(results[0]["dir"])
    assert (out / "scene_00.png").is_file()
    assert (out / "caption.txt").read_text(encoding="utf-8") == TEXTS["video"]["story"]
    assert json.loads((out / "story.json").read_text(encoding="utf-8"))["scenes"]
    assert (out / "error.txt").is_file() and not (out / "work").exists()


def test_many_stop_marks_the_rest_stopped_and_frees_the_engines(env, monkeypatch):
    stop = threading.Event()
    engines = FakeEngines(env.root, stop, TEXTS["story"])
    original = FakeRunner.execute
    count = []

    def stopping(self, workflow, stem):
        count.append(stem)
        if len(count) == 2:
            stop.set()
        return original(self, workflow, stem)

    monkeypatch.setattr(FakeRunner, "execute", stopping)
    items = []
    with pytest.raises(Cancelled):
        pipeline.run_many(make_doc("story"), env.settings, 3, lambda *a: None, stop, engines,
                          on_item=lambda i, info: items.append((i, info["state"])))
    assert engines.events[-1] == "comfy:stop"
    assert (0, "done") in items and (1, "stopped") in items and (2, "stopped") in items


def test_many_a_text_engine_that_does_not_start_raises_a_clear_error(env):
    class Broken(FakeEngines):
        @contextlib.contextmanager
        def llm(self, doc, settings, stop):
            raise RuntimeError("llama-server exited early")
            yield

    stop = threading.Event()
    with pytest.raises(RuntimeError, match="text engine did not start"):
        run_many(env, make_doc("story"), 2, engines=Broken(env.root, stop, TEXTS["story"]), stop=stop)


def test_many_reports_a_missing_setting_before_anything_starts(env):
    env.settings.ffmpeg = ""
    with pytest.raises(RuntimeError, match="ffmpeg"):
        run_many(env, make_doc("story"), 2)
