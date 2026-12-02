from jobstore import claims


def test_first_claim_wins(tmp_path):
    assert claims.claim_occurrence(tmp_path, "cj-abc", "2026-01-01T02:00:00Z") is True


def test_second_claim_for_same_occurrence_loses(tmp_path):
    claims.claim_occurrence(tmp_path, "cj-abc", "2026-01-01T02:00:00Z")
    assert claims.claim_occurrence(tmp_path, "cj-abc", "2026-01-01T02:00:00Z") is False


def test_different_occurrence_same_job_both_win(tmp_path):
    assert claims.claim_occurrence(tmp_path, "cj-abc", "2026-01-01T02:00:00Z") is True
    assert claims.claim_occurrence(tmp_path, "cj-abc", "2026-01-02T02:00:00Z") is True


def test_same_occurrence_different_job_both_win(tmp_path):
    assert claims.claim_occurrence(tmp_path, "cj-abc", "2026-01-01T02:00:00Z") is True
    assert claims.claim_occurrence(tmp_path, "cj-xyz", "2026-01-01T02:00:00Z") is True


def test_is_claimed_reflects_state(tmp_path):
    assert claims.is_claimed(tmp_path, "cj-abc", "2026-01-01T02:00:00Z") is False
    claims.claim_occurrence(tmp_path, "cj-abc", "2026-01-01T02:00:00Z")
    assert claims.is_claimed(tmp_path, "cj-abc", "2026-01-01T02:00:00Z") is True


def test_claim_filename_strips_colons_safely_for_windows(tmp_path):
    claims.claim_occurrence(tmp_path, "cj-abc", "2026-01-01T02:00:00Z")
    files = list(tmp_path.glob("*.claim"))
    assert len(files) == 1
    assert ":" not in files[0].name
