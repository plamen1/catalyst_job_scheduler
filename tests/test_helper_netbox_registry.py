import subprocess
from pathlib import Path

import pytest

from helper import netbox_registry


def _fake_run(stdout="", returncode=0, stderr=""):
    def fake_run(cmd, **kwargs):
        assert cmd[0] == "ansible-inventory"
        assert cmd[1] == "--list"
        assert cmd[2] == "-i"
        assert cmd[4] == "-e"
        assert cmd[5].startswith("@")
        if returncode != 0:
            raise subprocess.CalledProcessError(returncode, cmd, stderr=stderr)
        return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")

    return fake_run


def test_fetch_returns_hostname_to_base_url_map(monkeypatch):
    stdout = (
        '{"_meta": {"hostvars": {'
        '"dc-east": {"base_url": "https://cc-east.example.com"}, '
        '"dc-west": {"base_url": "https://cc-west.example.com"}'
        "}}}"
    )
    monkeypatch.setattr(netbox_registry.subprocess, "run", _fake_run(stdout=stdout))
    result = netbox_registry.fetch_registry_from_netbox(
        Path("/opt/x/inv.yml"), Path("/opt/x/auth.yml")
    )
    assert result == {
        "dc-east": "https://cc-east.example.com",
        "dc-west": "https://cc-west.example.com",
    }


def test_fetch_raises_on_missing_base_url(monkeypatch):
    stdout = '{"_meta": {"hostvars": {"dc-east": {}}}}'
    monkeypatch.setattr(netbox_registry.subprocess, "run", _fake_run(stdout=stdout))
    with pytest.raises(netbox_registry.NetboxRefreshError, match="dc-east"):
        netbox_registry.fetch_registry_from_netbox(
            Path("/opt/x/inv.yml"), Path("/opt/x/auth.yml")
        )


def test_fetch_raises_on_non_https_base_url(monkeypatch):
    stdout = '{"_meta": {"hostvars": {"dc-east": {"base_url": "http://cc-east.example.com"}}}}'
    monkeypatch.setattr(netbox_registry.subprocess, "run", _fake_run(stdout=stdout))
    with pytest.raises(netbox_registry.NetboxRefreshError, match="https"):
        netbox_registry.fetch_registry_from_netbox(
            Path("/opt/x/inv.yml"), Path("/opt/x/auth.yml")
        )


def test_fetch_raises_on_missing_meta_hostvars(monkeypatch):
    monkeypatch.setattr(netbox_registry.subprocess, "run", _fake_run(stdout="{}"))
    with pytest.raises(netbox_registry.NetboxRefreshError, match="hostvars"):
        netbox_registry.fetch_registry_from_netbox(
            Path("/opt/x/inv.yml"), Path("/opt/x/auth.yml")
        )


def test_fetch_raises_on_non_json_output(monkeypatch):
    monkeypatch.setattr(netbox_registry.subprocess, "run", _fake_run(stdout="not json"))
    with pytest.raises(netbox_registry.NetboxRefreshError, match="valid JSON"):
        netbox_registry.fetch_registry_from_netbox(
            Path("/opt/x/inv.yml"), Path("/opt/x/auth.yml")
        )


def test_fetch_raises_on_nonzero_exit(monkeypatch):
    monkeypatch.setattr(
        netbox_registry.subprocess,
        "run",
        _fake_run(returncode=1, stderr="vault password error"),
    )
    with pytest.raises(
        netbox_registry.NetboxRefreshError, match="vault password error"
    ):
        netbox_registry.fetch_registry_from_netbox(
            Path("/opt/x/inv.yml"), Path("/opt/x/auth.yml")
        )


def test_fetch_raises_clear_error_when_binary_missing(monkeypatch):
    def fake_run(cmd, **kwargs):
        raise FileNotFoundError()

    monkeypatch.setattr(netbox_registry.subprocess, "run", fake_run)
    with pytest.raises(netbox_registry.NetboxRefreshError, match="not found"):
        netbox_registry.fetch_registry_from_netbox(
            Path("/opt/x/inv.yml"), Path("/opt/x/auth.yml")
        )


def test_fetch_sets_ansible_collections_path_when_given(monkeypatch):
    # str(Path(...)) on this Windows dev box uses "\\", not "/" - compare
    # against the same conversion rather than a hardcoded separator, same
    # convention test_helper_vault_credential.py already follows.
    captured = {}
    collections_path = Path("/opt/x/.ansible/collections")

    def fake_run(cmd, **kwargs):
        captured["env"] = kwargs.get("env")
        return subprocess.CompletedProcess(
            cmd, 0, stdout='{"_meta": {"hostvars": {}}}', stderr=""
        )

    monkeypatch.setattr(netbox_registry.subprocess, "run", fake_run)
    netbox_registry.fetch_registry_from_netbox(
        Path("/opt/x/inv.yml"),
        Path("/opt/x/auth.yml"),
        collections_path=collections_path,
    )
    assert captured["env"]["ANSIBLE_COLLECTIONS_PATH"] == str(collections_path)
