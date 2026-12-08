import json
from pathlib import Path

import pytest

from helper import cli
from helper.cli import UsageError, build_context, main, parse_argv


def test_fire_parses_job_id_positionally():
    assert parse_argv(["fire", "cj-abc123"]) == ("fire", {"job_id": "cj-abc123"})


def test_stop_parses_job_id_positionally():
    assert parse_argv(["stop", "cj-abc123"]) == ("stop", {"job_id": "cj-abc123"})


def test_fire_rejects_missing_job_id():
    with pytest.raises(UsageError, match="usage: <helper> fire"):
        parse_argv(["fire"])


def test_fire_rejects_extra_args():
    with pytest.raises(UsageError, match="usage: <helper> fire"):
        parse_argv(["fire", "cj-abc123", "extra"])


def test_status_parses_job_id_and_deployment_id():
    assert parse_argv(["status", "cj-abc123", "dep-1"]) == (
        "status",
        {"job_id": "cj-abc123", "deployment_id": "dep-1"},
    )


def test_status_rejects_wrong_arg_count():
    with pytest.raises(UsageError, match="usage: <helper> status"):
        parse_argv(["status", "cj-abc123"])


def test_list_catalyst_centers_takes_no_args():
    assert parse_argv(["list-catalyst-centers"]) == ("list-catalyst-centers", {})


def test_list_catalyst_centers_rejects_extra_args():
    with pytest.raises(UsageError, match="usage: <helper> list-catalyst-centers"):
        parse_argv(["list-catalyst-centers", "extra"])


def test_refresh_registry_takes_no_args():
    assert parse_argv(["refresh-registry"]) == ("refresh-registry", {})


def test_refresh_registry_rejects_extra_args():
    with pytest.raises(UsageError, match="usage: <helper> refresh-registry"):
        parse_argv(["refresh-registry", "extra"])


def test_arm_parses_request_json():
    argv = ["arm", "--request", '{"catalyst_center": "dc-east"}']
    assert parse_argv(argv) == ("arm", {"catalyst_center": "dc-east"})


def test_arm_rejects_invalid_json():
    with pytest.raises(UsageError, match="not valid JSON"):
        parse_argv(["arm", "--request", "{not json"])


def test_arm_rejects_non_object_json():
    with pytest.raises(UsageError, match="must be a JSON object"):
        parse_argv(["arm", "--request", "[1, 2, 3]"])


def test_arm_requires_dash_dash_request_flag():
    with pytest.raises(UsageError, match="usage: <helper> arm"):
        parse_argv(["arm", '{"catalyst_center": "dc-east"}'])


def test_empty_argv_rejected():
    with pytest.raises(UsageError, match="usage:"):
        parse_argv([])


# --- build_context / registry wiring (docs/adr/0007) ------------------------


_VALID_ENTRY = {
    "base_url": "https://cc-east.example.com",
}


def test_build_context_loads_registry_for_list_catalyst_centers(tmp_path):
    registry_path = tmp_path / "catalyst_centers.json"
    registry_path.write_text(json.dumps({"dc-east": _VALID_ENTRY}), encoding="utf-8")
    ctx = build_context(
        "list-catalyst-centers", repo_root=tmp_path, registry_path=registry_path
    )
    assert set(ctx.registry) == {"dc-east"}


def test_build_context_stop_does_not_need_registry_file(tmp_path):
    # "stop" must not fail just because the registry is missing.
    ctx = build_context(
        "stop", repo_root=tmp_path, registry_path=tmp_path / "missing.json"
    )
    assert ctx.registry == {}


def test_main_reports_clean_error_on_missing_registry(tmp_path, monkeypatch):
    monkeypatch.setenv("CATALYST_JOB_REPO", str(tmp_path))
    monkeypatch.setenv("CATALYST_JOB_REGISTRY", str(tmp_path / "missing.json"))
    exit_code = main(["list-catalyst-centers"])
    assert exit_code == 1


# --- refresh-registry wiring (docs/adr/0009) --------------------------------


def test_build_context_leaves_netbox_fields_none_when_unset(tmp_path, monkeypatch):
    for var in (
        "CATALYST_JOB_NETBOX_INVENTORY",
        "CATALYST_JOB_NETBOX_AUTH",
        "CATALYST_JOB_ANSIBLE_COLLECTIONS",
    ):
        monkeypatch.delenv(var, raising=False)
    registry_path = tmp_path / "catalyst_centers.json"
    registry_path.write_text(json.dumps({"dc-east": _VALID_ENTRY}), encoding="utf-8")
    ctx = build_context(
        "refresh-registry", repo_root=tmp_path, registry_path=registry_path
    )
    assert ctx.netbox_inventory_path is None
    assert ctx.netbox_auth_path is None
    assert ctx.ansible_collections_path is None
    # docs/adr/0009 M4 follow-up: defaults to this tool's own venv, not
    # a bare name resolved via PATH (fire's unit sets no PATH at all).
    assert ctx.ansible_inventory_bin == str(
        tmp_path / ".venv" / "bin" / "ansible-inventory"
    )


def test_build_context_reads_netbox_paths_from_env(tmp_path, monkeypatch):
    registry_path = tmp_path / "catalyst_centers.json"
    registry_path.write_text(json.dumps({"dc-east": _VALID_ENTRY}), encoding="utf-8")
    monkeypatch.setenv("CATALYST_JOB_NETBOX_INVENTORY", str(tmp_path / "inv.yml"))
    monkeypatch.setenv("CATALYST_JOB_NETBOX_AUTH", str(tmp_path / "auth.yml"))
    monkeypatch.setenv(
        "CATALYST_JOB_ANSIBLE_COLLECTIONS", str(tmp_path / "collections")
    )
    ctx = build_context(
        "refresh-registry", repo_root=tmp_path, registry_path=registry_path
    )
    assert ctx.netbox_inventory_path == tmp_path / "inv.yml"
    assert ctx.netbox_auth_path == tmp_path / "auth.yml"
    assert ctx.ansible_collections_path == tmp_path / "collections"


def test_build_context_sets_registry_path_on_context(tmp_path):
    registry_path = tmp_path / "catalyst_centers.json"
    registry_path.write_text(json.dumps({"dc-east": _VALID_ENTRY}), encoding="utf-8")
    ctx = build_context(
        "list-catalyst-centers", repo_root=tmp_path, registry_path=registry_path
    )
    assert ctx.registry_path == registry_path


def test_build_context_vault_pass_defaults_to_dedicated_path(tmp_path, monkeypatch):
    # docs/adr/0012 - this tool's own dedicated vault-pass, NOT
    # automation-design's shared /etc/automation-vault/vault-pass.
    monkeypatch.delenv("CATALYST_JOB_VAULT_PASS", raising=False)
    registry_path = tmp_path / "catalyst_centers.json"
    registry_path.write_text(json.dumps({"dc-east": _VALID_ENTRY}), encoding="utf-8")
    ctx = build_context(
        "list-catalyst-centers", repo_root=tmp_path, registry_path=registry_path
    )
    assert ctx.vault_pass_path == Path(
        "/etc/catalyst-center-automation-svc/.vault_pass"
    )


# --- sudo_user resolution (docs/adr/0008) -----------------------------------


def test_resolve_sudo_user_prefers_sudo_user_env(monkeypatch):
    monkeypatch.setenv("SUDO_USER", "alice")
    assert cli._resolve_sudo_user() == "alice"


def test_resolve_sudo_user_falls_back_to_real_os_user_when_unset(monkeypatch):
    # arm/stop still go through sudo, so SUDO_USER is set for them;
    # fire/list-templates/preview/status/list-catalyst-centers no longer
    # cross into root at all (ADR-0008) - nothing sets SUDO_USER for
    # those, so this must fall back, never raise and never return "".
    monkeypatch.delenv("SUDO_USER", raising=False)
    monkeypatch.setattr(cli.getpass, "getuser", lambda: "gnoc-service")
    assert cli._resolve_sudo_user() == "gnoc-service"
