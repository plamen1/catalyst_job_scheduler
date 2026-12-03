import subprocess
from pathlib import Path

import pytest

from helper import credential


def test_decrypt_returns_stdout_on_success(monkeypatch):
    def fake_run(cmd, **kwargs):
        # cmd[2] is str(Path(...)) - exercised on a Windows dev box, so
        # this intentionally doesn't assert the exact separator; the
        # real host is POSIX and never hits this ambiguity.
        assert cmd[0] == "systemd-creds"
        assert cmd[1] == "decrypt"
        assert cmd[3] == "-"
        return subprocess.CompletedProcess(cmd, 0, stdout="the-secret", stderr="")

    monkeypatch.setattr(credential.subprocess, "run", fake_run)
    assert (
        credential.decrypt_master_credential(Path("/etc/creds/secret")) == "the-secret"
    )


def test_decrypt_raises_on_nonzero_exit(monkeypatch):
    def fake_run(cmd, **kwargs):
        raise subprocess.CalledProcessError(1, cmd, stderr="bad key")

    monkeypatch.setattr(credential.subprocess, "run", fake_run)
    with pytest.raises(credential.CredentialDecryptError, match="bad key"):
        credential.decrypt_master_credential(Path("/etc/creds/secret"))


def test_decrypt_raises_clear_error_when_binary_missing(monkeypatch):
    def fake_run(cmd, **kwargs):
        raise FileNotFoundError()

    monkeypatch.setattr(credential.subprocess, "run", fake_run)
    with pytest.raises(
        credential.CredentialDecryptError, match="systemd-creds not found"
    ):
        credential.decrypt_master_credential(Path("/etc/creds/secret"))
