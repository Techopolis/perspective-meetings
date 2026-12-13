"""Export an explicit meeting event as an iCalendar file."""

import os
import re
from datetime import datetime, timezone
from urllib.parse import quote
from uuid import uuid4

from .library import validate_url


def _text(value):
    return (value.replace("\\", "\\\\").replace("\r\n", "\n").replace("\r", "\n")
            .replace("\n", "\\n").replace(";", "\\;").replace(",", "\\,"))


def _fold(line):
    """Fold content lines on UTF-8 character boundaries at 75 octets."""
    lines, current, size = [], bytearray(), 0
    for character in line:
        encoded = character.encode("utf-8")
        if size + len(encoded) > 75:
            lines.append(bytes(current))
            current, size = bytearray(b" "), 1
        current.extend(encoded)
        size += len(encoded)
    lines.append(bytes(current))
    return b"\r\n".join(lines)


def calendar_event(title, link, start, end, *, now=None, uid=None):
    """Create one UTC event without attendees, alarms, or invitation delivery."""
    if not isinstance(title, str) or not title.strip():
        raise ValueError("Enter an event title.")
    if any((ord(char) < 32 and char not in "\r\n\t") or ord(char) == 127 for char in title):
        raise ValueError("The event title contains unsupported control characters.")
    if not validate_url(link):
        raise ValueError("The saved meeting link is invalid.")
    if not isinstance(start, datetime) or not isinstance(end, datetime):
        raise ValueError("Enter valid event start and end times.")
    if start.utcoffset() is None or end.utcoffset() is None:
        raise ValueError("Event times must include a time zone.")
    start, end = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    if end <= start:
        raise ValueError("The end must be later than the start.")
    now = datetime.now(timezone.utc) if now is None else now
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("The creation time must include a time zone.")
    identifier = str(uuid4()) if uid is None else str(uid)
    if not identifier or any(ord(char) < 33 or ord(char) > 126 for char in identifier):
        raise ValueError("The event identifier is invalid.")
    def timestamp(value):
        value = value.astimezone(timezone.utc)
        return (f"{value.year:04}{value.month:02}{value.day:02}T"
                f"{value.hour:02}{value.minute:02}{value.second:02}Z")
    uri = quote(re.sub(r"%(?![0-9A-Fa-f]{2})", "%25", link.strip()),
                safe=":/?#[]@!$&'()*+,;=%")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Perspective Meetings//Calendar Export//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{identifier}@perspective-meetings",
        f"DTSTAMP:{timestamp(now)}",
        f"DTSTART:{timestamp(start)}",
        f"DTEND:{timestamp(end)}",
        f"SUMMARY:{_text(title.strip())}",
        f"URL:{uri}",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return b"\r\n".join(_fold(line) for line in lines) + b"\r\n"


def write_new_event(path, content):
    """Write a new file without replacing an existing file."""
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
    except (OSError, ValueError):
        os.unlink(path)
        raise
