import pytest

from perspective_meetings.diagnostics import log_event, setup_logging


def test_diagnostics_record_only_allowlisted_metadata(tmp_path):
    path = setup_logging(tmp_path)
    log_event("outlook_list", status="success", count=2, duration_ms=42, http_status=200)
    log_event("outlook_list", status="failed", reason="throttled", http_status=429)
    text = path.read_text(encoding="utf-8")
    assert "outlook_list status=success count=2 duration_ms=42 http_status=200" in text
    assert "outlook_list status=failed reason=throttled http_status=429" in text
    with pytest.raises(ValueError):
        log_event("outlook_list", status="success", url="https://example.invalid/?password=secret")
    with pytest.raises(ValueError):
        log_event("https://example.invalid/?password=secret", status="failed")
    with pytest.raises(ValueError):
        log_event("outlook_list", status="failed", count="secret")
    with pytest.raises(ValueError):
        log_event("outlook_list", status="failed", reason="secret")
    assert "secret" not in path.read_text(encoding="utf-8")


def test_log_setup_reports_unusable_directory(tmp_path):
    path = tmp_path / "not-a-directory"
    path.write_text("test", encoding="utf-8")
    with pytest.raises(OSError):
        setup_logging(path)
