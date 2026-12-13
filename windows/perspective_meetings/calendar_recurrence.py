"""Read-only recurring-event summaries and conservative bounded expansion."""

import calendar
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .calendar_sources import local_item
from .google_time_sync import _valid_offsets

MAX_RESULTS = 10000
MAX_WORK = 20000
MAX_LOCAL_SCAN = 100000


class UnsupportedRecurrence(ValueError):
    """A safe, non-provider error explaining why expansion was refused."""


@dataclass(frozen=True)
class RecurringRow:
    source: str
    title: str
    start: date | datetime | None
    end: date | datetime | None
    recurrence: str
    details: str


def validate_range(first, last):
    if not isinstance(first, date) or isinstance(first, datetime) or not isinstance(last, date) or isinstance(last, datetime):
        raise ValueError("Enter valid start and end dates.")
    if last < first:
        raise ValueError("The range end must not precede the start.")
    return first, last


def local_rows(events, mode, first=None, last=None):
    if mode not in ("Series", "Occurrences"):
        raise ValueError("Choose series or occurrences.")
    if mode == "Occurrences":
        validate_range(first, last)
    groups = {}
    for scanned, event in enumerate(events, 1):
        if scanned > MAX_LOCAL_SCAN:
            raise ValueError(f"More than {MAX_LOCAL_SCAN} local occurrences to inspect; narrow the range.")
        if event.get("series_id"):
            if event["series_id"] not in groups and len(groups) >= MAX_RESULTS:
                raise ValueError(f"More than {MAX_RESULTS} local series; narrow the selection.")
            groups.setdefault(event["series_id"], []).append(event)
    result = []
    for values in groups.values():
        values.sort(key=lambda event: event["occurrence_index"])
        if mode == "Series":
            representative = local_item(values[0])
            event = values[0]
            description = (f"{event['recurrence_frequency']}, every {event['recurrence_interval']}; "
                           f"{len(values)} remaining of {event['occurrence_count']}")
            details = ("The displayed start and end are for the first remaining occurrence by "
                       "series index, not the entire series. Individual occurrences may have "
                       "been edited or deleted. This view is read-only.")
            result.append(RecurringRow("Local", representative.title, representative.start,
                                       representative.end, description, details))
        else:
            for event in values:
                item = local_item(event)
                if first <= item.start.date() <= last:
                    description = (f"{event['recurrence_frequency']}; occurrence "
                                   f"{event['occurrence_index']} of {event['occurrence_count']}")
                    result.append(RecurringRow("Local", item.title, item.start, item.end,
                                               description, "Stored occurrence; this view is read-only."))
                    if len(result) > MAX_RESULTS:
                        raise ValueError(f"More than {MAX_RESULTS} local occurrences; narrow the range.")
        if len(result) > MAX_RESULTS:
            raise ValueError(f"More than {MAX_RESULTS} local series; narrow the selection.")
    return sort_rows(result)


def sort_rows(rows):
    def key(row):
        value = row.start
        if value is None:
            return (True, date.max, True, "", row.source, row.title.casefold())
        timed = isinstance(value, datetime)
        return (False, value.date() if timed else value, timed,
                value.time().isoformat() if timed else "", row.source, row.title.casefold())
    return sorted(rows, key=key)


def _component_title(component):
    return " ".join(str(component.get("summary", "")).split()) or "(No title)"


def _wall(naive, zone, embedded=None):
    offsets = _valid_offsets(naive, zone)
    if embedded is not None and offsets != _valid_offsets(naive, embedded):
        raise UnsupportedRecurrence("The embedded time zone differs from IANA rules.")
    if len(offsets) > 1:
        raise UnsupportedRecurrence("An occurrence has an ambiguous daylight-saving time.")
    return naive.replace(tzinfo=zone) if offsets else None


def _point(prop, zone, embedded):
    value = prop.dt
    if zone is None:
        if isinstance(value, datetime) or not isinstance(value, date) or prop.params.get("TZID"):
            raise UnsupportedRecurrence("All-day recurrence dates must all be dates.")
        return value
    if not isinstance(value, datetime):
        raise UnsupportedRecurrence("Timed recurrence dates must all be date-times.")
    tzid = prop.params.get("TZID")
    if tzid:
        if tzid != getattr(zone, "key", None):
            raise UnsupportedRecurrence("An occurrence uses a different time zone.")
        value = _wall(value.replace(tzinfo=None), zone, embedded)
        if value is None:
            raise UnsupportedRecurrence("An explicit event date does not exist in its time zone.")
        return value.astimezone(timezone.utc)
    if value.utcoffset() != timedelta(0) or not prop.to_ical().endswith(b"Z"):
        raise UnsupportedRecurrence("Floating or unsupported time-zone dates cannot be expanded.")
    instant = value.astimezone(timezone.utc)
    _check_instant(instant, zone, embedded)
    return instant


def _check_instant(value, zone, embedded):
    if embedded is not None and value.astimezone(zone).utcoffset() != value.astimezone(embedded).utcoffset():
        raise UnsupportedRecurrence("The embedded time zone differs from IANA rules.")


def _zone(component, parsed):
    prop = component["dtstart"]
    value = prop.dt
    if isinstance(value, date) and not isinstance(value, datetime):
        if prop.params.get("TZID"):
            raise UnsupportedRecurrence("All-day events cannot use a TZID.")
        return None, None
    if not isinstance(value, datetime):
        raise UnsupportedRecurrence("A valid start is required.")
    tzid = prop.params.get("TZID")
    if not tzid:
        if value.utcoffset() != timedelta(0) or not prop.to_ical().endswith(b"Z"):
            raise UnsupportedRecurrence("Floating or unsupported time-zone dates cannot be expanded.")
        return timezone.utc, None
    try:
        zone = ZoneInfo(str(tzid))
    except (ZoneInfoNotFoundError, ValueError):
        raise UnsupportedRecurrence("The IANA time zone is unavailable.") from None
    definitions = [item for item in parsed.walk("VTIMEZONE") if str(item.get("tzid")) == str(tzid)]
    if len(definitions) > 1:
        raise UnsupportedRecurrence("Multiple definitions exist for this time zone.")
    try:
        embedded = definitions[0].to_tz(lookup_tzid=False) if definitions else None
    except Exception:
        raise UnsupportedRecurrence("The embedded time zone cannot be verified.") from None
    return zone, embedded


def _date_values(component, key, zone, embedded):
    value = component.get(key)
    if value is None:
        return set()
    result, scanned = set(), 0
    for group in value if isinstance(value, list) else [value]:
        if not hasattr(group, "dts"):
            raise UnsupportedRecurrence(f"Unsupported {key.upper()} values.")
        for item in group.dts:
            scanned += 1
            if scanned > MAX_RESULTS:
                raise UnsupportedRecurrence(f"Too many {key.upper()} values to inspect.")
            result.add(_point(item, zone, embedded))
            if len(result) > MAX_RESULTS:
                raise UnsupportedRecurrence(f"Too many {key.upper()} values to inspect.")
    return result


def _rule(component, start, zone):
    if "exrule" in component:
        raise UnsupportedRecurrence("EXRULE is not supported.")
    rule = component.get("rrule")
    if rule is None and "rdate" in component:
        return "RDATE", 1, 1, None
    if not rule or not hasattr(rule, "keys") or set(rule) - {"FREQ", "INTERVAL", "COUNT", "UNTIL"}:
        raise UnsupportedRecurrence("This recurrence rule or its BY-pattern is unsupported.")
    frequency = rule.get("FREQ", [])
    intervals, counts, untils = rule.get("INTERVAL", [1]), rule.get("COUNT", []), rule.get("UNTIL", [])
    if (len(frequency) != 1 or len(intervals) != 1 or len(counts) > 1 or len(untils) > 1
            or (counts and untils)):
        raise UnsupportedRecurrence("The recurrence frequency, count or end is invalid.")
    frequency = str(frequency[0]).upper()
    interval = int(intervals[0])
    count = int(counts[0]) if counts else None
    until = untils[0] if untils else None
    if frequency not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY") or not 1 <= interval <= 10000:
        raise UnsupportedRecurrence("The recurrence frequency or interval is unsupported.")
    if count is not None and count < 1:
        raise UnsupportedRecurrence("The recurrence count is invalid.")
    if until is not None:
        if zone is None:
            if not isinstance(until, date) or isinstance(until, datetime):
                raise UnsupportedRecurrence("An all-day UNTIL must be a date.")
        else:
            if not isinstance(until, datetime) or until.utcoffset() != timedelta(0):
                raise UnsupportedRecurrence("A timed UNTIL must be UTC.")
            until = until.astimezone(timezone.utc)
        if until < start:
            raise UnsupportedRecurrence("The recurrence ends before it starts.")
    return frequency, interval, count, until


def _period_day(start_day, frequency, interval, index):
    if frequency in ("DAILY", "WEEKLY"):
        ordinal = start_day.toordinal() + index * interval * (7 if frequency == "WEEKLY" else 1)
        return date.fromordinal(ordinal) if ordinal <= date.max.toordinal() else None
    if frequency == "MONTHLY":
        month_index = (start_day.year - 1) * 12 + start_day.month - 1 + index * interval
        year, month = divmod(month_index, 12)
        year, month = year + 1, month + 1
    else:
        year, month = start_day.year + index * interval, start_day.month
    if year > 9999:
        return None
    if start_day.day > calendar.monthrange(year, month)[1]:
        return False  # RFC recurrence rules skip invalid month days.
    return date(year, month, start_day.day)


def _start_index(start_day, low, frequency, interval):
    low_day = date.fromordinal(max(1, low))
    if frequency in ("DAILY", "WEEKLY"):
        difference = low - start_day.toordinal()
        step = interval * (7 if frequency == "WEEKLY" else 1)
    elif frequency == "MONTHLY":
        difference = (low_day.year - start_day.year) * 12 + low_day.month - start_day.month
        step = interval
    else:
        difference, step = low_day.year - start_day.year, interval
    return max(0, difference // step - 1)


def _series(parsed, components):
    masters = [item for item in components if "recurrence-id" not in item]
    if len(masters) != 1:
        raise UnsupportedRecurrence("The resource must contain exactly one series master.")
    master = masters[0]
    uid = master.get("uid")
    if not uid or isinstance(uid, list):
        raise UnsupportedRecurrence("The series has no unambiguous UID.")
    if str(master.get("status", "")).upper() == "CANCELLED":
        raise UnsupportedRecurrence("Cancelled series are not expanded.")
    zone, embedded = _zone(master, parsed)
    start = _point(master["dtstart"], zone, embedded)
    end = _point(master["dtend"], zone, embedded)
    if end <= start:
        raise UnsupportedRecurrence("The event end must follow the start.")
    frequency, interval, count, until = _rule(master, start, zone)
    excluded = _date_values(master, "exdate", zone, embedded)
    included = _date_values(master, "rdate", zone, embedded)
    overrides = {}
    for item in components:
        if item is master:
            continue
        if str(item.get("uid", "")) != str(uid) or "recurrence-id" not in item:
            raise UnsupportedRecurrence("A recurrence override has an inconsistent UID.")
        prop = item["recurrence-id"]
        if prop.params.get("RANGE") or any(key in item for key in ("rrule", "rdate", "exdate", "exrule")):
            raise UnsupportedRecurrence("Range or nested recurrence overrides are unsupported.")
        key = _point(prop, zone, embedded)
        if key in overrides or key in excluded:
            raise UnsupportedRecurrence("An occurrence has conflicting exceptions.")
        if str(item.get("status", "")).upper() == "CANCELLED":
            overrides[key] = None
            if len(overrides) > MAX_RESULTS:
                raise UnsupportedRecurrence("Too many overrides to inspect.")
            continue
        changed_start = _point(item["dtstart"], zone, embedded)
        changed_end = _point(item["dtend"], zone, embedded)
        if changed_end <= changed_start:
            raise UnsupportedRecurrence("An override has an invalid end.")
        overrides[key] = (changed_start, changed_end,
                          _component_title(item) if "summary" in item else _component_title(master))
        if len(overrides) > MAX_RESULTS:
            raise UnsupportedRecurrence("Too many overrides to inspect.")
    if len(overrides) > MAX_RESULTS:
        raise UnsupportedRecurrence("Too many overrides to inspect.")
    return master, zone, embedded, start, end, frequency, interval, count, until, excluded, included, overrides


def ical_rows(data, calendar_name, mode, first=None, last=None, *, block_reason=None):
    """Return None for a non-recurring item, otherwise rows including unsupported items."""
    from icalendar import Calendar

    if mode not in ("Series", "Occurrences"):
        raise ValueError("Choose series or occurrences.")
    if mode == "Occurrences":
        validate_range(first, last)
    parsed = Calendar.from_ical(data)
    components = parsed.walk("VEVENT")
    recurring = [component for component in components
                 if any(key in component for key in ("rrule", "rdate", "exdate", "exrule", "recurrence-id"))]
    if not recurring:
        return None
    component = next((item for item in components if "recurrence-id" not in item), recurring[0])
    title = _component_title(component)
    calendar_name = " ".join(str(calendar_name).split()) or "(Unnamed calendar)"
    try:
        if block_reason:
            raise UnsupportedRecurrence(block_reason)
        (component, zone, embedded, start, end, frequency, interval, count, until,
         excluded, included, overrides) = _series(parsed, components)
        ending = f"{count} occurrences" if count is not None else (f"until {until}" if until else "no end")
        description = f"{frequency.title()}, every {interval}; {ending}"
        if excluded or included or overrides:
            description += (f"; {len(excluded)} exclusions, {len(included)} extra dates, "
                            f"{len(overrides)} overrides")
        detail = f"iCloud calendar: {calendar_name}. This view is read-only."
        if mode == "Series":
            if isinstance(start, datetime):
                start = start.astimezone()
                end = end.astimezone()
            return [RecurringRow("iCloud", title, start, end, description,
                                 detail + " Start and end describe the first occurrence. "
                                 "Override matching is checked when occurrences are loaded.")]
        day_start = start.astimezone(zone).date() if zone else start
        low = max(1, first.toordinal() - 3)
        high = min(date.max.toordinal(), last.toordinal() + 3)
        for key in overrides:
            original_day = key.astimezone(zone).date() if zone else key
            low, high = min(low, original_day.toordinal()), max(high, original_day.toordinal())
        index = 0 if count is not None else _start_index(day_start, low, frequency, interval)
        if frequency == "RDATE":
            index = 0
        candidates = set(included)
        candidates.add(start)
        if len(candidates) > MAX_RESULTS:
            raise UnsupportedRecurrence("The occurrence limit was reached; narrow the range.")
        checked = generated = 0
        while frequency != "RDATE":
            checked += 1
            if checked > MAX_WORK:
                raise UnsupportedRecurrence("The expansion work limit was reached; narrow the range.")
            day = _period_day(day_start, frequency, interval, index)
            index += 1
            if day is None:
                break
            if day is False:
                continue
            if day.toordinal() > high:
                break
            if zone:
                wall_time = start.astimezone(zone).replace(tzinfo=None).time()
                moment = _wall(datetime.combine(day, wall_time), zone, embedded)
                if moment is None:  # RFC 5545 excludes nonexistent local times.
                    continue
                moment = moment.astimezone(timezone.utc)
            else:
                moment = day
            if until is not None and moment > until:
                break
            generated += 1
            if count is not None and generated > count:
                break
            if day.toordinal() >= low or moment in overrides:
                candidates.add(moment)
                if len(candidates) > MAX_RESULTS:
                    raise UnsupportedRecurrence("The occurrence limit was reached; narrow the range.")
        if not set(overrides).issubset(candidates):
            raise UnsupportedRecurrence("An override could not be matched to the recurrence.")
        rows = []
        for current_start in candidates - excluded:
            override = overrides.get(current_start, "missing")
            if override is None:
                continue
            if override != "missing":
                actual_start, actual_end, actual_title = override
            else:
                actual_start, actual_end, actual_title = current_start, current_start + (end - start), title
            if isinstance(actual_start, datetime):
                if not max(1, first.toordinal() - 3) <= actual_start.date().toordinal() <= min(
                    date.max.toordinal(), last.toordinal() + 3
                ):
                    continue
                _check_instant(actual_start, zone, embedded)
                _check_instant(actual_end, zone, embedded)
                actual_start = actual_start.astimezone()
                actual_end = actual_end.astimezone()
                day = actual_start.date()
            else:
                day = actual_start
            if first <= day <= last:
                rows.append(RecurringRow("iCloud", actual_title, actual_start, actual_end,
                                         description, detail))
        return sort_rows(rows)
    except UnsupportedRecurrence as exc:
        return [RecurringRow("iCloud", title, None, None, f"Unsupported: {exc}",
                             f"iCloud calendar: {calendar_name}. {exc} Open Apple Calendar. "
                             "No occurrences were expanded. This view is read-only.")]
    except (OverflowError, ValueError, TypeError, KeyError, AttributeError, OSError):
        return [RecurringRow("iCloud", title, None, None, "Unsupported: invalid recurrence dates.",
                             f"iCloud calendar: {calendar_name}. No occurrences were expanded. "
                             "Open Apple Calendar. This view is read-only.")]
