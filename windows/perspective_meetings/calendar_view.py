"""Calendar-only view preferences and deterministic agenda sorting."""

import json
import os
import tempfile
from datetime import datetime, time
from pathlib import Path

from .calendar_sources import sort_items

COLUMNS = {
    "source": "Source",
    "start": "Start",
    "end": "End",
    "title": "Title",
    "recurrence": "Recurrence",
}


def defaults():
    return {"order": list(COLUMNS), "visible": list(COLUMNS),
            "sort": "start", "descending": False}


def validate(value):
    if not isinstance(value, dict) or set(value) != {"order", "visible", "sort", "descending"}:
        raise ValueError("Invalid calendar view settings.")
    order, visible = value["order"], value["visible"]
    if (not isinstance(order, list) or not all(isinstance(key, str) for key in order)
            or len(order) != len(COLUMNS) or set(order) != set(COLUMNS)
            or not isinstance(visible, list) or not visible
            or not all(isinstance(key, str) for key in visible)
            or len(set(visible)) != len(visible)
            or visible != [key for key in order if key in visible]
            or value["sort"] not in visible or type(value["descending"]) is not bool):
        raise ValueError("Invalid calendar view settings.")
    return {"order": order.copy(), "visible": visible.copy(), "sort": value["sort"],
            "descending": value["descending"]}


def read_preferences(data_dir):
    if data_dir is None:
        return defaults(), "Calendar view settings are session-only: app data is unavailable."
    path = Path(data_dir) / "calendar-view.json"
    try:
        with path.open("rb") as stream:
            data = stream.read(16385)
        if len(data) > 16384:
            raise ValueError("Settings file is too large.")
        return validate(json.loads(data)), "Calendar view settings loaded."
    except FileNotFoundError:
        return defaults(), "Calendar view settings will be saved in app data."
    except (OSError, ValueError, UnicodeError, TypeError):
        return defaults(), "Could not read calendar view settings; defaults are in use."


def write_preferences(data_dir, preferences):
    if data_dir is None:
        return False
    data = validate(preferences)
    path = Path(data_dir) / "calendar-view.json"
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                         delete=False) as stream:
            temporary = stream.name
            json.dump(data, stream)
        os.replace(temporary, path)
        return True
    except OSError:
        return False
    finally:
        if temporary:
            try:
                os.unlink(temporary)
            except OSError:
                pass


def recurrence_text(item):
    if item.source == "Local":
        raw = item.raw
        if raw.get("series_id"):
            return (f"{raw['recurrence_frequency']}: occurrence "
                    f"{raw['occurrence_index']} of {raw['occurrence_count']}")
        return "Does not repeat"
    return "Not shown"


def _time_key(value):
    timed = isinstance(value, datetime)
    return (value.date() if timed else value, timed, value.time() if timed else time.min)


def sort_agenda(items, column, descending=False):
    if column not in COLUMNS or type(descending) is not bool:
        raise ValueError("Choose a supported sort column and direction.")
    def key(item):
        if column in ("start", "end"):
            return _time_key(getattr(item, column))
        if column == "source":
            return item.source.casefold()
        if column == "title":
            return item.title.casefold()
        return recurrence_text(item).casefold()

    # Stable ties remain chronological, including when the primary sort is descending.
    return sorted(sort_items(items), key=key, reverse=descending)
