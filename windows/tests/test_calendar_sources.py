from datetime import date, datetime, timezone

import pytest

from perspective_meetings.calendar_sources import (
    CalendarSourceError,
    filter_items,
    google_item,
    local_item,
    outlook_item,
    sort_items,
)


def test_combined_events_sort_by_local_time_and_keep_source():
    local = local_item({"id": "l", "title": "Local", "date": "2026-02-01",
                        "start": "12:00", "end": "13:00"})
    google = google_item({"id": "g", "summary": "Google",
                          "start": {"date": "2026-02-01"},
                          "end": {"date": "2026-02-02"}})
    graph = outlook_item({"id": "o", "subject": "Outlook",
                          "start": {"dateTime": "2026-02-01T10:00:00", "timeZone": "UTC"},
                          "end": {"dateTime": "2026-02-01T11:00:00", "timeZone": "UTC"}})
    assert graph.start == datetime(2026, 2, 1, 10, tzinfo=timezone.utc).astimezone().replace(
        tzinfo=None
    )
    assert google.start == date(2026, 2, 1)
    assert {item.source for item in sort_items([local, graph, google])} == {
        "Local", "Google", "Outlook",
    }
    assert sort_items([local, google])[0] == google
    assert filter_items([local, graph, google], "Google") == [google]
    assert filter_items([local, graph, google], "Local") == [local]
    assert filter_items([local, graph, google], "Outlook") == [graph]
    assert len(filter_items([local, graph, google], "All")) == 3
    with pytest.raises(ValueError):
        filter_items([local], "Unknown")


def test_outlook_all_day_dates_do_not_shift_with_computer_timezone():
    item = outlook_item({
        "id": "o", "subject": None, "isAllDay": True,
        "start": {"dateTime": "2026-02-01T00:00:00", "timeZone": "UTC"},
        "end": {"dateTime": "2026-02-02T00:00:00", "timeZone": "UTC"},
    })
    assert item.start == date(2026, 2, 1)
    assert item.end == date(2026, 2, 2)
    assert item.title == "(No title)"


@pytest.mark.parametrize("event", [
    {"id": "x", "start": {"dateTime": "2026-02-01T09:00:00"},
     "end": {"dateTime": "2026-02-01T10:00:00"}},
    {"id": "x", "start": {"date": "2026-02-01"},
     "end": {"dateTime": "2026-02-01T10:00:00Z"}},
])
def test_unsupported_google_time_data_fails_explicitly(event):
    with pytest.raises(CalendarSourceError):
        google_item(event)


def test_outlook_ambiguous_all_day_time_does_not_shift_silently():
    with pytest.raises(CalendarSourceError):
        outlook_item({
            "id": "x", "isAllDay": True,
            "start": {"dateTime": "2026-02-01T07:00:00", "timeZone": "UTC"},
            "end": {"dateTime": "2026-02-02T07:00:00", "timeZone": "UTC"},
        })


@pytest.mark.parametrize("clock", ["2026-11-01T01:30:00", "2026-03-08T02:30:00"])
def test_google_ambiguous_or_nonexistent_local_time_is_rejected(clock):
    with pytest.raises(CalendarSourceError):
        google_item({
            "id": "x",
            "start": {"dateTime": clock, "timeZone": "America/New_York"},
            "end": {"dateTime": "2026-11-01T04:30:00", "timeZone": "America/New_York"},
        })
