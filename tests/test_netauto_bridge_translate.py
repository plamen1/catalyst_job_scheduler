import pytest

from netauto_bridge.translate import (
    TranslateError,
    parse_netauto_argv,
    translate_to_helper_args,
)

# --- parse_netauto_argv -----------------------------------------------------


def test_parse_netauto_argv_happy_path():
    argv = ["arm", "--env", "production", "--request", '{"catalyst_center": "dc-east"}']
    assert parse_netauto_argv(argv) == (
        "arm",
        "production",
        {"catalyst_center": "dc-east"},
    )


def test_parse_netauto_argv_rejects_wrong_length():
    with pytest.raises(TranslateError, match="usage:"):
        parse_netauto_argv(["arm", "--env", "production"])


def test_parse_netauto_argv_rejects_missing_env_flag():
    with pytest.raises(TranslateError, match="usage:"):
        parse_netauto_argv(["arm", "whoops", "production", "--request", "{}"])


def test_parse_netauto_argv_rejects_missing_request_flag():
    with pytest.raises(TranslateError, match="usage:"):
        parse_netauto_argv(["arm", "--env", "production", "whoops", "{}"])


def test_parse_netauto_argv_rejects_invalid_json():
    with pytest.raises(TranslateError, match="not valid JSON"):
        parse_netauto_argv(["arm", "--env", "production", "--request", "{not json"])


def test_parse_netauto_argv_rejects_non_object_json():
    with pytest.raises(TranslateError, match="must be a JSON object"):
        parse_netauto_argv(["arm", "--env", "production", "--request", "[1, 2]"])


# --- translate_to_helper_args ------------------------------------------------


def test_translate_fire_extracts_job_id_positionally():
    assert translate_to_helper_args("fire", {"job_id": "cj-abc123"}) == [
        "fire",
        "cj-abc123",
    ]


def test_translate_stop_extracts_job_id_positionally():
    assert translate_to_helper_args("stop", {"job_id": "cj-abc123"}) == [
        "stop",
        "cj-abc123",
    ]


def test_translate_stop_appends_who_when_present():
    # docs/adr/0018 - who is OPTIONAL for stop, unlike every other
    # positional key this module extracts.
    assert translate_to_helper_args(
        "stop", {"job_id": "cj-abc123", "who": "nedplame"}
    ) == ["stop", "cj-abc123", "nedplame"]


def test_translate_stop_requires_job_id():
    with pytest.raises(TranslateError, match="job_id"):
        translate_to_helper_args("stop", {"who": "nedplame"})


def test_translate_stop_rejects_non_string_who():
    with pytest.raises(TranslateError, match="who"):
        translate_to_helper_args("stop", {"job_id": "cj-abc123", "who": 123})


def test_translate_status_extracts_job_id_and_deployment_id():
    assert translate_to_helper_args(
        "status", {"job_id": "cj-abc123", "deployment_id": "dep-1"}
    ) == ["status", "cj-abc123", "dep-1"]


def test_translate_fire_requires_job_id():
    with pytest.raises(TranslateError, match="'job_id' is required"):
        translate_to_helper_args("fire", {})


def test_translate_status_requires_deployment_id():
    with pytest.raises(TranslateError, match="'deployment_id' is required"):
        translate_to_helper_args("status", {"job_id": "cj-abc123"})


def test_translate_list_catalyst_centers_takes_no_args():
    assert translate_to_helper_args("list-catalyst-centers", {}) == [
        "list-catalyst-centers"
    ]


def test_translate_list_jobs_takes_no_args():
    assert translate_to_helper_args("list-jobs", {}) == ["list-jobs"]


def test_translate_list_jobs_appends_all_flag_when_requested():
    # automation-design doc 17/ADR-0007 - `all` is OPTIONAL, matching
    # helper/cli.py's own `list-jobs [--all]` shape.
    assert translate_to_helper_args("list-jobs", {"all": True}) == [
        "list-jobs",
        "--all",
    ]


def test_translate_list_jobs_ignores_falsy_all():
    assert translate_to_helper_args("list-jobs", {"all": False}) == ["list-jobs"]


def test_translate_arm_passes_request_through_as_json():
    request = {"catalyst_center": "dc-east", "template_id": "vlan-prune-v3"}
    assert translate_to_helper_args("arm", request) == [
        "arm",
        "--request",
        '{"catalyst_center": "dc-east", "template_id": "vlan-prune-v3"}',
    ]


def test_translate_list_templates_passes_request_through_as_json():
    assert translate_to_helper_args(
        "list-templates", {"catalyst_center": "dc-east"}
    ) == [
        "list-templates",
        "--request",
        '{"catalyst_center": "dc-east"}',
    ]


def test_translate_preview_passes_request_through_as_json():
    request = {"catalyst_center": "dc-east", "template_id": "vlan-prune-v3"}
    assert translate_to_helper_args("preview", request) == [
        "preview",
        "--request",
        '{"catalyst_center": "dc-east", "template_id": "vlan-prune-v3"}',
    ]
