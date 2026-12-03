import pytest

from helper.cli import UsageError, parse_argv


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
