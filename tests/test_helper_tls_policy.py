import json

import pytest

from helper.tls_policy import TlsPolicyError, load_tls_policy


def _write(tmp_path, content):
    path = tmp_path / "tls_policy.json"
    path.write_text(content, encoding="utf-8")
    return path


def test_load_missing_file_raises(tmp_path):
    with pytest.raises(TlsPolicyError, match="not found"):
        load_tls_policy(tmp_path / "missing.json")


def test_load_invalid_json_raises(tmp_path):
    path = _write(tmp_path, "{not json")
    with pytest.raises(TlsPolicyError, match="not valid JSON"):
        load_tls_policy(path)


def test_load_non_object_top_level_raises(tmp_path):
    path = _write(tmp_path, json.dumps([1, 2, 3]))
    with pytest.raises(TlsPolicyError, match="must be a JSON object"):
        load_tls_policy(path)


def test_load_missing_field_raises(tmp_path):
    path = _write(tmp_path, json.dumps({"verify": False}))
    with pytest.raises(TlsPolicyError, match="missing: ca_bundle"):
        load_tls_policy(path)


def test_load_verify_must_be_boolean(tmp_path):
    path = _write(tmp_path, json.dumps({"ca_bundle": "/x/ca.pem", "verify": "false"}))
    with pytest.raises(TlsPolicyError, match="must be a JSON boolean"):
        load_tls_policy(path)


def test_load_ca_bundle_must_be_non_empty_string(tmp_path):
    path = _write(tmp_path, json.dumps({"ca_bundle": "", "verify": False}))
    with pytest.raises(TlsPolicyError, match="non-empty string"):
        load_tls_policy(path)


def test_load_parses_valid_policy(tmp_path):
    path = _write(
        tmp_path, json.dumps({"ca_bundle": "/etc/ssl/ca.pem", "verify": False})
    )
    policy = load_tls_policy(path)
    assert policy.ca_bundle == "/etc/ssl/ca.pem"
    assert policy.verify is False
