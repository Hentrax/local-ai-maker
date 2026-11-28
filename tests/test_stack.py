from local_ai_maker import stack


def test_parse_comfy_required():
    assert stack.parse_comfy_required("5f0d863 (2026-11-27)") == ("5f0d863", "2026-11-27")
    assert stack.parse_comfy_required("5F0D863") == ("5f0d863", "")
    assert stack.parse_comfy_required("") == ("", "")


def test_parse_llama_build():
    assert stack.parse_llama_build("version: 12418 (abc1234)\nbuilt with MSVC") == "12418"
    assert stack.parse_llama_build("") == ""


def test_compare_comfy():
    assert stack.compare_comfy("5f0d863 (2026-11-27)", "5f0d863", "2026-11-27").status == "up to date"
    assert stack.compare_comfy("5f0d863 (2026-11-27)", "1234567", "2026-12-01").status == "different"
    assert stack.compare_comfy("5f0d863", "", "").status == "unknown"


def test_compare_build():
    assert stack.compare_build("llama.cpp", "12418", "12418").status == "up to date"
    assert stack.compare_build("llama.cpp", "12418", "12000").status == "different"
    assert stack.compare_build("llama.cpp", "12418", "").status == "unknown"


def test_check_without_installation(user_settings, sample_doc):
    res = stack.check(sample_doc["requires"]["stack"], user_settings)
    assert {r.name: r.status for r in res} == {"ComfyUI": "unknown", "llama.cpp": "unknown"}
