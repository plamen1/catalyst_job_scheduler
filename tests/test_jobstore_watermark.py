from datetime import datetime, timezone

import pytest

from jobstore import watermark


def test_load_watermark_returns_now_when_file_missing(tmp_path):
    now = datetime(2026, 12, 21, 10, 0, 0, tzinfo=timezone.utc)
    path = tmp_path / "sweep_watermark.json"
    assert watermark.load_watermark(path, now=now) == now


def test_save_then_load_roundtrips(tmp_path):
    path = tmp_path / "var" / "sweep_watermark.json"
    when = datetime(2026, 12, 21, 10, 5, 0, tzinfo=timezone.utc)
    watermark.save_watermark(path, when)
    now = datetime(2026, 12, 21, 10, 10, 0, tzinfo=timezone.utc)
    assert watermark.load_watermark(path, now=now) == when


def test_save_watermark_rejects_naive_datetime(tmp_path):
    path = tmp_path / "sweep_watermark.json"
    with pytest.raises(ValueError):
        watermark.save_watermark(path, datetime(2026, 12, 21, 10, 0, 0))


@pytest.mark.parametrize("contents", ["not json at all", "{}", '{"swept_until": 5}'])
def test_load_watermark_falls_back_to_now_on_malformed_file(tmp_path, contents):
    path = tmp_path / "sweep_watermark.json"
    path.write_text(contents, encoding="utf-8")
    now = datetime(2026, 12, 21, 10, 0, 0, tzinfo=timezone.utc)
    assert watermark.load_watermark(path, now=now) == now


def test_save_watermark_creates_parent_directory(tmp_path):
    path = tmp_path / "var" / "nested" / "sweep_watermark.json"
    when = datetime(2026, 12, 21, 10, 0, 0, tzinfo=timezone.utc)
    watermark.save_watermark(path, when)
    assert path.is_file()
