"""Edition and local storage paths for packaged and source builds."""

import os
import sys
import tempfile
from pathlib import Path

PORTABLE_MARKER = "perspective-meetings.portable"


def edition() -> str:
    """Return 'portable' only for a frozen executable with the adjacent marker."""
    if getattr(sys, "frozen", False) and (
        Path(sys.executable).parent / PORTABLE_MARKER
    ).is_file():
        return "portable"
    return "installed"


def meeting_database_path() -> Path:
    """Prepare and return the meeting database path, never falling back silently."""
    portable = edition() == "portable"
    if portable:
        folder = Path(sys.executable).parent / "data"
    else:
        base = os.environ.get("LOCALAPPDATA")
        if not base:
            raise RuntimeError("LOCALAPPDATA is not set. Cannot locate the local data folder.")
        folder = Path(base) / "Perspective Meetings"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if portable:
            # A real create/delete tests ACLs and read-only media, unlike os.access().
            with tempfile.TemporaryFile(dir=folder):
                pass
    except OSError as exc:
        if portable:
            raise OSError(
                f"Portable data folder is not writable: {folder}. "
                "Move the entire portable folder to a writable location and try again."
            ) from exc
        raise
    return folder / "meetings.sqlite3"
