"""Version 1 JSON transfer. Links in these files are private and unencrypted."""

import json
import os
import re
from collections import defaultdict, deque
from uuid import UUID

from .library import _key, validate_url

_LIMIT = 10_000_000
_UUID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\Z"
)


def _invalid():
    raise ValueError("The meeting file contains invalid data.")


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _invalid()
        result[key] = value
    return result


def _id(value):
    if not isinstance(value, str) or not _UUID.fullmatch(value):
        _invalid()
    return str(UUID(value))


def _reference(value):
    return None if value is None else _id(value)


def _text(value):
    if not isinstance(value, str) or not value.strip():
        _invalid()
    try:
        value.encode("utf-8")
    except UnicodeError:
        _invalid()
    return value


def _validated(data):
    if not isinstance(data, dict) or type(data.get("version")) is not int:
        _invalid()
    if data["version"] != 1:
        raise ValueError("This meeting file version is not supported.")
    if not isinstance(data.get("folders"), list) or not isinstance(data.get("meetings"), list):
        _invalid()

    folders = []
    folder_ids = set()
    for item in data["folders"]:
        if not isinstance(item, dict):
            _invalid()
        folder_id = _id(item.get("id"))
        name = _text(item.get("name")).strip()
        if folder_id in folder_ids or not _key(name):
            _invalid()
        folder_ids.add(folder_id)
        folders.append({"id": folder_id, "name": name,
                        "parentID": _reference(item.get("parentID"))})

    children = defaultdict(list)
    for folder in folders:
        parent = folder["parentID"]
        if parent is not None and parent not in folder_ids:
            _invalid()
        children[parent].append(folder)
    ordered = []
    pending = deque(children[None])
    while pending:
        folder = pending.popleft()
        ordered.append(folder)
        pending.extend(children[folder["id"]])
    if len(ordered) != len(folders):
        _invalid()

    meetings = []
    meeting_ids = set()
    for item in data["meetings"]:
        if not isinstance(item, dict):
            _invalid()
        meeting_id = _id(item.get("id"))
        name = _text(item.get("name")).strip()
        link = _text(item.get("link"))
        folder_id = _reference(item.get("folderID"))
        if (meeting_id in meeting_ids or
                (folder_id is not None and folder_id not in folder_ids) or
                not validate_url(link)):
            _invalid()
        meeting_ids.add(meeting_id)
        meetings.append({"id": meeting_id, "name": name, "link": link,
                         "folderID": folder_id})
    return {"version": 1, "folders": ordered, "meetings": meetings}


def prepare_import(path):
    """Read and validate a transfer file before displaying its import preview."""
    try:
        with open(path, "rb") as source:
            content = source.read(_LIMIT + 1)
    except OSError:
        raise OSError("Cannot read the meeting file.") from None
    except (TypeError, ValueError):
        raise ValueError("Invalid meeting file path.") from None
    if len(content) > _LIMIT:
        raise ValueError("Meeting files must be 10 MB or smaller.")
    try:
        data = json.loads(content.decode("utf-8-sig"), object_pairs_hook=_object,
                          parse_constant=lambda _value: _invalid())
    except (ValueError, UnicodeError, RecursionError, OverflowError):
        raise ValueError("The meeting file is not valid UTF-8 JSON.") from None
    try:
        archive = _validated(data)
    except (UnicodeError, RecursionError, OverflowError):
        raise ValueError("The meeting file contains invalid data.") from None
    return archive


def preview_import(library, archive):
    """Count additions without modifying the library."""
    try:
        return library._merge_transfer(archive["folders"], archive["meetings"], preview=True)
    except ValueError:
        raise ValueError("The meeting file could not be previewed.") from None


def import_archive(library, archive):
    """Import a previously validated archive, keeping existing meeting IDs."""
    try:
        return library._merge_transfer(archive["folders"], archive["meetings"])
    except ValueError:
        raise ValueError("The meeting file could not be imported.") from None


def import_file(library, path):
    """Import an archive; return integer folders_added, meetings_added, meetings_skipped."""
    return import_archive(library, prepare_import(path))


def export_file(library, path, meeting_ids=None):
    """Export all or selected active meetings and their folders to a new file."""
    folders, meetings = library._transfer_snapshot()
    if meeting_ids is not None:
        if not isinstance(meeting_ids, (list, tuple, set)) or not meeting_ids:
            raise ValueError("Select at least one meeting to export.")
        if any(not isinstance(item, str) for item in meeting_ids):
            raise ValueError("The selected meeting IDs are invalid.")
        requested = set(meeting_ids)
        meetings = [row for row in meetings if row["id"] in requested]
        if {row["id"] for row in meetings} != requested:
            raise ValueError("A selected meeting is missing or in Trash.")
        by_id = {row["id"]: row for row in folders}
        needed = set()
        for meeting in meetings:
            folder_id = meeting["folder_id"]
            visited = set()
            while folder_id is not None:
                if folder_id in visited or folder_id not in by_id:
                    raise ValueError("The folder hierarchy is invalid.")
                visited.add(folder_id)
                needed.add(folder_id)
                folder_id = by_id[folder_id]["parent_id"]
        folders = [row for row in folders if row["id"] in needed]
    try:
        archive = _validated({
            "version": 1,
            "folders": [{"id": row["id"], "name": row["name"],
                         "parentID": row["parent_id"]} for row in folders],
            "meetings": [{"id": row["id"], "name": row["name"], "link": row["url"],
                          "folderID": row["folder_id"]} for row in meetings],
        })
        content = (json.dumps(archive, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    except (ValueError, UnicodeError, RecursionError, OverflowError):
        raise ValueError(
            "The meeting library cannot be exported. Check its links, IDs, and folder structure."
        ) from None
    if len(content) > _LIMIT:
        raise ValueError("Meeting files must be 10 MB or smaller.")

    created = False
    fd = None
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY
                     | getattr(os, "O_BINARY", 0), 0o600)
        created = True
        target = os.fdopen(fd, "wb")
        fd = None
        with target:
            target.write(content)
    except (OSError, TypeError, ValueError) as error:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if created:
            try:
                os.unlink(path)
            except OSError:
                raise OSError(
                    "Could not write the export or remove the incomplete file. Remove it before retrying."
                ) from None
        if isinstance(error, OSError):
            raise OSError("Cannot create the meeting file.") from None
        raise ValueError("Invalid meeting file path.") from None
