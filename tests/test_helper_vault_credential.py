import subprocess
from pathlib import Path

import pytest

from helper import vault_credential


def _fake_run(stdout="", returncode=0, stderr=""):
    def fake_run(cmd, **kwargs):
        assert cmd[0] == "ansible-vault"
        assert cmd[1] == "view"
        assert cmd[2] == "--vault-password-file"
        if returncode != 0:
            raise subprocess.CalledProcessError(returncode, cmd, stderr=stderr)
        return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")

    return fake_run


def test_decrypt_returns_username_and_password_for_known_key(monkeypatch):
    monkeypatch.setattr(
        vault_credential.subprocess,
        "run",
        _fake_run(
            stdout="dc-east:\n  username: svc-catalyst-job\n  password: s3cret\n"
        ),
    )
    username, password = vault_credential.decrypt_instance_credential(
        Path("/etc/catalyst-center-automation-svc/.vault_pass"),
        Path("/opt/x/config/catalyst_center_credentials.yml"),
        "dc-east",
    )
    assert username == "svc-catalyst-job"
    assert password == "s3cret"


def test_decrypt_raises_on_unknown_key(monkeypatch):
    monkeypatch.setattr(
        vault_credential.subprocess,
        "run",
        _fake_run(
            stdout="dc-east:\n  username: svc-catalyst-job\n  password: s3cret\n"
        ),
    )
    with pytest.raises(vault_credential.CredentialDecryptError, match="dc-west"):
        vault_credential.decrypt_instance_credential(
            Path("/etc/catalyst-center-automation-svc/.vault_pass"),
            Path("/opt/x/config/catalyst_center_credentials.yml"),
            "dc-west",
        )


def test_decrypt_raises_on_entry_missing_password(monkeypatch):
    monkeypatch.setattr(
        vault_credential.subprocess,
        "run",
        _fake_run(stdout="dc-east:\n  username: svc-catalyst-job\n"),
    )
    with pytest.raises(
        vault_credential.CredentialDecryptError, match="missing username/password"
    ):
        vault_credential.decrypt_instance_credential(
            Path("/etc/catalyst-center-automation-svc/.vault_pass"),
            Path("/opt/x/config/catalyst_center_credentials.yml"),
            "dc-east",
        )


def test_decrypt_raises_on_non_yaml_output(monkeypatch):
    monkeypatch.setattr(
        vault_credential.subprocess, "run", _fake_run(stdout="not: [valid")
    )
    with pytest.raises(vault_credential.CredentialDecryptError):
        vault_credential.decrypt_instance_credential(
            Path("/etc/catalyst-center-automation-svc/.vault_pass"),
            Path("/opt/x/config/catalyst_center_credentials.yml"),
            "dc-east",
        )


def test_decrypt_raises_on_nonzero_exit(monkeypatch):
    monkeypatch.setattr(
        vault_credential.subprocess,
        "run",
        _fake_run(returncode=1, stderr="wrong vault password"),
    )
    with pytest.raises(
        vault_credential.CredentialDecryptError, match="wrong vault password"
    ):
        vault_credential.decrypt_instance_credential(
            Path("/etc/catalyst-center-automation-svc/.vault_pass"),
            Path("/opt/x/config/catalyst_center_credentials.yml"),
            "dc-east",
        )


def test_decrypt_raises_clear_error_when_binary_missing(monkeypatch):
    def fake_run(cmd, **kwargs):
        raise FileNotFoundError()

    monkeypatch.setattr(vault_credential.subprocess, "run", fake_run)
    with pytest.raises(vault_credential.CredentialDecryptError, match="not found"):
        vault_credential.decrypt_instance_credential(
            Path("/etc/catalyst-center-automation-svc/.vault_pass"),
            Path("/opt/x/config/catalyst_center_credentials.yml"),
            "dc-east",
        )


def test_decrypt_webex_credential_returns_token_and_room_id(monkeypatch):
    monkeypatch.setattr(
        vault_credential.subprocess,
        "run",
        _fake_run(stdout="webex_bot_token: fake-token\nwebex_room_id: fake-room\n"),
    )
    token, room_id = vault_credential.decrypt_webex_credential(
        Path("/etc/catalyst-center-automation-svc/.vault_pass"),
        Path("/opt/x/authentication/webex_notify.yml"),
    )
    assert token == "fake-token"
    assert room_id == "fake-room"


def test_decrypt_webex_credential_raises_when_fields_missing(monkeypatch):
    monkeypatch.setattr(
        vault_credential.subprocess,
        "run",
        _fake_run(stdout="webex_bot_token: fake-token\n"),
    )
    with pytest.raises(
        vault_credential.CredentialDecryptError, match="webex_bot_token/webex_room_id"
    ):
        vault_credential.decrypt_webex_credential(
            Path("/etc/catalyst-center-automation-svc/.vault_pass"),
            Path("/opt/x/authentication/webex_notify.yml"),
        )


def test_decrypt_webex_credential_raises_on_non_mapping_yaml(monkeypatch):
    monkeypatch.setattr(
        vault_credential.subprocess, "run", _fake_run(stdout="- just\n- a\n- list\n")
    )
    with pytest.raises(vault_credential.CredentialDecryptError, match="not a mapping"):
        vault_credential.decrypt_webex_credential(
            Path("/etc/catalyst-center-automation-svc/.vault_pass"),
            Path("/opt/x/authentication/webex_notify.yml"),
        )
