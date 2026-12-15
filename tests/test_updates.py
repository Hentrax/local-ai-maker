"""Update notifications: pure comparisons, no network."""
from local_ai_maker import settings as _settings
from local_ai_maker import updates as up


def test_version_comparison_is_numeric_and_tolerant():
    assert up.is_newer("0.10.0", "0.9.0")
    assert up.is_newer("v0.2.1", "0.2.0")
    assert not up.is_newer("0.2", "0.2.0")
    assert not up.is_newer("0.1.9", "0.2.0")
    assert not up.is_newer("garbage", "0.2.0") and not up.is_newer("0.3.0", "x")


def test_app_update():
    rel = {"tag_name": "v0.3.0", "html_url": "https://github.com/Hentrax/local-ai-maker/releases/tag/v0.3.0"}
    assert up.app_update(rel, "0.2.0") == {"version": "0.3.0", "url": rel["html_url"]}
    assert up.app_update(rel, "0.3.0") is None
    assert up.app_update(None, "0.2.0") is None and up.app_update({"message": "Not Found"}, "0.2.0") is None


def index(**tpl):
    base = {"name": "t", "file": "t.laim", "meta_prompt_id": "new", "format_version": "1.0", "reader_min": "0.1.0"}
    return {"packs": [{"id": "p", "title": "P", "free": True, "url": "https://shop.example/p",
                       "templates": [{**base, **tpl}]}]}


def test_newer_template_detected_by_meta_prompt_id():
    assert up.newer_templates({"t": "old"}, index(), "0.2.0") == [
        {"name": "t", "url": "https://shop.example/p", "needs_reader_update": False}]
    assert up.newer_templates({"t": "new"}, index(), "0.2.0") == []
    assert up.newer_templates({"other": "old"}, index(), "0.2.0") == []


def test_pack_without_url_falls_back_to_the_site_and_reader_requirement_is_said():
    idx = index(reader_min="0.5.0")
    del idx["packs"][0]["url"]
    [t] = up.newer_templates({"t": "old"}, idx, "0.2.0")
    assert t["url"] == up.DEFAULT_PACK_URL and t["needs_reader_update"] is True


def test_unreadable_index_is_silent():
    for bad in (None, [], {"packs": "x"}, {"packs": [None, {"templates": [1]}]}):
        assert up.newer_templates({"t": "old"}, bad, "0.2.0") == []


def test_daily_cadence():
    assert up.is_due(None, 1000)
    assert not up.is_due(1000, 1000 + 3600)
    assert up.is_due(1000, 1000 + up.INTERVAL_S)
    assert up.is_due(5000, 1000)          # clock went back


def test_check_reads_once_a_day_and_fails_silently(home):
    calls = []

    def fetch(url):
        calls.append(url)
        if url == up.RELEASE_API:
            return {"tag_name": "v9.0.0", "html_url": "https://github.com/x/y/releases/tag/v9.0.0"}
        raise OSError("offline")

    up.remember_opened({"name": "t", "exported_from": {"meta_prompt_id": "old"}})
    view = up.check(now=10_000, fetch=fetch)
    assert view["app"]["version"] == "9.0.0" and view["templates"] == [] and view["ok"]
    up.check(now=10_100, fetch=fetch)
    assert len(calls) == 2                                  # second call came from the remembered answer
    up.check(now=10_000 + up.INTERVAL_S + 1, fetch=fetch)
    assert len(calls) == 4


def test_everything_failing_is_not_an_error(home):
    def boom(url):
        raise OSError("offline")

    view = up.check(force=True, fetch=boom)
    assert view["ok"] is False and view["app"] is None and view["templates"] == []


def test_setting_off_stops_the_automatic_check_but_not_a_click(home):
    _settings.save(_settings.Settings(check_updates=False))
    calls = []
    up.check(now=1, fetch=lambda u: calls.append(u) or {})
    assert calls == []
    up.check(force=True, fetch=lambda u: calls.append(u) or {})
    assert len(calls) == 2


def test_default_setting_is_on():
    assert _settings.Settings().check_updates is True
