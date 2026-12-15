import json
import time

import pytest

pytest.importorskip("httpx")
from fastapi.testclient import TestClient

from local_ai_maker import settings
from local_ai_maker.app import create_app


@pytest.fixture
def client(user_settings):
    settings.save(user_settings)
    return TestClient(create_app())


def test_open_template_and_summary(client, sample_doc, tmp_path):
    p = tmp_path / "t.laim"
    p.write_text(json.dumps(sample_doc))
    r = client.post("/api/template/open", json={"path": str(p)})
    assert r.status_code == 200
    s = r.json()
    assert s["name"] == "sample_template" and "measured" not in s
    assert [m["state"] for m in s["models"]] == ["absent"] * 3
    assert {x["name"] for x in s["stack"]} == {"ComfyUI", "llama.cpp"}
    assert s["hardware"]["required"]["vram_gb"] == 12


def test_open_refused_template_gives_message_and_action(client, sample_doc, tmp_path):
    sample_doc["requires"]["reader_min"] = "9.0.0"
    p = tmp_path / "t.laim"
    p.write_text(json.dumps(sample_doc))
    r = client.post("/api/template/open", json={"path": str(p)})
    assert r.status_code == 400
    assert "9.0.0" in r.json()["detail"]["message"] and r.json()["detail"]["action"]


def test_generate_reports_what_is_missing_in_the_settings(client, sample_doc, tmp_path):
    p = tmp_path / "t.laim"
    p.write_text(json.dumps(sample_doc))
    client.post("/api/template/open", json={"path": str(p)})
    assert client.post("/api/generate").status_code == 200
    for _ in range(50):
        st = client.get("/api/generate/status").json()
        if st["state"] != "running":
            break
        time.sleep(0.05)
    assert st["state"] == "error" and "is not set" in st["message"]


def test_stop_without_a_generation_is_harmless(client):
    assert client.post("/api/generate/stop").json() == {"ok": True}


def test_settings_never_expose_token(client):
    assert "hf_token" not in client.get("/api/settings").json()
    r = client.post("/api/settings", json={"ffmpeg": "x.exe", "comfy_port": 9001})
    assert r.status_code == 200
    assert client.get("/api/settings").json()["ffmpeg"] == "x.exe"


def test_no_template_open(client):
    assert client.get("/api/template").status_code == 404


def test_opening_a_template_is_remembered_for_the_update_check_and_endpoints_answer(client, sample_doc, tmp_path, monkeypatch):
    from local_ai_maker import updates

    sample_doc["exported_from"] = {"meta_prompt_id": "abc"}
    p = tmp_path / "t.laim"
    p.write_text(json.dumps(sample_doc))
    client.post("/api/template/open", json={"path": str(p)})
    assert updates.opened_templates() == {"sample_template": "abc"}
    monkeypatch.setattr(updates, "_get_json", lambda url: (_ for _ in ()).throw(OSError("offline")))
    r = client.post("/api/updates/check")
    assert r.status_code == 200 and r.json()["app"] is None
    assert client.get("/api/updates").status_code == 200
