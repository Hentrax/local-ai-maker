import json
import time

from local_ai_maker import journal, settings
from local_ai_maker import shared_loader


def test_roundtrip_and_no_token_in_file(home):
    s = settings.Settings(comfyui_dir="C:/comfy", comfy_port=9000)
    settings.save(s)
    assert settings.load().comfyui_dir == "C:/comfy" and settings.load().comfy_port == 9000
    assert "token" not in settings.settings_path().read_text().lower()
    assert not list(settings.settings_path().parent.glob(".settings-*"))


def test_load_ignores_unknown_and_corrupt(home):
    settings.settings_path().parent.mkdir(parents=True)
    settings.settings_path().write_text(json.dumps({"ffmpeg": "f", "future_key": 1}))
    assert settings.load().ffmpeg == "f"
    settings.settings_path().write_text("{bad")
    assert settings.load() == settings.Settings()


def test_problems_lists_missing_paths(user_settings):
    msgs = user_settings.problems()
    assert any("ffmpeg" in m for m in msgs) and any("llama-server" in m for m in msgs)
    assert not any("GGUF" in m for m in msgs)


def test_journal_redacts_tokens(home):
    journal.log("auth with hf_abcdefghijklmnop and Bearer abc123xyz")
    text = settings.log_path().read_text(encoding="utf-8")
    assert "hf_abcdef" not in text and "abc123xyz" not in text and "[secret]" in text
    assert "hf_abcdef" not in " ".join(journal.tail())


def test_shared_loader(tmp_path):
    d = tmp_path / "shared"
    d.mkdir()
    (d / "README.md").write_text("x")
    assert not shared_loader.shared_present(d)
    try:
        shared_loader.load_shared(d)
        assert False
    except shared_loader.SharedPackageMissing as e:
        assert "shared" in str(e)
    (d / "generation").mkdir()
    assert shared_loader.load_shared(d) == d
