import subprocess

import pytest

from helper import unit_install


def test_write_job_units_creates_both_files_with_rendered_content(tmp_path):
    timer_path, service_path = unit_install.write_job_units(
        tmp_path, "cj-abc123", "*-*-* 02:00:00 UTC", "/opt/x/bin/catalyst-job-helper"
    )
    assert timer_path == tmp_path / "catalyst-job-cj-abc123.timer"
    assert service_path == tmp_path / "catalyst-job-cj-abc123.service"
    assert "OnCalendar=*-*-* 02:00:00 UTC" in timer_path.read_text(encoding="utf-8")
    assert "Unit=catalyst-job-cj-abc123.service" in timer_path.read_text(
        encoding="utf-8"
    )
    assert (
        "ExecStart=/opt/x/bin/catalyst-job-helper fire cj-abc123"
        in service_path.read_text(encoding="utf-8")
    )


def test_write_job_units_creates_missing_directory(tmp_path):
    target = tmp_path / "nested" / "units"
    unit_install.write_job_units(target, "cj-abc123", "*-*-* 02:00:00 UTC", "/x")
    assert target.is_dir()


def test_enable_job_timer_runs_daemon_reload_then_enable(monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(unit_install.subprocess, "run", fake_run)
    unit_install.enable_job_timer("cj-abc123")
    assert calls == [
        ["systemctl", "daemon-reload"],
        ["systemctl", "enable", "--now", "catalyst-job-cj-abc123.timer"],
    ]


def test_enable_job_timer_raises_systemctl_error_on_failure(monkeypatch):
    def fake_run(cmd, **kwargs):
        raise subprocess.CalledProcessError(1, cmd, stderr="unit not found")

    monkeypatch.setattr(unit_install.subprocess, "run", fake_run)
    with pytest.raises(unit_install.SystemctlError, match="unit not found"):
        unit_install.enable_job_timer("cj-abc123")


def test_disable_job_timer_runs_disable_now(monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(unit_install.subprocess, "run", fake_run)
    unit_install.disable_job_timer("cj-abc123")
    assert calls == [["systemctl", "disable", "--now", "catalyst-job-cj-abc123.timer"]]


def test_remove_job_units_deletes_both_files(tmp_path):
    unit_install.write_job_units(tmp_path, "cj-abc123", "*-*-* 02:00:00 UTC", "/x")
    unit_install.remove_job_units(tmp_path, "cj-abc123")
    assert not (tmp_path / "catalyst-job-cj-abc123.timer").exists()
    assert not (tmp_path / "catalyst-job-cj-abc123.service").exists()


def test_remove_job_units_tolerates_already_missing_files(tmp_path):
    unit_install.remove_job_units(tmp_path, "cj-never-written")  # must not raise


def test_disable_and_remove_job_timer_disables_deletes_then_reloads(
    tmp_path, monkeypatch
):
    unit_install.write_job_units(tmp_path, "cj-abc123", "*-*-* 02:00:00 UTC", "/x")
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(unit_install.subprocess, "run", fake_run)
    unit_install.disable_and_remove_job_timer(tmp_path, "cj-abc123")
    assert calls == [
        ["systemctl", "disable", "--now", "catalyst-job-cj-abc123.timer"],
        ["systemctl", "daemon-reload"],
    ]
    assert not (tmp_path / "catalyst-job-cj-abc123.timer").exists()
    assert not (tmp_path / "catalyst-job-cj-abc123.service").exists()


def test_disable_and_remove_job_timer_raises_before_deleting_on_disable_failure(
    tmp_path, monkeypatch
):
    unit_install.write_job_units(tmp_path, "cj-abc123", "*-*-* 02:00:00 UTC", "/x")

    def fake_run(cmd, **kwargs):
        raise subprocess.CalledProcessError(1, cmd, stderr="unit not found")

    monkeypatch.setattr(unit_install.subprocess, "run", fake_run)
    with pytest.raises(unit_install.SystemctlError, match="unit not found"):
        unit_install.disable_and_remove_job_timer(tmp_path, "cj-abc123")
    # A failed disable must not leave the unit files silently deleted -
    # a retry needs them to still be exactly where arm put them.
    assert (tmp_path / "catalyst-job-cj-abc123.timer").exists()
    assert (tmp_path / "catalyst-job-cj-abc123.service").exists()
