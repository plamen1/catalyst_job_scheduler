import subprocess

import pytest

from netauto_bridge import cli


def test_build_command_for_fire_runs_directly_no_sudo():
    # docs/adr/0008 - fire needs no root at all anymore.
    argv = ["fire", "--env", "production", "--request", '{"job_id": "cj-abc123"}']
    cmd = cli.build_command(argv, helper_path="/opt/x/bin/catalyst-job-helper")
    assert cmd == ["/opt/x/bin/catalyst-job-helper", "fire", "cj-abc123"]


def test_build_command_for_arm_still_uses_sudo():
    # arm still writes a systemd unit file - ADR-0003's privilege
    # boundary, unrelated to credentials, unchanged by ADR-0008.
    argv = ["arm", "--env", "production", "--request", '{"catalyst_center": "dc-east"}']
    cmd = cli.build_command(argv, helper_path="/opt/x/bin/catalyst-job-helper")
    assert cmd == [
        "sudo",
        "/opt/x/bin/catalyst-job-helper",
        "arm",
        "--request",
        '{"catalyst_center": "dc-east"}',
    ]


def test_build_command_for_stop_still_uses_sudo():
    argv = ["stop", "--env", "production", "--request", '{"job_id": "cj-abc123"}']
    cmd = cli.build_command(argv, helper_path="/opt/x/bin/h", sudo_bin="/usr/bin/sudo")
    assert cmd == ["/usr/bin/sudo", "/opt/x/bin/h", "stop", "cj-abc123"]


def test_build_command_for_list_catalyst_centers_runs_directly():
    argv = ["list-catalyst-centers", "--env", "production", "--request", "{}"]
    cmd = cli.build_command(argv, helper_path="/opt/x/bin/h")
    assert cmd == ["/opt/x/bin/h", "list-catalyst-centers"]


def test_build_command_for_list_jobs_runs_directly():
    argv = ["list-jobs", "--env", "production", "--request", "{}"]
    cmd = cli.build_command(argv, helper_path="/opt/x/bin/h")
    assert cmd == ["/opt/x/bin/h", "list-jobs"]


def test_build_command_for_preview_runs_directly():
    argv = [
        "preview",
        "--env",
        "production",
        "--request",
        '{"catalyst_center": "dc-east", "template_id": "vlan-prune-v3"}',
    ]
    cmd = cli.build_command(argv, helper_path="/opt/x/bin/h")
    assert cmd[0] == "/opt/x/bin/h"
    assert "sudo" not in cmd


def test_build_command_for_status_runs_directly():
    argv = [
        "status",
        "--env",
        "production",
        "--request",
        '{"job_id": "cj-abc123", "deployment_id": "dep-1"}',
    ]
    cmd = cli.build_command(argv, helper_path="/opt/x/bin/h")
    assert cmd == ["/opt/x/bin/h", "status", "cj-abc123", "dep-1"]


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


def test_main_runs_direct_verb_with_no_sudo_prefix(monkeypatch):
    calls = []

    def fake_run(cmd):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(cli.subprocess, "run", fake_run)
    argv = ["fire", "--env", "production", "--request", '{"job_id": "cj-abc123"}']
    rc = cli.main(argv)
    assert rc == 0
    assert calls == [[cli.DEFAULT_HELPER_PATH, "fire", "cj-abc123"]]


def test_main_propagates_nonzero_exit_code(monkeypatch):
    def fake_run(cmd):
        return subprocess.CompletedProcess(cmd, 7)

    monkeypatch.setattr(cli.subprocess, "run", fake_run)
    argv = ["fire", "--env", "production", "--request", '{"job_id": "cj-abc123"}']
    assert cli.main(argv) == 7
