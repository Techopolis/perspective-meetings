"""iCloud calendar primitives; credentials and event contents must never be logged."""

from datetime import date, datetime, timedelta, timezone
import logging
import re
from urllib.parse import urljoin, urlparse
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .google_time_sync import _valid_offsets
from .library import validate_url

ENDPOINT = "https://caldav.icloud.com/"


class ICloudError(Exception):
    """A message safe to display without exposing provider responses."""


class ICloudConflict(ICloudError):
    """An event changed after it was displayed."""

    def __init__(self, message, current=None):
        super().__init__(message)
        self.current = current


def event_times(start_text, end_text, zone_name, repeat, interval, count):
    try:
        zone = ZoneInfo(zone_name)
        start = datetime.strptime(start_text, "%Y-%m-%d %H:%M")
        end = datetime.strptime(end_text, "%Y-%m-%d %H:%M")
        if (start.strftime("%Y-%m-%d %H:%M") != start_text
                or end.strftime("%Y-%m-%d %H:%M") != end_text):
            raise ValueError
        if repeat not in ("None", "Daily", "Weekly"):
            raise ValueError
        interval, count = int(interval), int(count)
        if not 1 <= interval <= 30 or not 1 <= count <= 366:
            raise ValueError
        if repeat == "None":
            count = 1
        elif count < 2:
            raise ValueError
        if end <= start:
            raise ValueError
        step = timedelta(days=interval * (7 if repeat == "Weekly" else 1))
        for index in range(count):
            current_start, current_end = start + index * step, end + index * step
            for value in (current_start, current_end):
                if len(_valid_offsets(value, zone)) != 1:
                    raise ICloudError(
                        "A date in this series is ambiguous or does not exist in that time zone."
                    )
            if (current_end.replace(tzinfo=zone).astimezone(timezone.utc)
                    <= current_start.replace(tzinfo=zone).astimezone(timezone.utc)):
                raise ICloudError("Every occurrence must end after it starts.")
        return start.replace(tzinfo=zone), end.replace(tzinfo=zone), interval, count
    except (ValueError, TypeError, ZoneInfoNotFoundError, OverflowError):
        raise ICloudError(
            "Enter valid dates, times and an IANA time zone; the end must follow the start. "
            "Repeat intervals must be 1–30 and occurrences 1–366."
        ) from None


def create_ical(title, start_text, end_text, zone_name, repeat, interval, count, *,
                participants=(), meeting_url="", organizer=None, send_invitations=False):
    from icalendar import Calendar, Event, Timezone, vCalAddress, vText

    title = title.strip()
    if not title:
        raise ICloudError("Enter an event title.")
    if meeting_url and not validate_url(meeting_url):
        raise ICloudError("Enter a valid meeting link or leave it blank.")
    people = _validate_participants(participants)
    if send_invitations and (not people or not organizer):
        raise ICloudError("Invitations require selected contacts and a supported organizer address.")
    if organizer and not send_invitations:
        raise ICloudError("An organizer is only used when sending invitations.")
    start, end, interval, count = event_times(
        start_text, end_text, zone_name, repeat, interval, count
    )
    calendar = Calendar()
    calendar.add("prodid", "-//Perspective Meetings//Calendar//EN")
    calendar.add("version", "2.0")
    if zone_name != "UTC":
        step_days = interval * (7 if repeat == "Weekly" else 1) * (count - 1)
        first = date(max(1, start.year - 1), 1, 1)
        last_occurrence = end + timedelta(days=step_days)
        last = date(min(9999, last_occurrence.year + 1), 12, 31)
        calendar.add_component(Timezone.from_tzinfo(start.tzinfo, first_date=first, last_date=last))
    event = Event()
    event.add("uid", str(uuid4()))
    event.add("dtstamp", datetime.now(timezone.utc))
    event.add("summary", title)
    event.add("dtstart", start)
    event.add("dtend", end)
    if meeting_url:
        event.add("url", meeting_url.strip())
    if send_invitations:
        event.add("organizer", vCalAddress(organizer))
        for name, address in people:
            attendee = vCalAddress("mailto:" + address)
            attendee.params["CN"] = vText(name)
            attendee.params["RSVP"] = "TRUE"
            attendee.params["PARTSTAT"] = "NEEDS-ACTION"
            event.add("attendee", attendee)
    elif people:
        event.add("description", "Participants (not invited):\n" +
                  "\n".join(f"{name} <{address}>" for name, address in people))
    if repeat != "None":
        event.add("rrule", {"freq": "DAILY" if repeat == "Daily" else "WEEKLY",
                            "interval": interval, "count": count})
    calendar.add_component(event)
    return calendar.to_ical().decode("utf-8")


def _validate_participants(participants):
    if len(participants) > 100:
        raise ICloudError("Select no more than 100 contacts.")
    result, seen = [], set()
    for participant in participants:
        if (not isinstance(participant, (tuple, list)) or len(participant) != 2
                or not all(isinstance(value, str) for value in participant)):
            raise ICloudError("A selected contact is invalid.")
        name, address = (value.strip() for value in participant)
        if (not name or any(ord(char) < 32 or ord(char) == 127 for char in name)
                or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", address)):
            raise ICloudError("A selected contact needs a name and a valid email address.")
        if address.casefold() not in seen:
            result.append((name, address))
            seen.add(address.casefold())
    return tuple(result)


def create_meeting_event(calendar, principal, values, participants, meeting_url, *,
                         send_invitations=False, confirmed_invitations=False):
    organizer = None
    if send_invitations:
        if not confirmed_invitations:
            raise ICloudError("Confirm sending invitations separately before creating the event.")
        if not participants:
            raise ICloudError("Select at least one contact before sending invitations.")
        response = calendar.client.request(str(calendar.url), "OPTIONS")
        capabilities = response.headers.get("DAV", "")
        if response.status not in (200, 204) or "calendar-auto-schedule" not in {
            part.strip().lower() for part in capabilities.split(",")
        }:
            raise ICloudError("iCloud did not confirm automatic invitation support. "
                              "No event was created or invitations sent.")
        addresses = principal.calendar_user_address_set()
        organizer = next((address for address in addresses
                          if isinstance(address, str) and address.lower().startswith("mailto:")), None)
        if not organizer:
            raise ICloudError("iCloud did not provide an organizer email. "
                              "No event was created or invitations sent.")
        _validate_participants((("Organizer", organizer[7:]),))
    ical = create_ical(*values, participants=participants, meeting_url=meeting_url,
                       organizer=organizer, send_invitations=send_invitations)
    if send_invitations:
        from icalendar import Calendar
        from . import icloud_contacts

        uid = str(Calendar.from_ical(ical).walk("VEVENT")[0]["uid"])
        url = urljoin(str(calendar.url).rstrip("/") + "/", uid + ".ics")
        try:
            status, _, _, _ = icloud_contacts._request(
                calendar.client, url, "PUT", ical.encode("utf-8"),
                {"Content-Type": "text/calendar; charset=utf-8", "If-None-Match": "*"},
            )
        except icloud_contacts.ContactsError:
            raise ICloudError("The event or invitations may have been sent. Check Apple Calendar "
                              "before retrying.") from None
        if status not in (200, 201, 204):
            raise ICloudError(f"iCloud returned HTTP {status}. The event or invitations may have "
                              "been sent. Check Apple Calendar before retrying.")
        return None
    return add_event(calendar, ical)


def _strong_etag(event):
    etag = event.etag
    if not isinstance(etag, str) or not re.fullmatch(r'"[\x21\x23-\x7e\x80-\xff]*"', etag):
        raise ICloudError("The server did not provide a strong event version; changes are blocked.")
    return etag


def _apple_url(value):
    parts = urlparse(str(value))
    host = (parts.hostname or "").lower()
    if (parts.scheme != "https" or not (host == "icloud.com" or host.endswith(".icloud.com"))
            or parts.username or parts.password or parts.port not in (None, 443)):
        raise ICloudError("iCloud returned an unsupported calendar address.")


def create_client(email, password):
    if not email.strip() or not password:
        raise ICloudError("Enter your Apple Account email and app-specific password.")
    try:
        import caldav
        from caldav.lib import error as caldav_error
        client_class = caldav.DAVClient
    except ImportError:
        raise ICloudError("iCloud support is missing. Install the iCloud optional dependencies.") from None
    # CalDAV's debug and communication-dump modes can include private event data.
    for name in ("caldav", "caldav.response", "caldav.discovery", "caldav.lib.vcal"):
        logging.getLogger(name).disabled = True
    caldav_error.debug_dump_communication = False

    class AppleClient(client_class):
        @staticmethod
        def _follows_redirects(method):
            return False

        def _sync_request(self, url, method="GET", body="", headers=None, redirects=0):
            _apple_url(url)
            return super()._sync_request(url, method, body, headers, redirects)

        def _redirect_target(self, method, url_obj, status_code, headers):
            if status_code not in (301, 302, 307, 308) or not headers.get("Location"):
                return None
            from caldav.lib.url import URL

            target = urljoin(str(url_obj), headers["Location"])
            _apple_url(target)
            return URL.objectify(target)

    return AppleClient(url=ENDPOINT, username=email.strip(), password=password,
                       timeout=20, require_tls=True, rate_limit_handle=False)


def connect(email, password):
    client = create_client(email, password)
    try:
        principal = client.principal()
        calendars = principal.calendars()
        for calendar in calendars:
            _apple_url(calendar.url)
        return client, principal, calendars
    except Exception:
        client.close()
        raise ICloudError("Could not connect to iCloud. Check the account, app-specific password, "
                          "connection and Apple service availability.") from None


def create_calendar(principal, name):
    name = name.strip()
    if not name:
        raise ICloudError("Enter a calendar name.")
    calendar = principal.make_calendar(name=name, cal_id=str(uuid4()))
    _apple_url(calendar.url)
    return calendar


def list_events(calendar):
    events = calendar.events()
    for event in events:
        _apple_url(event.url)
    return events


def event_summary(event):
    component = event.component
    summary = str(component.get("summary", "(Untitled)"))
    start = component.decoded("dtstart")
    end = component.decoded("dtend")
    return f"{start} to {end} — {summary}"


def add_event(calendar, ical):
    return calendar.add_event(ical, no_overwrite=True)


def load_event(event):
    event.load(multiget_fallback=False)
    from icalendar import Calendar

    parsed = Calendar.from_ical(event.data)
    components = parsed.walk("VEVENT")
    if len(components) != 1:
        raise ICloudError("This event has recurrence exceptions; edit it in Apple Calendar.")
    item = components[0]
    if (item.get("recurrence-id") or any(
        item.get(key) for key in ("exdate", "rdate", "attendee", "organizer")
    )):
        raise ICloudError("This event has unsupported recurrence or attendees; "
                          "edit it in Apple Calendar.")
    start, end = item.decoded("dtstart"), item.decoded("dtend")
    if (not isinstance(start, datetime) or not isinstance(end, datetime)
            or start.tzinfo is None or end.tzinfo is None
            or start.second or end.second or start.microsecond or end.microsecond):
        raise ICloudError("Only timed events with a time zone and minute precision can be edited.")
    zone = item["dtstart"].params.get("TZID", "UTC" if start.utcoffset() == timedelta(0) else "")
    end_zone = item["dtend"].params.get("TZID", "UTC" if end.utcoffset() == timedelta(0) else "")
    if not zone or zone != end_zone:
        raise ICloudError("This event uses unsupported time zones; edit it in Apple Calendar.")
    rule = item.get("rrule")
    repeat, interval, count = "None", 1, 1
    if rule:
        if set(rule) - {"FREQ", "INTERVAL", "COUNT"}:
            raise ICloudError("This recurrence pattern is not supported for editing.")
        freq, intervals, counts = rule.get("FREQ", []), rule.get("INTERVAL", [1]), rule.get("COUNT", [])
        if len(freq) != 1 or len(intervals) != 1 or len(counts) != 1:
            raise ICloudError("This recurrence pattern is not supported for editing.")
        repeat = {"DAILY": "Daily", "WEEKLY": "Weekly"}.get(str(freq[0]).upper())
        if repeat is None:
            raise ICloudError("This recurrence pattern is not supported for editing.")
        interval, count = int(intervals[0]), int(counts[0])
    start_text, end_text = start.strftime("%Y-%m-%d %H:%M"), end.strftime("%Y-%m-%d %H:%M")
    event_times(start_text, end_text, zone, repeat, interval, count)
    return {
        "title": str(item.get("summary", "")), "start": start_text, "end": end_text,
        "zone": zone, "repeat": repeat, "interval": str(interval), "count": str(count),
        "version": _strong_etag(event),
    }


def update_event(event, version, ical):
    from icalendar import Calendar
    from caldav.lib.error import ETagMismatchError, NotFoundError

    if _strong_etag(event) != version:
        raise ICloudConflict("The event changed. Refresh and review it again.")
    old = Calendar.from_ical(event.data)
    new = Calendar.from_ical(ical)
    old_events = old.walk("VEVENT")
    if (len(old_events) != 1 or old_events[0].get("recurrence-id")
            or any(old_events[0].get(key) for key in ("exdate", "rdate", "attendee", "organizer"))):
        raise ICloudError("This event has exceptions, attendees or other unsupported recurrence; "
                          "edit it in Apple Calendar instead.")
    target, replacement = old_events[0], new.walk("VEVENT")[0]
    existing_zones = {str(item.get("tzid")) for item in old.walk("VTIMEZONE")}
    for zone in new.walk("VTIMEZONE"):
        if str(zone.get("tzid")) not in existing_zones:
            old.add_component(zone)
    for key in ("summary", "dtstart", "dtend", "rrule"):
        if key in target:
            del target[key]
        if key in replacement:
            target[key] = replacement[key]
    previous_data = event.data
    event.data = old.to_ical().decode("utf-8")
    try:
        event.save(no_create=True, precondition="etag")
    except ETagMismatchError:
        raise ICloudConflict("The event changed on iCloud.", load_event(event)) from None
    except NotFoundError:
        raise ICloudConflict("The event no longer exists on iCloud.") from None
    except Exception:
        event.data = previous_data
        raise


def delete_event(event, version):
    from caldav.lib.error import ETagMismatchError, NotFoundError

    if _strong_etag(event) != version:
        raise ICloudConflict("The event changed. Refresh and review it again.")
    try:
        event.delete(if_match=version)
    except ETagMismatchError:
        raise ICloudConflict("The event changed on iCloud.", load_event(event)) from None
    except NotFoundError:
        raise ICloudConflict("The event no longer exists on iCloud.") from None
