"""Backward compatibility of the `.laim` format.

Every published version of the format keeps its fixture in `tests/fixtures/` for ever: a current
reader must open it, list its models and prepare the launch of its LLM. Never edit a fixture to
make a test pass; fix the reader.
"""
from pathlib import Path

import pytest

from local_ai_maker import llm_server, models, pipeline, template_file
from local_ai_maker import settings as _settings

FIX = Path(__file__).parent / "fixtures"
FIXTURES = sorted(FIX.glob("format_*.laim"))


def test_a_fixture_exists_for_each_published_version():
    assert {p.stem for p in FIXTURES} >= {"format_1_0", "format_1_1"}


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.stem)
def test_current_reader_opens_every_published_version(path):
    doc = template_file.load_template(path)
    assert doc["name"].startswith("fixture_format_")
    items = models.expand_items(doc)
    assert [i.role for i in items if i.is_llm] and len(items) >= 3
    assert all(i.url.startswith("https://") for i in items if i.is_llm)


def llm_files(doc):
    return [i for i in models.expand_items(doc) if i.is_llm]


def test_format_1_0_has_a_single_gguf_and_no_parts():
    doc = template_file.load_template(FIX / "format_1_0.laim")
    assert "parts" not in doc["llm"]["gguf"]
    assert [i.file for i in llm_files(doc)] == ["m.gguf"]


def test_format_1_1_lists_every_part_in_order():
    doc = template_file.load_template(FIX / "format_1_1.laim")
    files = llm_files(doc)
    assert [i.file for i in files] == ["Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf",
                                       "Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf"]
    assert all(i.hf_repo == "unsloth/Qwen4-35B-A3B-GGUF" and i.sha256 and i.size for i in files)
    assert files[0].file == doc["llm"]["gguf"]["file"]


def test_parts_share_one_folder_and_count_in_the_disk_needed(user_settings):
    doc = template_file.load_template(FIX / "format_1_1.laim")
    files = llm_files(doc)
    dests = [models.destination(user_settings, i) for i in files]
    assert len({d.parent for d in dests}) == 1
    assert models.bytes_needed(files, dests) == 7000


def test_llama_server_is_given_the_first_part(user_settings, monkeypatch):
    doc = template_file.load_template(FIX / "format_1_1.laim")
    seen = {}

    class Fake:
        def __init__(self, llama_server, gguf, ctx, server_args=""):
            seen["gguf"], seen["ctx"], seen["args"] = gguf, ctx, server_args

        def start(self):
            raise RuntimeError("stop here")

    monkeypatch.setattr(pipeline, "LlamaServer", Fake)
    with pytest.raises(RuntimeError):
        with pipeline.Engines().llm(doc, user_settings, None):
            pass
    assert seen["gguf"].endswith("Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf")
    cmd = llm_server.build_command("llama-server", seen["gguf"], seen["ctx"], 8080, seen["args"])
    assert cmd[cmd.index("-m") + 1] == seen["gguf"]


def test_format_1_0_reader_min_is_below_1_1():
    one0 = template_file.load_template(FIX / "format_1_0.laim")
    one1 = template_file.load_template(FIX / "format_1_1.laim")
    assert one0["requires"]["reader_min"] == "0.1.0" and one1["requires"]["reader_min"] == "0.2.0"


def test_a_reader_older_than_reader_min_refuses_1_1():
    doc = template_file.load_template(FIX / "format_1_1.laim")
    with pytest.raises(template_file.TemplateError):
        template_file.check_compat(doc, reader_version="0.1.0")


def test_a_newer_minor_is_accepted_and_a_newer_major_refused():
    doc = template_file.load_template(FIX / "format_1_1.laim")
    doc["format_version"] = "1.9"
    template_file.check_compat(doc)
    doc["format_version"] = "2.0"
    with pytest.raises(template_file.TemplateError):
        template_file.check_compat(doc)
