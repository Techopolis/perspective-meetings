"""Calendar presentation dates, separate from ISO persistence and wire formats."""

import ctypes
import re
from datetime import date, datetime

FORMATS = {
    "windows": "Windows regional short date",
    "iso": "Year-month-day (YYYY-MM-DD)",
    "mdy": "Month/day/year (MM/DD/YYYY)",
    "dmy": "Day/month/year (DD/MM/YYYY)",
}
_PATTERNS = {"iso": "yyyy-MM-dd", "mdy": "MM/dd/yyyy", "dmy": "dd/MM/yyyy"}


def windows_short_date():
    """Return a supported Gregorian Windows short-date pattern, or None."""
    try:
        get = ctypes.windll.kernel32.GetLocaleInfoEx
        get.argtypes = [ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_int]
        get.restype = ctypes.c_int

        def info(kind):
            length = get(None, kind, None, 0)
            if not length:
                raise OSError("Windows regional date format unavailable")
            buffer = ctypes.create_unicode_buffer(length)
            if not get(None, kind, buffer, length):
                raise OSError("Windows regional date format unavailable")
            return buffer.value

        # Reject non-Gregorian calendars rather than misinterpreting their years.
        if info(0x1009) != "1":  # LOCALE_ICALENDARTYPE, CAL_GREGORIAN
            return None
        pattern = info(0x1F)  # LOCALE_SSHORTDATE
        _compile(pattern)
        return pattern
    except (AttributeError, OSError, ValueError):
        return None


def _compile(pattern):
    # Numeric Gregorian dates with a four-digit year are unambiguous. Other
    # Windows patterns (including two-digit years) require explicit fallback.
    parts = re.split(r"(yyyy|MM|M|dd|d)", pattern)
    tokens = [p for p in parts if p in ("yyyy", "MM", "M", "dd", "d")]
    if len(tokens) != 3 or {t[0] for t in tokens} != {"y", "M", "d"}:
        raise ValueError("Unsupported short date")
    if any(not parts[index] for index in range(2, len(parts) - 1, 2)):
        raise ValueError("Unsupported short date")
    regex = ""
    for part in parts:
        if part in tokens:
            name = {"y": "year", "M": "month", "d": "day"}[part[0]]
            width = r"\d{4}" if name == "year" else r"\d{1,2}"
            regex += f"(?P<{name}>{width})"
        else:
            if re.search(r"[A-Za-z0-9'\\]", part):
                raise ValueError("Unsupported short date")
            regex += re.escape(part)
    return re.compile(regex)


class DateFormat:
    def __init__(self, selection="windows"):
        if selection not in FORMATS:
            raise ValueError("Unrecognized calendar date format.")
        regional = windows_short_date() if selection == "windows" else None
        self.unavailable = selection == "windows" and regional is None
        self.pattern = regional or _PATTERNS.get(selection, _PATTERNS["iso"])
        self._regex = _compile(self.pattern)
        self.label = self.pattern.replace("yyyy", "YYYY").replace("dd", "DD").replace("d", "D")
        if self.unavailable:
            self.label += "; Windows regional format unavailable, using ISO"

    def format(self, value):
        if isinstance(value, datetime):
            value = value.date()
        return re.sub(
            r"yyyy|MM|M|dd|d",
            lambda m: {"yyyy": f"{value.year:04d}", "MM": f"{value.month:02d}",
                       "M": str(value.month), "dd": f"{value.day:02d}",
                       "d": str(value.day)}[m.group()],
            self.pattern,
        )

    def parse(self, text):
        text = text.strip()
        match = self._regex.fullmatch(text)
        try:
            if match:
                return date(**{key: int(value) for key, value in match.groupdict().items()})
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
                return date.fromisoformat(text)
        except ValueError:
            pass
        raise ValueError(f"Enter a valid date in {self.label} format.") from None

    def format_datetime(self, value, timespec="auto"):
        return self.format(value) + value.isoformat(" ", timespec=timespec)[10:]

    def parse_datetime(self, text):
        try:
            day, clock = text.strip().rsplit(" ", 1)
            if not re.fullmatch(r"\d{2}:\d{2}", clock):
                raise ValueError
            return datetime.combine(self.parse(day), datetime.strptime(clock, "%H:%M").time())
        except ValueError:
            raise ValueError(f"Enter a valid date and time as {self.label} HH:MM.") from None

    def display_iso(self, text):
        """Render only an ISO date prefix, preserving provider precision and offset."""
        match = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(.*)", text)
        if not match:
            raise ValueError("Invalid ISO date.")
        return self.format(date.fromisoformat(match[1])) + match[2]

    def input_iso(self, text):
        day, separator, suffix = text.strip().partition("T")
        return self.parse(day).isoformat() + (separator + suffix if separator else "")


def for_window(window):
    """Find preferences on the owning frame, without accessing contacts state."""
    while window is not None:
        preferences = getattr(window, "preferences", None)
        if preferences is not None:
            return DateFormat(preferences.date_format)
        window = window.GetParent()
    return DateFormat()
