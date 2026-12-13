"""Read-only event search. Run iCloud searches off the UI thread.

Dates are inclusive event *start* dates in the computer's local time; all-day
dates are not time-zone shifted. Event details and identifiers are private.
"""

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Literal
from urllib.parse import quote, unquote

from . import icloud_agenda
from . import icloud_calendar as cloud
from .calendar_sources import AgendaItem, local_item, sort_items

SearchField = Literal["title", "description", "participants"]
_MAX_CALENDARS = 100
_MAX_EVENTS_PER_CALENDAR = 5000
_WINDOW_DAYS = 366
_MAX_SERIES_OCCURRENCES = 1000
_MAX_EXPANDED_OCCURRENCES = 10000
_MAX_EXPANSION_WINDOWS = 100
_MAX_WINDOWS_PER_SERIES = 20
_MAX_LOCAL_EVENTS = 10000
_MAX_ICAL_DATA = 2_000_000
_MAX_CALENDAR_DATA = 16_000_000


class CalendarSearchError(Exception):
    """A search failed; the message is safe to show to the user."""


@dataclass(frozen=True)
class SearchHit:
    # AgendaItem.raw contains private identifiers and, for local events, links.
    item: AgendaItem = field(repr=False)
    matched_fields: frozenset[SearchField]
    missing_fields: frozenset[SearchField]
    unsupported_fields: frozenset[SearchField] = frozenset()


@dataclass(frozen=True)
class SearchReport:
    hits: tuple[SearchHit, ...]
    # These are source capabilities, including when there are no matches.
    local_unsupported_fields: frozenset[SearchField]
    unsupported_events: int = 0
    recurring_events: int = 0
    failed_calendars: int = 0
    omitted_calendars: int = 0
    omitted_events: int = 0
    partially_searchable_events: int = 0
    close_failed: bool = False
    truncated_local: bool = False
    truncated_recurrences: int = 0


class _UnsupportedRecurrence(Exception):
    pass


class _ExpansionLimit(Exception):
    pass


def _cloud_item(calendar, event, component, *, recurring=False, master_url=None):
    calendar_url, event_url = str(calendar.url), str(event.url)
    cloud._apple_url(calendar_url)
    cloud._apple_url(event_url)
    start, end = component.decoded("dtstart"), component.decoded("dtend")
    if type(start) is not type(end) or not isinstance(start, (date, datetime)):
        raise ValueError
    if isinstance(start, datetime):
        if start.utcoffset() is None or end.utcoffset() is None:
            raise ValueError
        start = start.astimezone().replace(tzinfo=None)
        end = end.astimezone().replace(tzinfo=None)
    if end <= start:
        raise ValueError

    missing, unsupported = set(), set()
    texts = {}
    for prop, name in (("summary", "title"), ("description", "description")):
        value = component.get(prop)
        if value is None:
            missing.add(name)
            texts[name] = ""
        elif isinstance(value, list):
            raise ValueError
        else:
            texts[name] = str(value)
    attendees = component.get("attendee")
    people = []
    if attendees is None:
        missing.add("participants")
    else:
        for attendee in attendees if isinstance(attendees, list) else [attendees]:
            cn = attendee.params.get("CN")
            if isinstance(cn, str) and cn:
                people.append(cn)
            elif cn is not None:
                unsupported.add("participants")
            address = str(attendee)
            if address[:7].casefold() == "mailto:" and address[7:]:
                people.append(unquote(address[7:]))
            else:
                unsupported.add("participants")
    texts["participants"] = "\n".join(people)
    title = " ".join(texts["title"].split()) or "(No title)"
    if recurring:
        recurrence_id = _occurrence_key(component.decoded("recurrence-id"))
        event_id = event_url + "#occurrence:" + quote(recurrence_id, safe="")
        # Deliberately omit keys accepted by the existing iCloud mutation API.
        raw = {"source_calendar_url": calendar_url, "resource_url": event_url,
               "master_resource_url": master_url, "recurrence_id": recurrence_id,
               "read_only": True}
    else:
        event_id = event_url
        raw = {"calendar_url": calendar_url, "event_url": event_url}
    raw["calendar_name"] = str(calendar.name or "(Unnamed calendar)")
    item = AgendaItem("iCloud", event_id, title, start, end, raw)
    return item, texts, frozenset(missing), frozenset(unsupported)


def _recurring(components):
    return len(components) != 1 or any(
        key in component for component in components
        for key in ("rrule", "rdate", "exdate", "exrule", "recurrence-id")
    )


def _occurrence_key(value):
    if isinstance(value, datetime):
        if value.utcoffset() is None:
            raise _UnsupportedRecurrence
        value = value.astimezone(timezone.utc)
    return value.isoformat()


def _expand_iana(parsed, components, first, last):
    """Cross-check bounded expansion against the shared IANA recurrence engine."""
    import recurring_ical_events

    from . import calendar_recurrence as recurrence

    (_master, zone, embedded, start, end, _frequency, _interval, _count, _until,
     _excluded, _included, overrides) = recurrence._series(parsed, components)
    if zone is None or not getattr(zone, "key", None):
        raise _UnsupportedRecurrence
    if (first - start.astimezone(zone).date()).days > 36600:
        raise _ExpansionLimit

    expected = recurrence.ical_rows(parsed.to_ical(), "", "Occurrences", first, last)
    if expected is None or any(row.start is None for row in expected):
        if expected and any("limit" in row.recurrence.lower() for row in expected):
            raise _ExpansionLimit
        raise _UnsupportedRecurrence

    begin = first - timedelta(days=min(2, first.toordinal() - 1))
    finish = last + timedelta(days=min(2, date.max.toordinal() - last.toordinal()))
    occurrences = recurring_ical_events.of(parsed).between(begin, finish)
    if len(occurrences) > _MAX_SERIES_OCCURRENCES:
        raise _ExpansionLimit
    actual, found = [], Counter()
    for component in occurrences:
        if str(component.get("status", "")).upper() == "CANCELLED":
            continue
        original = recurrence._point(component["recurrence-id"], zone, embedded)
        actual_start = recurrence._point(component["dtstart"], zone, embedded)
        if original in overrides:
            actual_end = recurrence._point(component["dtend"], zone, embedded)
        else:
            actual_end = actual_start + (end - start)
            recurrence._check_instant(actual_end, zone, embedded)
            wall_end = actual_end.astimezone(zone).replace(tzinfo=None)
            if recurrence._wall(wall_end, zone, embedded) is None:
                raise _UnsupportedRecurrence
            del component["dtend"]
            component.add("dtend", actual_end)
        if actual_end <= actual_start:
            raise _UnsupportedRecurrence
        if first <= actual_start.astimezone().date() <= last:
            found[(actual_start, actual_end, recurrence._component_title(component))] += 1
        actual.append(component)
    expected_counts = Counter(
        (row.start.astimezone(timezone.utc), row.end.astimezone(timezone.utc), row.title)
        for row in expected
    )
    if found != expected_counts:
        raise _UnsupportedRecurrence
    return actual


def _expand(parsed, components, first, last):
    """Conservatively expand one resource, including in-resource exceptions."""
    import recurring_ical_events

    masters = [component for component in components if "recurrence-id" not in component]
    if len(masters) != 1:
        raise _UnsupportedRecurrence
    if len(components) > 100:
        raise _ExpansionLimit
    master = masters[0]
    if str(master.get("status", "")).upper() == "CANCELLED":
        return []
    rule = master.get("rrule")
    if (not rule or isinstance(rule, list) or set(rule) - {
            "FREQ", "INTERVAL", "COUNT", "UNTIL", "BYDAY", "BYMONTH",
            "BYMONTHDAY", "BYSETPOS", "WKST"
    } or len(rule.to_ical()) > 2048):
        raise _UnsupportedRecurrence
    frequency = rule.get("FREQ", [])
    if len(frequency) != 1 or str(frequency[0]).upper() not in {
        "DAILY", "WEEKLY", "MONTHLY", "YEARLY"
    }:
        raise _UnsupportedRecurrence
    if any("exrule" in component for component in components):
        raise _UnsupportedRecurrence
    if master["dtstart"].params.get("TZID"):
        for key in ("rdate", "exdate"):
            values = master.get(key, [])
            if not isinstance(values, list):
                values = [values]
            if sum(len(value.dts) for value in values) > _MAX_SERIES_OCCURRENCES:
                raise _ExpansionLimit
        return _expand_iana(parsed, components, first, last)
    for component in components:
        if "recurrence-id" in component and component["recurrence-id"].params.get("RANGE"):
            raise _UnsupportedRecurrence
        if component is not master and any(key in component for key in ("rrule", "rdate", "exdate")):
            raise _UnsupportedRecurrence
        start, end = component.decoded("dtstart"), component.decoded("dtend")
        if type(start) is not type(end) or not isinstance(start, (date, datetime)) or end <= start:
            raise _UnsupportedRecurrence
        if end - start > timedelta(days=31):
            raise _UnsupportedRecurrence
        if isinstance(start, datetime) and (
            start.utcoffset() != timedelta(0) or end.utcoffset() != timedelta(0)
            or not component["dtstart"].to_ical().endswith(b"Z")
            or not component["dtend"].to_ical().endswith(b"Z")
        ):
            raise _UnsupportedRecurrence
    base = master.decoded("dtstart")
    base_date = base.date() if isinstance(base, datetime) else base
    if (first - base_date).days > 36600:
        raise _ExpansionLimit
    for component in components:
        if "recurrence-id" in component:
            rid = component.decoded("recurrence-id")
            if type(rid) is not type(base) or (isinstance(rid, datetime)
                                               and rid.utcoffset() != timedelta(0)):
                raise _UnsupportedRecurrence
    for key in ("rdate", "exdate"):
        values = master.get(key, [])
        if not isinstance(values, list):
            values = [values]
        if sum(len(value.dts) for value in values) > _MAX_SERIES_OCCURRENCES:
            raise _ExpansionLimit
        for value in values:
            for entry in value.dts:
                dt = entry.dt
                if type(dt) is not type(base) or (
                    isinstance(dt, datetime) and dt.utcoffset() != timedelta(0)
                ):
                    raise _UnsupportedRecurrence
    # Padding accommodates UTC occurrences whose local start falls on a boundary.
    start = first - timedelta(days=min(2, first.toordinal() - 1))
    end = last + timedelta(days=min(2, date.max.toordinal() - last.toordinal()))
    occurrences = recurring_ical_events.of(parsed).between(start, end)
    if len(occurrences) > _MAX_SERIES_OCCURRENCES:
        raise _ExpansionLimit
    return [component for component in occurrences
            if str(component.get("status", "")).upper() != "CANCELLED"]


def _in_range(item, start_date, end_date):
    day = item.start.date() if isinstance(item.start, datetime) else item.start
    return start_date <= day <= end_date


def _local_events(store, first, last):
    """Bound returned rows without opening a second SQLite connection."""
    cursor = store._db.execute(
        store._event_select() + """ WHERE e.event_date >= ? AND e.event_date <= ?
        ORDER BY e.event_date, e.start_time, e.end_time, e.title, e.id LIMIT ?""",
        (first.isoformat(), last.isoformat(), _MAX_LOCAL_EVENTS + 1),
    )
    rows = cursor.fetchall()
    return [store._event(row) for row in rows[:_MAX_LOCAL_EVENTS]], len(rows) > _MAX_LOCAL_EVENTS


def _windows(first, last):
    while True:
        final = first + timedelta(days=min(_WINDOW_DAYS - 1, (last - first).days))
        yield first, final
        if final == last:
            return
        first = final + timedelta(days=1)


def _earliest_start(components):
    """Skip empty leading windows, including moved overrides and RDATEs."""
    starts = [component.decoded("dtstart") for component in components]
    master = next(component for component in components if "recurrence-id" not in component)
    rdates = master.get("rdate", [])
    if not isinstance(rdates, list):
        rdates = [rdates]
    starts.extend(entry.dt for value in rdates for entry in value.dts)
    days = []
    for value in starts:
        if isinstance(value, datetime):
            if value.utcoffset() is None:
                raise _UnsupportedRecurrence
            days.append(value.astimezone().date())
        elif isinstance(value, date):
            days.append(value)
        else:
            raise _UnsupportedRecurrence
    first = min(days)
    return first - timedelta(days=min(2, first.toordinal() - 1))


def search_events(store, query, *, source, start_date, end_date, data_dir=None, session=None):
    """Search Local, iCloud, or Combined by inclusive local start date.

    ``store`` is an open CalendarStore (required for Local/Combined). ``session``
    is the existing optional (account email, app-specific password) pair; it is
    passed only to iCloud's existing connection helper, never retained. Results
    include no descriptions or attendees. They and AgendaItem.raw are sensitive.
    Any date range is accepted. Local rows, recurrence windows and occurrences
    have processing caps; the report explicitly indicates truncated searches.
    Unsupported recurrence and event data are counted, even outside the range.
    At most 100 calendars and 5000 events per calendar are processed; the
    existing CalDAV list call may fetch a larger response.
    Missing fields are absent from an event; unsupported fields could not be
    searched completely. Local descriptions and participants are unsupported.
    IANA-timed recurrence uses the shared conservative validator; its
    unsupported rules, time zones and unsafe wall times are counted as omitted.
    """
    if source not in ("Local", "iCloud", "Combined"):
        raise ValueError("Choose Local, iCloud, or Combined.")
    if type(start_date) is not date or type(end_date) is not date or end_date < start_date:
        raise ValueError("Choose a valid inclusive date range.")
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Enter search text.")
    if source in ("Local", "Combined") and store is None:
        raise ValueError("A local calendar store is required.")
    needle = query.strip().casefold()
    hits = []
    local_missing = frozenset(("description", "participants"))
    unsupported_events = recurring_events = failed = omitted_calendars = omitted_events = partial = 0
    close_failed = False
    expanded_count = 0
    windows_used = truncated_recurrences = 0
    truncated_local = False

    if source in ("Local", "Combined"):
        try:
            events, truncated_local = _local_events(store, start_date, end_date)
        except Exception:  # noqa: BLE001 - do not expose storage errors
            raise CalendarSearchError("The local calendar could not be searched.") from None
        for event in events:
            try:
                item = local_item(event)
                if needle in event["title"].casefold():
                    hits.append(SearchHit(item, frozenset(("title",)), frozenset(),
                                          local_missing))
            except Exception:  # noqa: BLE001 - malformed saved events must not stop the search
                unsupported_events += 1

    if source in ("iCloud", "Combined"):
        try:
            # Keep the no-session calling convention used by the agenda.
            connection = (icloud_agenda._connect(data_dir, session) if session
                          else icloud_agenda._connect(data_dir))
            client, _, calendars = connection
        except icloud_agenda.ICloudPasswordRequired as exc:
            raise icloud_agenda.ICloudPasswordRequired(exc.email) from None
        except Exception:  # noqa: BLE001 - provider errors may contain secrets
            raise CalendarSearchError("The iCloud calendar could not be searched.") from None
        try:
            try:
                import recurring_ical_events  # noqa: F401
                from icalendar import Calendar
            except ImportError:
                raise CalendarSearchError("iCloud calendar support is not installed.") from None
            calendars = list(calendars)
            omitted_calendars = max(0, len(calendars) - _MAX_CALENDARS)
            for calendar in calendars[:_MAX_CALENDARS]:
                try:
                    cloud._apple_url(calendar.url)
                    events = cloud.list_events(calendar)
                except Exception:  # noqa: BLE001 - provider errors may contain private data
                    failed += 1
                    continue
                omitted_events += max(0, len(events) - _MAX_EVENTS_PER_CALENDAR)
                resources = []
                inspected_size = 0
                uncertain = len(events) > _MAX_EVENTS_PER_CALENDAR
                selected = events[:_MAX_EVENTS_PER_CALENDAR]
                for index, event in enumerate(selected):
                    try:
                        cloud._apple_url(event.url)
                        data = event.data
                        if (not isinstance(data, (str, bytes)) or not data
                                or len(data) > _MAX_ICAL_DATA):
                            raise ValueError
                        if inspected_size + len(data) > _MAX_CALENDAR_DATA:
                            omitted_events += len(selected) - index
                            uncertain = True
                            break
                        inspected_size += len(data)
                        parsed = Calendar.from_ical(data)
                        components = parsed.walk("VEVENT")
                        if not components:
                            raise ValueError
                        uids = {str(component.get("uid", "")).strip() for component in components}
                        if len(uids) != 1 or not next(iter(uids)):
                            uncertain = True
                            if _recurring(components):
                                recurring_events += 1
                                continue
                        resources.append((event, parsed, components, uids))
                    except Exception:  # noqa: BLE001 - untrusted iCalendar data
                        unsupported_events += 1
                        uncertain = True
                groups = {}
                for index, resource in enumerate(resources):
                    uids = resource[3]
                    uid = next(iter(uids)) if len(uids) == 1 else ""
                    groups.setdefault(("uid", uid) if uid else ("unknown", index), []).append(resource)
                for group in groups.values():
                    event, parsed, components, _ = group[0]
                    components = [component for resource in group for component in resource[2]]
                    recurring = _recurring(components)
                    try:
                        if recurring:
                            if uncertain:
                                raise _UnsupportedRecurrence
                            masters = [(resource, component) for resource in group
                                       for component in resource[2]
                                       if "recurrence-id" not in component]
                            if len(masters) != 1:
                                raise _UnsupportedRecurrence
                            master_resource = masters[0][0]
                            master_event = master_resource[0]
                            merged = deepcopy(master_resource[1])
                            zones = {}
                            for resource in group:
                                for zone in resource[1].walk("VTIMEZONE"):
                                    tzid = str(zone.get("tzid", ""))
                                    encoded = zone.to_ical()
                                    if not tzid or (tzid in zones and zones[tzid] != encoded):
                                        raise _UnsupportedRecurrence
                                    if tzid not in zones and resource is not master_resource:
                                        merged.add_component(deepcopy(zone))
                                    zones[tzid] = encoded
                            override_resources = {}
                            for resource in group:
                                for component in resource[2]:
                                    if "recurrence-id" in component:
                                        rid = _occurrence_key(component.decoded("recurrence-id"))
                                        if rid in override_resources:
                                            raise _UnsupportedRecurrence
                                        override_resources[rid] = resource[0]
                                        if resource is not master_resource:
                                            merged.add_component(deepcopy(component))
                            occurrences = []
                            series_truncated = False
                            earliest = _earliest_start(components)
                            search_start = max(start_date, min(earliest, end_date))
                            for index, (first, last) in enumerate(_windows(search_start, end_date)):
                                if (index >= _MAX_WINDOWS_PER_SERIES
                                        or windows_used >= _MAX_EXPANSION_WINDOWS
                                        or expanded_count >= _MAX_EXPANDED_OCCURRENCES):
                                    series_truncated = True
                                    break
                                windows_used += 1
                                try:
                                    values = _expand(merged, components, first, last)
                                except _ExpansionLimit:
                                    series_truncated = True
                                    break
                                available = _MAX_EXPANDED_OCCURRENCES - expanded_count
                                if len(values) > available:
                                    values = values[:available]
                                    series_truncated = True
                                expanded_count += len(values)
                                occurrences.extend((component, first, last) for component in values)
                                if series_truncated:
                                    break
                        else:
                            occurrences = [(component, start_date, end_date) for component in components]
                        resource_hits, resource_partial = [], 0
                        for component, first, last in occurrences:
                            occurrence_event = event
                            master_url = None
                            if recurring:
                                rid = _occurrence_key(component.decoded("recurrence-id"))
                                occurrence_event = override_resources.get(rid, master_event)
                                master_url = str(master_event.url)
                            item, texts, missing, unsupported = _cloud_item(
                                calendar, occurrence_event, component, recurring=recurring,
                                master_url=master_url,
                            )
                            if unsupported:
                                resource_partial += 1
                            matched = frozenset(key for key, value in texts.items()
                                                if needle in value.casefold())
                            if matched and _in_range(item, first, last):
                                resource_hits.append(SearchHit(item, matched, missing, unsupported))
                        hits.extend(resource_hits)
                        partial += resource_partial
                        if recurring and series_truncated:
                            truncated_recurrences += len(group)
                    except Exception:  # noqa: BLE001 - untrusted recurrence or event data
                        if recurring:
                            recurring_events += len(group)
                        else:
                            unsupported_events += 1
        finally:
            try:
                client.close()
            except Exception:  # noqa: BLE001 - provider errors may contain private data
                # Do not expose provider details or mask a prior failure.
                close_failed = True
    order = {id(item): index for index, item in enumerate(sort_items([hit.item for hit in hits]))}
    hits.sort(key=lambda hit: order[id(hit.item)])
    return SearchReport(tuple(hits), local_missing if source != "iCloud" else frozenset(),
                        unsupported_events, recurring_events, failed, omitted_calendars,
                        omitted_events, partial, close_failed, truncated_local, truncated_recurrences)
