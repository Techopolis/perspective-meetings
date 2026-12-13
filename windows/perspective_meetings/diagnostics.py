"""Local diagnostics restricted to privacy-safe operation metadata."""

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

_LOGGER = logging.getLogger("perspective_meetings.diagnostics")
_EVENTS = {
    "app_start", "app_exit", "outlook_connect", "outlook_list", "outlook_disconnect",
    "outlook_join", "outlook_create", "outlook_change", "outlook_sync",
    "ics_export", "reminder_check", "meeting_export",
    "google_connect", "google_disconnect", "google_list", "google_sync", "google_create",
    "google_update", "google_delete",
}
_STATUSES = {"started", "success", "failed", "cancelled", "denied", "unavailable"}
_NUMERIC_FIELDS = {"count", "duration_ms", "http_status"}
_REASONS = {
    "invalid_input", "cache_unavailable", "consent_denied", "authentication_failed",
    "timeout", "network", "unauthorized", "permission_denied", "throttled",
    "response_invalid", "unexpected", "missing_dependency", "storage",
    "conflict", "uncertain", "sync_token_expired",
}


def setup_logging(data_dir):
    """Create bounded local logs; failures are reported to the caller."""
    directory = Path(data_dir) / "logs"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "perspective-meetings.log"
    handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter(
        "%(asctime)s %(message)s", datefmt="%Y-%m-%dT%H:%M:%S%z"
    ))
    previous = list(_LOGGER.handlers)
    _LOGGER.addHandler(handler)
    _LOGGER.setLevel(logging.INFO)
    _LOGGER.propagate = False
    for existing in previous:
        _LOGGER.removeHandler(existing)
        existing.close()
    return path


def log_event(event, *, status, reason=None, **fields):
    """Record only predefined operations, status values, and numeric measurements."""
    if event not in _EVENTS or status not in _STATUSES:
        raise ValueError("Invalid diagnostic event or status.")
    if reason is not None and reason not in _REASONS:
        raise ValueError("Invalid diagnostic reason.")
    if set(fields) - _NUMERIC_FIELDS:
        raise ValueError("Invalid diagnostic field.")
    if any(type(value) is not int or value < 0 or value > 2_147_483_647
           for value in fields.values()):
        raise ValueError("Diagnostic measurements must be nonnegative integers.")
    parts = [event, f"status={status}"]
    if reason is not None:
        parts.append(f"reason={reason}")
    parts.extend(f"{name}={fields[name]}" for name in sorted(fields))
    _LOGGER.info(" ".join(parts))
