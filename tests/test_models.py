import hashlib
import os
from pathlib import Path

import pytest

from local_ai_maker import models


def test_expand_items_and_destinations(sample_doc, user_settings):
    items = models.expand_items(sample_doc)
    assert [i.file for i in items] == ["unet.safetensors", "gated.safetensors", "m.gguf"]
    dests = [models.destination(user_settings, i) for i in items]
    root = Path(user_settings.comfy_models_dir)
    assert dests[0] == root / "diffusion_models" / "unet.safetensors"
    assert dests[1] == root / "vae" / "gated.safetensors"
    assert dests[2] == Path(user_settings.gguf_dir) / "m.gguf"
    assert items[2].is_llm
    # URL built from the repo when the entry has none
    assert items[1].url == "https://huggingface.co/org/gated/resolve/main/gated.safetensors"


def test_snapshot_entry(user_settings):
    doc = {"models": [{"role": "image", "file": "snap", "comfy_folder": "text_encoders", "hf_repo": "o/r",
                       "hf_path": "dir", "files": [{"path": "a.json", "size": 1}, {"path": "sub/b.bin", "size": 2}]}]}
    items = models.expand_items(doc)
    dests = [models.destination(user_settings, i) for i in items]
    root = Path(user_settings.comfy_models_dir) / "text_encoders" / "snap"
    assert dests == [root / "a.json", root / "sub" / "b.bin"]
    assert items[1].url == "https://huggingface.co/o/r/resolve/main/dir/sub/b.bin"


def test_license_page_for_gated(sample_doc):
    items = models.expand_items(sample_doc)
    assert items[0].license_page == "https://example.org/license"
    assert items[1].license_page == "https://huggingface.co/org/gated"


def _item(size=None, sha=None, **kw):
    return models.Item(role="image", file="f.bin", rel_dir="", rel_path="f.bin", url=kw.pop("url", ""),
                       sha256=sha, size=size, license_url=None, gated=kw.pop("gated", False), **kw)


def test_states(tmp_path):
    data = b"hello world"
    sha = hashlib.sha256(data).hexdigest()
    dest = tmp_path / "f.bin"
    item = _item(len(data), sha)
    assert models.check_state(item, dest) == "absent"
    dest.write_bytes(b"short")
    assert models.check_state(item, dest) == "wrong_size"
    dest.write_bytes(b"x" * len(data))
    assert models.check_state(item, dest) == "corrupt"
    dest.write_bytes(data)
    # same size, rewritten within the clock tick: Windows can keep the same mtime, so the sha cache
    # would answer for the previous bytes. Move the mtime like a real download would.
    st = dest.stat()
    os.utime(dest, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    assert models.check_state(item, dest) == "present"


def test_sha_cached_until_file_changes(tmp_path, monkeypatch):
    dest = tmp_path / "f.bin"
    dest.write_bytes(b"abc")
    calls = []
    real = models.sha256_of
    monkeypatch.setattr(models, "sha256_of", lambda p, progress=None: calls.append(1) or real(p))
    models.verified_sha(dest)
    models.verified_sha(dest)
    assert len(calls) == 1
    dest.write_bytes(b"abcd")
    models.verified_sha(dest)
    assert len(calls) == 2


def test_auth_headers_only_gated_https_huggingface():
    gated, free = _item(gated=True), _item(gated=False)
    hf = "https://huggingface.co/a/b/resolve/main/x"
    assert models.auth_headers(gated, hf, "tok") == {"Authorization": "Bearer tok"}
    assert models.auth_headers(free, hf, "tok") == {}
    assert models.auth_headers(gated, hf, None) == {}
    assert models.auth_headers(gated, "https://evil.example.com/x", "tok") == {}
    assert models.auth_headers(gated, "https://huggingface.co.evil.com/x", "tok") == {}
    assert models.auth_headers(gated, "http://huggingface.co/x", "tok") == {}


def test_download_fresh_and_resume(server, tmp_path):
    data = bytes(range(256)) * 400
    sha = server.add("/m.bin", data)
    item = _item(len(data), sha, url=server.base + "/m.bin")
    dest = tmp_path / "out" / "m.bin"
    dest.parent.mkdir()
    (tmp_path / "out" / "m.bin.part").write_bytes(data[:30000])   # interrupted earlier
    seen = []
    models.download_item(item, dest, on_bytes=lambda d, reset=False: seen.append(d))
    assert dest.read_bytes() == data
    assert not (tmp_path / "out" / "m.bin.part").exists()
    assert server.requests[0]["range"] == "bytes=30000-"
    assert seen[-1] == len(data)
    assert models.check_state(item, dest) == "present"


def test_download_wrong_sha_refused(server, tmp_path):
    server.add("/m.bin", b"real content")
    item = _item(12, "f" * 64, url=server.base + "/m.bin")
    dest = tmp_path / "m.bin"
    with pytest.raises(models.ChecksumError):
        models.download_item(item, dest)
    assert not dest.exists() and not (tmp_path / "m.bin.part").exists()


def test_download_http_error(server, tmp_path):
    item = _item(3, None, url=server.base + "/missing")
    with pytest.raises(models.DownloadError):
        models.download_item(item, tmp_path / "x")


def test_token_not_sent_to_local_server(server, tmp_path):
    server.add("/m.bin", b"abc")
    item = _item(3, None, url=server.base + "/m.bin", gated=True)
    models.download_item(item, tmp_path / "m.bin", token="secret-token")
    assert server.requests[0]["auth"] is None


def test_download_missing_checks_disk_first(tmp_path, user_settings, sample_doc, monkeypatch):
    sample_doc["models"][0]["size"] = 10 * 1024**4   # 10 TiB
    items = models.expand_items(sample_doc)
    progress = models.Progress()
    with pytest.raises(models.NotEnoughDisk):
        models.download_missing(items, user_settings, progress)
    assert progress.snapshot()["state"] == "error"
    assert not list(Path(user_settings.comfy_models_dir).rglob("*.part"))


def test_download_missing_end_to_end(server, user_settings):
    a, b = b"a" * 1000, b"b" * 2000
    doc = {"models": [
        {"role": "image", "file": "a.bin", "comfy_folder": "loras", "url": server.base + "/a", "size": 1000, "sha256": server.add("/a", a)},
        {"role": "image", "file": "b.bin", "comfy_folder": "vae", "url": server.base + "/b", "size": 2000, "sha256": server.add("/b", b)},
    ]}
    progress = models.Progress()
    models.download_missing(models.expand_items(doc), user_settings, progress)
    snap = progress.snapshot()
    assert snap["state"] == "done" and snap["done"] == 3000 == snap["total"]
    root = Path(user_settings.comfy_models_dir)
    assert (root / "loras" / "a.bin").read_bytes() == a
    n = len(server.requests)
    models.download_missing(models.expand_items(doc), user_settings, models.Progress())
    assert len(server.requests) == n          # nothing downloaded twice
