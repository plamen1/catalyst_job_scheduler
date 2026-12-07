import json

import pytest

from helper.cc_registry import RegistryError, load_registry, resolve_instance

VALID_ENTRY = {
    "base_url": "https://cc-east.example.com",
    "username": "svc-catalyst-job",
    "ca_bundle": "/etc/catalyst_job/dc-east-ca.pem",
    "credential_file": "/etc/credstore.encrypted/catalyst_job_master_credential__dc-east",
}


def _write(tmp_path, content):
    path = tmp_path / "catalyst_centers.json"
    path.write_text(content, encoding="utf-8")
    return path


def test_load_registry_missing_file_raises(tmp_path):
    with pytest.raises(RegistryError, match="not found"):
        load_registry(tmp_path / "missing.json")


def test_load_registry_invalid_json_raises(tmp_path):
    path = _write(tmp_path, "{not json")
    with pytest.raises(RegistryError, match="not valid JSON"):
        load_registry(path)


def test_load_registry_non_object_top_level_raises(tmp_path):
    path = _write(tmp_path, json.dumps([1, 2, 3]))
    with pytest.raises(RegistryError, match="must be a JSON object"):
        load_registry(path)


def test_load_registry_entry_not_object_raises(tmp_path):
    path = _write(tmp_path, json.dumps({"dc-east": "not-an-object"}))
    with pytest.raises(RegistryError, match="must be a JSON object"):
        load_registry(path)


def test_load_registry_entry_missing_field_raises(tmp_path):
    incomplete = dict(VALID_ENTRY)
    del incomplete["username"]
    path = _write(tmp_path, json.dumps({"dc-east": incomplete}))
    with pytest.raises(RegistryError, match="missing: username"):
        load_registry(path)


def test_load_registry_empty_object_is_valid(tmp_path):
    path = _write(tmp_path, "{}")
    assert load_registry(path) == {}


def test_load_registry_parses_valid_entry(tmp_path):
    path = _write(tmp_path, json.dumps({"dc-east": VALID_ENTRY}))
    registry = load_registry(path)
    instance = registry["dc-east"]
    assert instance.key == "dc-east"
    assert instance.base_url == VALID_ENTRY["base_url"]
    assert instance.username == VALID_ENTRY["username"]
    assert instance.ca_bundle == VALID_ENTRY["ca_bundle"]
    assert instance.credential_file == VALID_ENTRY["credential_file"]


def test_resolve_instance_unknown_key_raises(tmp_path):
    path = _write(tmp_path, json.dumps({"dc-east": VALID_ENTRY}))
    registry = load_registry(path)
    with pytest.raises(RegistryError, match="unknown catalyst_center 'dc-west'"):
        resolve_instance(registry, "dc-west")


def test_resolve_instance_returns_matching_entry(tmp_path):
    path = _write(tmp_path, json.dumps({"dc-east": VALID_ENTRY}))
    registry = load_registry(path)
    assert resolve_instance(registry, "dc-east").base_url == VALID_ENTRY["base_url"]
