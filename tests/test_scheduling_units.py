import pytest

from scheduling.units import (
    generate_job_id,
    render_service_unit,
    render_timer_unit,
    service_unit_name,
    timer_unit_name,
    validate_job_id,
)


def test_generate_job_id_is_valid():
    job_id = generate_job_id()
    assert validate_job_id(job_id) == job_id
    assert job_id.startswith("cj-")


def test_generate_job_id_unique_enough():
    assert generate_job_id() != generate_job_id()


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "CJ-ABC",
        "cj_abc",
        "cj-abc; rm -rf /",
        "-leading-hyphen",
        "trailing-hyphen-",
        "has space",
        "../etc/passwd",
    ],
)
def test_validate_job_id_rejects_unsafe_input(bad):
    with pytest.raises(ValueError):
        validate_job_id(bad)


def test_unit_names_embed_job_id():
    job_id = "cj-abc123"
    assert service_unit_name(job_id) == "catalyst-job-cj-abc123.service"
    assert timer_unit_name(job_id) == "catalyst-job-cj-abc123.timer"


def test_render_timer_unit_references_matching_service_unit():
    job_id = "cj-abc123"
    text = render_timer_unit(job_id, on_calendar="*-*-* 02:00:00 UTC")
    assert "OnCalendar=*-*-* 02:00:00 UTC" in text
    assert f"Unit={service_unit_name(job_id)}" in text
    assert "Persistent=false" in text


def test_render_service_unit_runs_as_gnoc_service_directly_no_sudo():
    # docs/adr/0008 - fire no longer crosses into root at all.
    job_id = "cj-abc123"
    text = render_service_unit(
        job_id, helper_path="/opt/automation/catalyst_job_scheduler/helper"
    )
    assert "User=gnoc-service" in text
    assert "NoNewPrivileges=true" in text
    assert "RuntimeDirectory=catalyst-job-scheduler" in text
    assert "HOME=/run/catalyst-job-scheduler" in text
    # docs/adr/0014 - systemd/PID1 decrypts the sealed vault-pass
    # before ExecStart= runs; gnoc-service never touches the ciphertext
    # or any group-gated plaintext file directly.
    assert (
        "LoadCredentialEncrypted=vault_pass:/etc/catalyst-center-automation-svc/vault_pass.cred"
        in text
    )
    assert (
        "ExecStart=/opt/automation/catalyst_job_scheduler/helper fire cj-abc123" in text
    )
    assert "sudo" not in text


def test_render_timer_unit_rejects_invalid_job_id():
    with pytest.raises(ValueError):
        render_timer_unit("not valid!", on_calendar="*-*-* 02:00:00 UTC")


def test_render_service_unit_rejects_invalid_job_id():
    with pytest.raises(ValueError):
        render_service_unit(
            "not valid!", helper_path="/opt/automation/catalyst_job_scheduler/helper"
        )
