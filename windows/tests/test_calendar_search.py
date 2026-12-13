import sqlite3
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from perspective_meetings import calendar_search as search
from perspective_meetings.calendar_store import CalendarStore

DAY = date(2026, 12, 12)


@pytest.fixture
def store():
    store = CalendarStore.__new__(CalendarStore)
    store._db = sqlite3.connect(":memory:")
    store._db.row_factory = sqlite3.Row
    store._db.execute("PRAGMA foreign_keys = ON")
    store._initialize()
    yield store
    store.close()


def event(properties="", *, url="https://caldav.icloud.com/a.ics", uid="test"):
    return SimpleNamespace(
        url=url,
        data=("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\n"
              f"UID:{uid}\r\nDTSTART;VALUE=DATE:20261212\r\nDTEND;VALUE=DATE:20261213\r\n"
              + properties + "END:VEVENT\r\nEND:VCALENDAR\r\n"),
    )


@pytest.fixture
def remote(monkeypatch):
    client = SimpleNamespace(closed=False)
    client.close = lambda: setattr(client, "closed", True)
    calendar = SimpleNamespace(url="https://caldav.icloud.com/cal/", name="Work")
    calendar.events = list
    monkeypatch.setattr(search.icloud_agenda, "_connect",
                        lambda *args: (client, None, [calendar]))
    return client, calendar


def run(store, query, source="Local", **kwargs):
    return search.search_events(store, query, source=source, start_date=DAY, end_date=DAY,
                                **kwargs)


def test_local_recurring_occurrences_and_unsupported_fields(store):
    store.add_event("Straße Planning", "2026-12-11", "09:00", "10:00",
                    recurrence_frequency="daily", occurrence_count=3)
    result = run(store, "STRASSE")
    assert len(result.hits) == 1
    hit = result.hits[0]
    assert hit.item.start.date() == DAY
    assert hit.matched_fields == {"title"}
    assert hit.unsupported_fields == {"description", "participants"}
    assert result.local_unsupported_fields == {"description", "participants"}
    assert run(store, "not found").local_unsupported_fields == {"description", "participants"}


@pytest.mark.parametrize(("query", "matched"), [
    ("meeting", "title"), ("long description", "description"),
    ("jane doe", "participants"), ("test@example.com", "participants"),
    ("joão", "participants"),
])
def test_cloud_searches_unfolded_ical_fields(remote, query, matched):
    client, calendar = remote
    calendar.events = lambda: [event(
        'SUMMARY:Meeting\r\nDESCRIPTION:Long descri\r\n ption\\nnext\r\n'
        'ATTENDEE;CN="Jane Doe":mailto:test@example.com\r\n'
        'ATTENDEE;CN="João":mailto:joao@example.com\r\n'
    )]
    result = run(None, query, "iCloud")
    assert len(result.hits) == 1
    assert matched in result.hits[0].matched_fields
    assert not result.hits[0].missing_fields
    assert client.closed
    assert "Jane Doe" not in repr(result)
    assert "test@example.com" not in repr(result)


def test_combined_date_filter_source_selection_and_missing_fields(store, remote):
    client, calendar = remote
    store.add_event("Shared", "2026-12-12", "09:00", "10:00")
    other_day = event("SUMMARY:Shared\r\n", uid="other",
                      url="https://caldav.icloud.com/other.ics")
    other_day.data = other_day.data.replace("DTSTART;VALUE=DATE:20261212",
                                            "DTSTART;VALUE=DATE:20261213").replace(
                                                "DTEND;VALUE=DATE:20261213",
                                                "DTEND;VALUE=DATE:20261214")
    calendar.events = lambda: [event("SUMMARY:Shared\r\n"), other_day]
    result = run(store, "shared", "Combined", session=("user", "secret"))
    assert [hit.item.source for hit in result.hits] == ["iCloud", "Local"]
    assert result.hits[0].missing_fields == {"description", "participants"}
    assert client.closed
    assert "secret" not in repr(result)
    assert len(run(store, "shared", "Local").hits) == 1


def test_mixed_unsupported_events_and_failed_calendar_are_reported(remote, monkeypatch):
    client, calendar = remote
    bad_calendar = SimpleNamespace(url="https://other.example/cal/", name="bad")
    invalid_event_calendar = SimpleNamespace(
        url="https://caldav.icloud.com/other/", name="other",
        events=lambda: [event("SUMMARY:Unsafe\r\n", url="https://not-apple.example/event")],
    )
    monkeypatch.setattr(search.icloud_agenda, "_connect",
                        lambda *_: (client, None, [calendar, bad_calendar,
                                                  invalid_event_calendar]))
    calendar.events = lambda: [
        event("SUMMARY:Safe\r\nATTENDEE;CN=Example:urn:example:person\r\n"),
        event("SUMMARY:Recurring\r\nRRULE:FREQ=DAILY\r\n", uid="recurring",
              url="https://caldav.icloud.com/recurring.ics"),
        SimpleNamespace(url="https://caldav.icloud.com/b.ics", data="invalid"),
    ]
    result = run(None, "example", "iCloud")
    assert len(result.hits) == 1
    assert result.hits[0].unsupported_fields == {"participants"}
    assert result.partially_searchable_events == 1
    assert result.recurring_events == 1
    assert result.unsupported_events == 1
    assert result.failed_calendars == 2
    assert client.closed


def test_timed_event_converted_to_local_start_date(remote):
    _, calendar = remote
    item = event("SUMMARY:Meeting\r\n")
    item.data = item.data.replace("DTSTART;VALUE=DATE:20261212",
                                  "DTSTART:20261212T100000Z").replace(
                                      "DTEND;VALUE=DATE:20261213", "DTEND:20261212T110000Z")
    calendar.events = lambda: [item]
    local_day = datetime(2026, 12, 12, 10, tzinfo=timezone.utc).astimezone().date()
    report = search.search_events(None, "meeting", source="iCloud",
                                  start_date=local_day, end_date=local_day)
    assert len(report.hits) == 1


def test_limits_network_fanout_and_report_omissions(remote, monkeypatch):
    client, calendar = remote
    monkeypatch.setattr(search, "_MAX_CALENDARS", 1)
    monkeypatch.setattr(search, "_MAX_EVENTS_PER_CALENDAR", 1)
    calls = []
    calendar.events = lambda: calls.append(1) or [event("SUMMARY:yes\r\n"),
                                                  event("SUMMARY:yes\r\n")]
    monkeypatch.setattr(search.icloud_agenda, "_connect",
                        lambda *_: (client, None, [calendar, calendar]))
    result = run(None, "yes", "iCloud")
    assert len(result.hits) == 1
    assert (result.omitted_calendars, result.omitted_events, len(calls)) == (1, 1, 1)


def test_errors_are_sanitized_and_session_is_not_leaked(remote, monkeypatch):
    client, calendar = remote
    calendar.events = lambda: (_ for _ in ()).throw(RuntimeError("private secret"))
    result = run(None, "test", "iCloud", session=("user", "private secret"))
    assert result.failed_calendars == 1
    assert "private secret" not in repr(result)
    assert client.closed
    monkeypatch.setattr(search.icloud_agenda, "_connect",
                        lambda *_: (_ for _ in ()).throw(RuntimeError("private secret")))
    with pytest.raises(search.CalendarSearchError) as error:
        run(None, "test", "iCloud", session=("user", "private secret"))
    assert "private secret" not in str(error.value)


def test_password_required_is_preserved_and_session_passed_only_to_connection(remote, monkeypatch):
    client, _ = remote
    calls = []

    def connect(data_dir, session):
        calls.append((data_dir, session))
        return client, None, []

    monkeypatch.setattr(search.icloud_agenda, "_connect", connect)
    session = ("person@example.com", "private secret")
    result = run(None, "test", "iCloud", data_dir="data", session=session)
    assert calls == [("data", session)]
    assert client.closed
    assert "private secret" not in repr(result)

    def password_required(*_):
        raise search.icloud_agenda.ICloudPasswordRequired("person@example.com")

    monkeypatch.setattr(search.icloud_agenda, "_connect", password_required)
    with pytest.raises(search.icloud_agenda.ICloudPasswordRequired) as error:
        run(None, "test", "iCloud")
    assert error.value.email == "person@example.com"


def test_floating_and_recurrence_exception_data_reported(remote):
    _, calendar = remote
    floating = event("SUMMARY:Floating\r\n")
    floating.data = floating.data.replace("DTSTART;VALUE=DATE:20261212",
                                          "DTSTART:20261212T100000").replace(
                                              "DTEND;VALUE=DATE:20261213",
                                              "DTEND:20261212T110000")
    recurrence = event("SUMMARY:Repeat\r\nRECURRENCE-ID;VALUE=DATE:20261212\r\n",
                       uid="repeat", url="https://caldav.icloud.com/repeat.ics")
    calendar.events = lambda: [floating, recurrence]
    result = run(None, "test", "iCloud")
    assert (result.unsupported_events, result.recurring_events) == (1, 1)


def recurring_resource(override=""):
    return SimpleNamespace(
        url="https://caldav.icloud.com/repeat.ics",
        data=("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:series\r\n"
              "DTSTART;VALUE=DATE:20261210\r\nDTEND;VALUE=DATE:20261211\r\n"
              "RRULE:FREQ=DAILY\r\nEXDATE;VALUE=DATE:20261211\r\n"
              "SUMMARY:Original\r\nDESCRIPTION:Base\r\nEND:VEVENT\r\n"
              + override + "END:VCALENDAR\r\n"),
    )


def iana_resource(extra="", override="", *, start="20260307T013000", end="20260307T033000"):
    return SimpleNamespace(
        url="https://caldav.icloud.com/iana.ics",
        data=("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:iana\r\n"
              f"DTSTART;TZID=America/New_York:{start}\r\n"
              f"DTEND;TZID=America/New_York:{end}\r\n"
              "RRULE:FREQ=DAILY;COUNT=3\r\nSUMMARY:Meeting\r\n"
              + extra + "END:VEVENT\r\n" + override + "END:VCALENDAR\r\n"),
    )


def test_iana_recurring_search_preserves_dst_and_exact_duration(remote):
    _, calendar = remote
    calendar.events = lambda: [iana_resource()]
    result = search.search_events(None, "meeting", source="iCloud",
                                  start_date=date(2026, 3, 6), end_date=date(2026, 3, 11))
    zone = ZoneInfo("America/New_York")
    instants = [datetime(2026, 3, day, 1, 30, tzinfo=zone).astimezone(timezone.utc)
                for day in (7, 8, 9)]
    assert result.recurring_events == 0
    assert [hit.item.start for hit in result.hits] == [
        moment.astimezone().replace(tzinfo=None) for moment in instants
    ]
    assert [hit.item.end for hit in result.hits] == [
        (moment + timedelta(hours=2)).astimezone().replace(tzinfo=None) for moment in instants
    ]
    assert all(hit.item.raw["read_only"] for hit in result.hits)


def test_iana_autumn_transition_preserves_local_start(remote):
    _, calendar = remote
    calendar.events = lambda: [iana_resource(start="20261031T090000", end="20261031T100000")]
    result = search.search_events(None, "meeting", source="iCloud",
                                  start_date=date(2026, 10, 30), end_date=date(2026, 11, 4))
    expected = [datetime(2026, 10, 31, 9, tzinfo=ZoneInfo("America/New_York")),
                datetime(2026, 11, 1, 9, tzinfo=ZoneInfo("America/New_York")),
                datetime(2026, 11, 2, 9, tzinfo=ZoneInfo("America/New_York"))]
    assert [hit.item.start for hit in result.hits] == [
        value.astimezone().replace(tzinfo=None) for value in expected
    ]
    assert result.recurring_events == 0


@pytest.mark.parametrize(("start", "end", "first", "last"), [
    ("20260307T023000", "20260307T033000", date(2026, 3, 6), date(2026, 3, 12)),
    ("20261031T013000", "20261031T023000", date(2026, 10, 30), date(2026, 11, 5)),
    ("20260308T023000", "20260308T043000", date(2026, 3, 6), date(2026, 3, 12)),
])
def test_iana_nonexistent_or_ambiguous_wall_times_are_not_guessed(remote, start, end, first, last):
    _, calendar = remote
    calendar.events = lambda: [iana_resource(start=start, end=end)]
    result = search.search_events(None, "meeting", source="iCloud", start_date=first, end_date=last)
    assert not result.hits
    assert result.recurring_events == 1


def test_iana_invalid_occurrence_does_not_shift_finite_count_silently(remote):
    _, calendar = remote
    calendar.events = lambda: [iana_resource(start="20260307T023000", end="20260307T033000")]
    result = search.search_events(None, "meeting", source="iCloud",
                                  start_date=date(2026, 3, 10), end_date=date(2026, 3, 10))
    assert not result.hits and result.recurring_events == 1


def test_iana_open_ended_search_respects_expansion_budget(remote, monkeypatch):
    _, calendar = remote
    resource = iana_resource(start="20260307T090000", end="20260307T100000")
    resource.data = resource.data.replace("RRULE:FREQ=DAILY;COUNT=3", "RRULE:FREQ=DAILY")
    calendar.events = lambda: [resource]
    monkeypatch.setattr(search, "_MAX_WINDOWS_PER_SERIES", 1)
    result = search.search_events(None, "meeting", source="iCloud",
                                  start_date=date(2026, 3, 1), end_date=date(2030, 3, 1))
    assert result.hits
    assert len(result.hits) <= 366
    assert result.recurring_events == 0
    assert result.truncated_recurrences == 1


def test_iana_detached_override_and_exclusion_preserve_source(remote):
    _, calendar = remote
    master = iana_resource("EXDATE;TZID=America/New_York:20260307T013000\r\n")
    detached = SimpleNamespace(
        url="https://caldav.icloud.com/override.ics",
        data=("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:iana\r\n"
              "RECURRENCE-ID:20260308T063000Z\r\n"
              "DTSTART;TZID=America/New_York:20260309T110000\r\n"
              "DTEND;TZID=America/New_York:20260309T120000\r\n"
              "SUMMARY:Moved\r\nATTENDEE;CN=Alex:mailto:alex@example.com\r\n"
              "END:VEVENT\r\nEND:VCALENDAR\r\n"),
    )
    calendar.events = lambda: [master, detached]
    result = search.search_events(None, "alex@example", source="iCloud",
                                  start_date=date(2026, 3, 6), end_date=date(2026, 3, 11))
    assert result.recurring_events == 0
    assert len(result.hits) == 1
    assert result.hits[0].item.raw["resource_url"].endswith("override.ics")
    expected = datetime(2026, 3, 9, 11, tzinfo=ZoneInfo("America/New_York"))
    assert result.hits[0].item.start == expected.astimezone().replace(tzinfo=None)


def test_iana_inconsistent_embedded_timezone_is_rejected(remote):
    from perspective_meetings.icloud_calendar import create_ical

    _, calendar = remote
    data = create_ical("Meeting", "2026-03-07 09:00", "2026-03-07 10:00",
                       "America/New_York", "Daily", 1, 3)
    resource = SimpleNamespace(url="https://caldav.icloud.com/zoned.ics", data=data)
    calendar.events = lambda: [resource]
    result = search.search_events(None, "meeting", source="iCloud",
                                  start_date=date(2026, 3, 6), end_date=date(2026, 3, 11))
    assert len(result.hits) == 3 and result.recurring_events == 0
    resource.data = data.replace("TZOFFSETTO:-0400", "TZOFFSETTO:-0500").replace(
        "TZOFFSETFROM:-0400", "TZOFFSETFROM:-0500")
    result = search.search_events(None, "meeting", source="iCloud",
                                  start_date=date(2026, 3, 6), end_date=date(2026, 3, 11))
    assert not result.hits and result.recurring_events == 1


def test_iana_unknown_or_inconsistent_tzid_is_rejected(remote):
    _, calendar = remote
    resource = iana_resource()
    resource.data = resource.data.replace("America/New_York", "Invalid/NoSuchZone")
    calendar.events = lambda: [resource]
    result = search.search_events(None, "meeting", source="iCloud",
                                  start_date=date(2026, 3, 6), end_date=date(2026, 3, 11))
    assert not result.hits and result.recurring_events == 1
    resource.data = iana_resource().data.replace("DTEND;TZID=America/New_York",
                                                "DTEND;TZID=America/Chicago")
    result = search.search_events(None, "meeting", source="iCloud",
                                  start_date=date(2026, 3, 6), end_date=date(2026, 3, 11))
    assert not result.hits and result.recurring_events == 1


def test_iana_invalid_exception_and_orphan_override_are_rejected(remote):
    _, calendar = remote
    resource = iana_resource("EXDATE;TZID=America/Chicago:20260308T013000\r\n")
    calendar.events = lambda: [resource]
    result = search.search_events(None, "meeting", source="iCloud",
                                  start_date=date(2026, 3, 6), end_date=date(2026, 3, 12))
    assert not result.hits and result.recurring_events == 1
    override = ("BEGIN:VEVENT\r\nUID:iana\r\nRECURRENCE-ID:20260315T053000Z\r\n"
                "DTSTART;TZID=America/New_York:20260309T110000\r\n"
                "DTEND;TZID=America/New_York:20260309T120000\r\n"
                "SUMMARY:Moved\r\nEND:VEVENT\r\n")
    calendar.events = lambda: [iana_resource(override=override)]
    result = search.search_events(None, "meeting", source="iCloud",
                                  start_date=date(2026, 3, 6), end_date=date(2026, 3, 12))
    assert not result.hits and result.recurring_events == 1


def test_conflicting_detached_timezone_definitions_are_rejected(remote):
    from icalendar import Calendar

    from perspective_meetings.icloud_calendar import create_ical

    _, calendar = remote
    source = create_ical("Meeting", "2026-03-07 09:00", "2026-03-07 10:00",
                         "America/New_York", "Daily", 1, 3)
    master = SimpleNamespace(url="https://caldav.icloud.com/master.ics", data=source)
    calendar_data = Calendar.from_ical(source)
    uid = str(calendar_data.walk("VEVENT")[0]["uid"])
    zone = calendar_data.walk("VTIMEZONE")[0].to_ical().decode("utf-8").replace(
        "TZOFFSETTO:-0400", "TZOFFSETTO:-0500"
    )
    detached = SimpleNamespace(
        url="https://caldav.icloud.com/override.ics",
        data=("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n" + zone + "BEGIN:VEVENT\r\n"
              f"UID:{uid}\r\nRECURRENCE-ID:20260308T130000Z\r\n"
              "DTSTART;TZID=America/New_York:20260309T110000\r\n"
              "DTEND;TZID=America/New_York:20260309T120000\r\n"
              "SUMMARY:Moved\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"),
    )
    calendar.events = lambda: [master, detached]
    result = search.search_events(None, "meeting", source="iCloud",
                                  start_date=date(2026, 3, 6), end_date=date(2026, 3, 12))
    assert not result.hits and result.recurring_events == 2


def test_infinite_recurrence_exception_and_read_only_identity(remote):
    _, calendar = remote
    override = ("BEGIN:VEVENT\r\nUID:series\r\n"
                "RECURRENCE-ID;VALUE=DATE:20261212\r\n"
                "DTSTART;VALUE=DATE:20261214\r\nDTEND;VALUE=DATE:20261215\r\n"
                "SUMMARY:Changed\r\nATTENDEE;CN=Alex:mailto:alex@example.com\r\n"
                "END:VEVENT\r\n")
    calendar.events = lambda: [recurring_resource(override)]
    result = search.search_events(None, "original", source="iCloud",
                                  start_date=date(2026, 12, 11),
                                  end_date=date(2026, 12, 14))
    assert [hit.item.start for hit in result.hits] == [date(2026, 12, 13), date(2026, 12, 14)]
    assert result.recurring_events == 0
    changed = search.search_events(None, "alex@example", source="iCloud",
                                   start_date=DAY, end_date=date(2026, 12, 14))
    assert len(changed.hits) == 1
    item = changed.hits[0].item
    assert item.start == date(2026, 12, 14)
    assert item.raw["recurrence_id"] == "2026-12-12"
    assert item.raw["resource_url"].endswith("repeat.ics")
    assert item.raw["read_only"]
    assert "event_url" not in item.raw and "calendar_url" not in item.raw
    assert item.event_id != result.hits[1].item.event_id


def test_cancelled_override_and_detached_resources(remote):
    _, calendar = remote
    cancelled = ("BEGIN:VEVENT\r\nUID:series\r\n"
                 "RECURRENCE-ID;VALUE=DATE:20261212\r\n"
                 "DTSTART;VALUE=DATE:20261212\r\nDTEND;VALUE=DATE:20261213\r\n"
                 "STATUS:CANCELLED\r\nSUMMARY:Original\r\nEND:VEVENT\r\n")
    calendar.events = lambda: [recurring_resource(cancelled)]
    report = run(None, "original", "iCloud")
    assert not report.hits
    assert report.recurring_events == 0
    detached = event("SUMMARY:Detached\r\nRECURRENCE-ID;VALUE=DATE:20261212\r\n",
                     url="https://caldav.icloud.com/detached.ics")
    detached.data = detached.data.replace("UID:test", "UID:series")
    calendar.events = lambda: [recurring_resource(), detached]
    report = run(None, "original", "iCloud")
    assert not report.hits
    assert report.recurring_events == 0
    report = run(None, "detached", "iCloud")
    assert len(report.hits) == 1
    assert report.hits[0].item.raw["resource_url"].endswith("detached.ics")
    assert report.hits[0].item.raw["master_resource_url"].endswith("repeat.ics")


def test_unmatched_and_duplicate_detached_exceptions_are_reported(remote):
    _, calendar = remote
    detached = event("SUMMARY:Detached\r\nRECURRENCE-ID;VALUE=DATE:20261212\r\n",
                     url="https://caldav.icloud.com/detached.ics")
    detached.data = detached.data.replace("UID:test", "UID:series")
    calendar.events = lambda: [detached]
    assert run(None, "detached", "iCloud").recurring_events == 1
    duplicate = event("SUMMARY:Detached\r\nRECURRENCE-ID;VALUE=DATE:20261212\r\n",
                      url="https://caldav.icloud.com/duplicate.ics")
    duplicate.data = duplicate.data.replace("UID:test", "UID:series")
    calendar.events = lambda: [recurring_resource(), detached, duplicate]
    result = run(None, "detached", "iCloud")
    assert not result.hits and result.recurring_events == 3


def test_high_frequency_is_reported_as_unsupported(remote):
    _, calendar = remote
    item = recurring_resource()
    item.data = item.data.replace("FREQ=DAILY", "FREQ=MINUTELY")
    calendar.events = lambda: [item]
    report = run(None, "original", "iCloud")
    assert not report.hits and report.recurring_events == 1


def test_unlimited_range_is_windowed_and_reports_truncation(remote, monkeypatch):
    _, calendar = remote
    calendar.events = lambda: [recurring_resource()]
    monkeypatch.setattr(search, "_MAX_WINDOWS_PER_SERIES", 1)
    report = search.search_events(None, "original", source="iCloud",
                                  start_date=DAY, end_date=date(2030, 1, 1))
    assert len(report.hits) == 366
    assert report.hits[0].item.start == DAY
    assert report.truncated_recurrences == 1
    assert report.recurring_events == 0


def test_multiple_expansion_windows_do_not_duplicate_boundary_hits(remote):
    _, calendar = remote
    calendar.events = lambda: [recurring_resource()]
    report = search.search_events(None, "original", source="iCloud",
                                  start_date=DAY, end_date=date(2028, 1, 1))
    days = [hit.item.start for hit in report.hits]
    assert len(days) == (date(2028, 1, 1) - DAY).days + 1
    assert len(days) == len(set(days))
    assert not report.truncated_recurrences


def test_long_range_skips_windows_before_series_start(remote, monkeypatch):
    _, calendar = remote
    calendar.events = lambda: [recurring_resource()]
    monkeypatch.setattr(search, "_MAX_WINDOWS_PER_SERIES", 1)
    result = search.search_events(None, "original", source="iCloud",
                                  start_date=date(1900, 1, 1), end_date=date(9998, 1, 1))
    assert result.hits[0].item.start == date(2026, 12, 10)
    assert result.truncated_recurrences == 1


def test_local_sql_rows_are_bounded_and_truncation_is_reported(store, monkeypatch):
    for index in range(3):
        store.add_event(f"Meeting {index}", "2026-12-12", "09:00", "10:00")
    monkeypatch.setattr(search, "_MAX_LOCAL_EVENTS", 2)
    result = run(store, "meeting")
    assert len(result.hits) == 2
    assert result.truncated_local


def test_far_from_origin_and_large_calendar_data_are_explicitly_truncated(remote, monkeypatch):
    _, calendar = remote
    old = recurring_resource()
    old.data = old.data.replace("20261210", "19000101").replace("20261211", "19000102")
    calendar.events = lambda: [old]
    result = run(None, "original", "iCloud")
    assert result.truncated_recurrences == 1
    assert not result.hits
    first, second = event("SUMMARY:First\r\n"), event(
        "SUMMARY:Second\r\n", uid="second", url="https://caldav.icloud.com/second.ics"
    )
    calendar.events = lambda: [first, second]
    monkeypatch.setattr(search, "_MAX_CALENDAR_DATA", len(first.data))
    result = run(None, "first", "iCloud")
    assert len(result.hits) == 1
    assert result.omitted_events == 1


@pytest.mark.parametrize("kwargs", [
    {"query": ""}, {"source": "Google"}, {"start_date": "2026-12-12"},
    {"start_date": date(2026, 12, 13)}, {"end_date": datetime(2026, 12, 12)},
])
def test_invalid_arguments_rejected_before_io(store, kwargs, monkeypatch):
    monkeypatch.setattr(search, "_local_events", lambda *_: pytest.fail("unexpected read"))
    values = {"query": "text", "source": "Local", "start_date": DAY, "end_date": DAY}
    values.update(kwargs)
    with pytest.raises(ValueError):
        search.search_events(store, **values)
