"""Normalize calendar-source events for a local-time chronological agenda."""

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class CalendarSourceError(ValueError):
    """An event cannot be displayed safely without losing its time semantics."""


@dataclass(frozen=True)
class AgendaItem:
    source: str
    event_id: str
    title: str
    start: date | datetime
    end: date | datetime
    raw: dict = field(repr=False, compare=False)


def _identity(event):
    if not isinstance(event, dict):
        raise CalendarSourceError("A calendar returned an invalid event.")
    event_id = event.get("id")
    title = event.get("title", event.get("summary", event.get("subject", "")))
    if title is None:
        title = ""
    if not isinstance(event_id, str) or not event_id or not isinstance(title, str):
        raise CalendarSourceError("A calendar returned an event without a valid ID or title.")
    return event_id, " ".join(title.split()) or "(No title)"


def local_item(event):
    event_id, title = _identity(event)
    try:
        day = date.fromisoformat(event["date"])
        start = datetime.combine(day, time.fromisoformat(event["start"]))
        end_day = day + timedelta(days=1 if event.get("overnight") else 0)
        end = datetime.combine(end_day, time.fromisoformat(event["end"]))
        if end <= start:
            raise ValueError
    except (KeyError, TypeError, ValueError, OverflowError):
        raise CalendarSourceError("A local calendar event has invalid dates or times.") from None
    return AgendaItem("Local", event_id, title, start, end, event)


def _google_time(value):
    if not isinstance(value, dict):
        raise ValueError
    if "date" in value and "dateTime" not in value:
        return date.fromisoformat(value["date"])
    if "dateTime" not in value or "date" in value:
        raise ValueError
    instant = datetime.fromisoformat(value["dateTime"].replace("Z", "+00:00"))
    if instant.utcoffset() is None:
        zone = value.get("timeZone")
        if not isinstance(zone, str) or not zone:
            raise ValueError
        local = instant
        timezone_info = ZoneInfo(zone)
        first = local.replace(tzinfo=timezone_info, fold=0)
        second = local.replace(tzinfo=timezone_info, fold=1)
        if (first.utcoffset() != second.utcoffset()
                or first.astimezone(timezone.utc).astimezone(timezone_info).replace(tzinfo=None) != local):
            raise ValueError
        instant = first
    return instant.astimezone().replace(tzinfo=None)


def google_item(event):
    event_id, title = _identity(event)
    try:
        start, end = _google_time(event["start"]), _google_time(event["end"])
        if type(start) is not type(end) or end <= start:
            raise ValueError
    except (KeyError, TypeError, ValueError, OverflowError, ZoneInfoNotFoundError):
        raise CalendarSourceError("A Google event has an unsupported date or time zone.") from None
    return AgendaItem("Google", event_id, title, start, end, event)


def _outlook_time(value):
    if not isinstance(value, dict) or value.get("timeZone") not in ("UTC", "Etc/UTC"):
        raise ValueError
    instant = datetime.fromisoformat(value["dateTime"].replace("Z", "+00:00"))
    if instant.utcoffset() not in (None, timedelta(0)):
        raise ValueError
    return instant.replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)


def outlook_item(event):
    event_id, title = _identity(event)
    try:
        if event.get("isAllDay") is True:
            values = (event["start"], event["end"])
            if any(not isinstance(value, dict) or value.get("timeZone") not in ("UTC", "Etc/UTC")
                   for value in values):
                raise ValueError
            moments = [datetime.fromisoformat(value["dateTime"].replace("Z", "+00:00"))
                       for value in values]
            if any(moment.time() != time.min or moment.utcoffset() not in (None, timedelta(0))
                   for moment in moments):
                raise ValueError
            start, end = (moment.date() for moment in moments)
        else:
            start, end = _outlook_time(event["start"]), _outlook_time(event["end"])
        if end <= start:
            raise ValueError
    except (KeyError, TypeError, ValueError, OverflowError):
        raise CalendarSourceError("An Outlook event has an unsupported date or time zone.") from None
    return AgendaItem("Outlook", event_id, title, start, end, event)


def sort_items(items):
    def key(item):
        is_timed = isinstance(item.start, datetime)
        day = item.start.date() if is_timed else item.start
        clock = item.start.time() if is_timed else time.min
        return day, is_timed, clock, item.title.casefold(), item.source, item.event_id

    return sorted(items, key=key)


def filter_items(items, source):
    if source not in ("All", "Combined", "Local", "iCloud", "Google", "Outlook"):
        raise ValueError("Choose a supported calendar source.")
    return sort_items(item for item in items if source == "All"
                      or (source == "Combined" and item.source in ("Local", "iCloud"))
                      or item.source == source)


def adjacent_item(items, selected, displayed_date, direction):
    """Find a strict chronological neighbor, using the start of the displayed day as anchor."""
    ordered = sort_items(items)
    if direction not in (-1, 1):
        raise ValueError("Direction must be -1 or 1.")
    if selected is not None:
        for index, item in enumerate(ordered):
            if (item.source, item.event_id) == (selected.source, selected.event_id):
                target = index + direction
                return ordered[target] if 0 <= target < len(ordered) else None
        return None
    before = [item for item in ordered
              if (item.start.date() if isinstance(item.start, datetime) else item.start)
              < displayed_date]
    after = [item for item in ordered
             if (item.start.date() if isinstance(item.start, datetime) else item.start)
             >= displayed_date]
    return (before[-1] if before else None) if direction < 0 else (after[0] if after else None)
