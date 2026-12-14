"""Run from Tests/run.sh with WINDOWS_REFERENCE pointing to a trusted v2.0.0 source tree."""
import os
from pathlib import Path
import sys

sys.path.insert(0, os.environ["WINDOWS_REFERENCE"])
from perspective_meetings import transfer
from perspective_meetings.library import Library

scratch = Path(sys.argv[1])
fixture = Path("../docs/meetings-v1.json")
library = Library(":memory:")
try:
    if sys.argv[2] == "write":
        from datetime import datetime, timezone
        from perspective_meetings.ics import calendar_event
        (scratch / "windows.ics").write_bytes(calendar_event(
            "Example, review", "https://example.invalid/room",
            datetime(2026, 12, 15, 23, 30, tzinfo=timezone.utc),
            datetime(2026, 12, 16, 0, 30, tzinfo=timezone.utc)))
        transfer.import_file(library, fixture)
        from perspective_meetings import combined_backup, calendar_store
        from datetime import date
        calendar = calendar_store.CalendarStore(scratch / "local.db")
        calendar.add_event("Synthetic overnight", "2026-03-07", "23:15", "00:30",
                           overnight=True, reminder_minutes=15, recurrence_frequency="daily",
                           occurrence_count=3, meeting_link="https://example.invalid/room")
        trash = library.add_meeting("In Trash", "https://example.invalid/removed")
        library.delete_meeting(trash)
        snapshot = combined_backup.snapshot_library(library)
        (scratch / "library.sqlite3").write_bytes(snapshot)
        local = combined_backup.snapshot_local_calendar(calendar, date(2026, 3, 7), date(2026, 3, 12))
        (scratch / "calendar.sqlite3").write_bytes(local.data)
        combined_backup.create_backup(scratch / "combined.zip", library_snapshot=snapshot,
                                      calendar_snapshot=local)
        calendar.close()
        transfer.export_file(library, scratch / "windows.json")
    else:
        transfer.import_file(library, scratch / "apple.json")
        transfer.export_file(library, scratch / "returned.json")
        assert transfer.prepare_import(fixture) == transfer.prepare_import(scratch / "returned.json")
        subset = transfer.prepare_import(scratch / "single.json")
        assert len(subset["folders"]) == 2 and len(subset["meetings"]) == 1
        print("Windows → Apple → Windows v1 and selected export passed")
finally:
    library.close()
