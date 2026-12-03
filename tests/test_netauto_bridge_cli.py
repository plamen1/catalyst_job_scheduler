import subprocess

import pytest

from netauto_bridge import cli


def test_build_sudo_command_for_fire():
    argv = ["fire", "--env", "production", "--request", '{"job_id": "cj-abc123"}']
    cmd = cli.build_sudo_command(argv, helper_path="/opt/x/bin/catalyst-job-helper")
    assert cmd == ["sudo", "/opt/x/bin/catalyst-job-helper", "fire", "cj-abc123"]


def test_build_sudo_command_for_arm():
    argv = ["arm", "--env", "production", "--request", '{"catalyst_center": "dc-east"}']
    cmd = cli.build_sudo_command(argv, helper_path="/opt/x/bin/catalyst-job-helper")
    assert cmd == [
        "sudo",
        "/opt/x/bin/catalyst-job-helper",
        "arm",
        "--request",
        '{"catalyst_center": "dc-east"}',
    ]


def test_build_sudo_command_uses_custom_sudo_bin():
    argv = ["list-catalyst-centers", "--env", "production", "--request", "{}"]
    cmd = cli.build_sudo_command(
        argv, helper_path="/opt/x/bin/h", sudo_bin="/usr/bin/sudo"
    )
    assert cmd == ["/usr/bin/sudo", "/opt/x/bin/h", "list-catalyst-centers"]


def test_main_returns_2_on_malformed_argv(capsys):
    rc = cli.main(["fire", "not-well-formed"])
    assert rc == 2
    assert "usage error" in capsys.readouterr().err


def test_main_runs_subprocess_and_returns_its_exit_code(monkeypatch):
    calls = []

    def fake_run(cmd):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(cli.subprocess, "run", fake_run)
    argv = ["stop", "--env", "production", "--request", '{"job_id": "cj-abc123"}']
    rc = cli.main(argv)
    assert rc == 0
    assert calls == [
        [cli.DEFAULT_SUDO_BIN, cli.DEFAULT_HELPER_PATH, "stop", "cj-abc123"]
    ]


def test_main_propagates_nonzero_exit_code(monkeypatch):
    def fake_run(cmd):
        return subprocess.CompletedProcess(cmd, 7)

    monkeypatch.setattr(cli.subprocess, "run", fake_run)
    argv = ["fire", "--env", "production", "--request", '{"job_id": "cj-abc123"}']
    assert cli.main(argv) == 7
