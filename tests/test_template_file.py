import json

import pytest

from local_ai_maker import template_file as tf


def test_load_ok(tmp_path, sample_doc):
    p = tmp_path / "t.laim"
    p.write_text(json.dumps(sample_doc), encoding="utf-8")
    assert tf.load_template(p)["name"] == "sample_template"


def test_newer_major_refused(sample_doc):
    sample_doc["format_version"] = "2.0"
    with pytest.raises(tf.TemplateError) as e:
        tf.check_compat(sample_doc)
    assert "newer" in str(e.value) and "Update" in e.value.action


def test_newer_minor_accepted(sample_doc):
    sample_doc["format_version"] = "1.7"
    tf.check_compat(sample_doc)


def test_reader_min_refused(sample_doc):
    sample_doc["requires"]["reader_min"] = "0.2.0"
    with pytest.raises(tf.TemplateError) as e:
        tf.check_compat(sample_doc, reader_version="0.1.0")
    assert "0.2.0" in str(e.value) and e.value.action


def test_reader_min_equal_ok(sample_doc):
    tf.check_compat(sample_doc, reader_version="0.1.0")


def test_version_compare_is_numeric(sample_doc):
    sample_doc["requires"]["reader_min"] = "0.9.0"
    tf.check_compat(sample_doc, reader_version="0.10.0")


def test_missing_format_version():
    with pytest.raises(tf.TemplateError):
        tf.check_compat({})


def test_bad_files(tmp_path):
    (tmp_path / "bad.laim").write_text("{nope", encoding="utf-8")
    with pytest.raises(tf.TemplateError):
        tf.load_template(tmp_path / "bad.laim")
    with pytest.raises(tf.TemplateError):
        tf.load_template(tmp_path / "missing.laim")


def test_only_a_laim_file_opens(tmp_path, sample_doc):
    """A template is a .laim: a .json, even a valid export, is refused with what to do."""
    p = tmp_path / "t.json"
    p.write_text(json.dumps(sample_doc), encoding="utf-8")
    with pytest.raises(tf.TemplateError) as err:
        tf.load_template(p)
    assert ".laim" in str(err.value) and ".laim" in err.value.action
    upper = tmp_path / "T.LAIM"
    upper.write_text(json.dumps(sample_doc), encoding="utf-8")
    assert tf.load_template(upper)["name"] == "sample_template"
