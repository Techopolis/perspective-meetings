"""Local meeting library. Backup files contain private, unencrypted links."""

import os
import sqlite3
import unicodedata
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

_APPLICATION_ID = 0x504D4C42
_SCHEMA_VERSION = 1
_HOST_SCHEMES = {"http", "https", "zoommtg", "zoomus", "msteams", "webex", "wbx"}
_DESTINATION_SCHEMES = {"facetime", "facetime-audio"}


def _key(value):
    value = unicodedata.normalize("NFD", value.casefold())
    return " ".join("".join(c for c in value if not unicodedata.combining(c)).split())


def validate_url(url):
    """Return whether a link has an allowed scheme and required destination."""
    if not isinstance(url, str):
        return False
    text = url.strip()
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        return False
    try:
        parts = urlsplit(text)
        scheme = parts.scheme.lower()
        # Accessing these properties also detects malformed hosts and ports.
        host, _port = parts.hostname, parts.port
        if host and any(c.isspace() for c in host):
            return False
        if scheme in _HOST_SCHEMES:
            return bool(host)
        if scheme in _DESTINATION_SCHEMES:
            return bool(host or parts.path)
    except ValueError:
        return False
    return False


def _storage_errors(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except sqlite3.Error as exc:
            raise ValueError("The meeting library could not be accessed or saved.") from exc
    return wrapped


class Library:
    """SQLite-backed library; changes are committed before each method returns."""

    @_storage_errors
    def __init__(self, path):
        self._db = sqlite3.connect(path)
        self._db.row_factory = sqlite3.Row
        try:
            self._db.execute("PRAGMA foreign_keys = ON")
            self._initialize()
        except Exception:
            self._db.close()
            raise

    def _initialize(self):
        with self._write():
            version = self._db.execute("PRAGMA user_version").fetchone()[0]
            app_id = self._db.execute("PRAGMA application_id").fetchone()[0]
            objects = self._db.execute(
                "SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
            ).fetchall()
            if version == 0 and app_id == 0 and not objects:
                self._db.execute(
                    """CREATE TABLE folders (
                        id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL,
                        parent_id TEXT REFERENCES folders(id) DEFERRABLE INITIALLY DEFERRED
                    )"""
                )
                self._db.execute(
                    "CREATE UNIQUE INDEX folder_siblings ON folders"
                    "(COALESCE(parent_id, ''), name_key)"
                )
                self._db.execute(
                    """CREATE TABLE meetings (
                        id TEXT PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL,
                        folder_id TEXT REFERENCES folders(id) DEFERRABLE INITIALLY DEFERRED,
                        deleted INTEGER NOT NULL DEFAULT 0 CHECK (deleted IN (0, 1))
                    )"""
                )
                self._db.execute(f"PRAGMA application_id = {_APPLICATION_ID}")
                self._db.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
            elif version != _SCHEMA_VERSION or app_id != _APPLICATION_ID:
                raise ValueError("This library has an unsupported database schema.")
            else:
                # Check that required columns exist before accepting the store.
                self._db.execute("SELECT id, name, name_key, parent_id FROM folders LIMIT 0")
                self._db.execute("SELECT id, name, url, folder_id, deleted FROM meetings LIMIT 0")

    @contextmanager
    def _write(self):
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._db.commit()
        except BaseException:
            self._db.rollback()
            raise

    @staticmethod
    def _name(name, kind):
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"Enter a {kind} name.")
        return name.strip()

    def _folder_exists(self, folder_id):
        if folder_id is not None and not self._db.execute(
            "SELECT 1 FROM folders WHERE id = ?", (folder_id,)
        ).fetchone():
            raise ValueError("The selected folder no longer exists.")

    @staticmethod
    def _meeting(row):
        record = dict(row)
        record["deleted"] = bool(record["deleted"])
        return record

    @_storage_errors
    def close(self):
        self._db.close()

    @_storage_errors
    def list_meetings(self, include_deleted=False):
        where = "" if include_deleted else " WHERE deleted = 0"
        rows = self._db.execute(
            "SELECT id, name, url, folder_id, deleted FROM meetings" + where
            + " ORDER BY name COLLATE NOCASE, id"
        )
        return [self._meeting(row) for row in rows]

    @_storage_errors
    def list_folders(self):
        return [dict(row) for row in self._db.execute(
            "SELECT id, name, parent_id FROM folders ORDER BY name COLLATE NOCASE, id"
        )]

    @_storage_errors
    def add_meeting(self, name, url, folder_id=None):
        name = self._name(name, "meeting")
        if not validate_url(url):
            raise ValueError("Enter a valid meeting link with a supported scheme.")
        meeting_id = str(uuid4())
        with self._write():
            self._folder_exists(folder_id)
            self._db.execute(
                "INSERT INTO meetings (id, name, url, folder_id) VALUES (?, ?, ?, ?)",
                (meeting_id, name, url, folder_id),
            )
        return meeting_id

    @_storage_errors
    def edit_meeting(self, id, name, url, folder_id=None):
        name = self._name(name, "meeting")
        if not validate_url(url):
            raise ValueError("Enter a valid meeting link with a supported scheme.")
        with self._write():
            self._folder_exists(folder_id)
            cursor = self._db.execute(
                "UPDATE meetings SET name = ?, url = ?, folder_id = ? WHERE id = ? AND deleted = 0",
                (name, url, folder_id, id),
            )
            if not cursor.rowcount:
                raise ValueError("The selected meeting no longer exists or is in Trash.")

    @_storage_errors
    def delete_meeting(self, id):
        with self._write():
            cursor = self._db.execute(
                "UPDATE meetings SET deleted = 1 WHERE id = ? AND deleted = 0", (id,)
            )
            if not cursor.rowcount:
                raise ValueError("The meeting is missing or already in Trash.")

    @_storage_errors
    def restore_meeting(self, id):
        with self._write():
            cursor = self._db.execute(
                "UPDATE meetings SET deleted = 0, folder_id = NULL "
                "WHERE id = ? AND deleted = 1", (id,)
            )
            if not cursor.rowcount:
                raise ValueError("The meeting is missing or not in Trash.")

    @_storage_errors
    def add_folder(self, name, parent_id=None):
        name = self._name(name, "folder")
        name_key = _key(name)
        if not name_key:
            raise ValueError("Enter a folder name.")
        folder_id = str(uuid4())
        with self._write():
            self._folder_exists(parent_id)
            if self._db.execute(
                "SELECT 1 FROM folders WHERE parent_id IS ? AND name_key = ?",
                (parent_id, name_key),
            ).fetchone():
                raise ValueError("A folder with that name already exists here.")
            self._db.execute(
                "INSERT INTO folders (id, name, name_key, parent_id) VALUES (?, ?, ?, ?)",
                (folder_id, name, name_key, parent_id),
            )
        return folder_id

    @_storage_errors
    def edit_folder(self, id, name, parent_id=None):
        name = self._name(name, "folder")
        name_key = _key(name)
        if not name_key:
            raise ValueError("Enter a folder name.")
        with self._write():
            if self._db.execute(
                "SELECT 1 FROM folders WHERE id = ?", (id,)
            ).fetchone() is None:
                raise ValueError("The selected folder no longer exists.")
            self._folder_exists(parent_id)

            seen = set()
            ancestor_id = parent_id
            while ancestor_id is not None:
                if ancestor_id == id:
                    raise ValueError("A folder cannot be moved into itself or a descendant.")
                if ancestor_id in seen:
                    raise ValueError("The selected folder hierarchy contains a cycle.")
                seen.add(ancestor_id)
                ancestor = self._db.execute(
                    "SELECT parent_id FROM folders WHERE id = ?", (ancestor_id,)
                ).fetchone()
                if ancestor is None:
                    raise ValueError("The selected folder hierarchy contains a missing parent.")
                ancestor_id = ancestor["parent_id"]

            if self._db.execute(
                "SELECT 1 FROM folders WHERE parent_id IS ? AND name_key = ? AND id != ?",
                (parent_id, name_key, id),
            ).fetchone():
                raise ValueError("A folder with that name already exists here.")
            self._db.execute(
                "UPDATE folders SET name = ?, name_key = ?, parent_id = ? WHERE id = ?",
                (name, name_key, parent_id, id),
            )

    @_storage_errors
    def delete_folder(self, id):
        with self._write():
            row = self._db.execute(
                "SELECT parent_id FROM folders WHERE id = ?", (id,)
            ).fetchone()
            if row is None:
                raise ValueError("The selected folder no longer exists.")
            parent_id = row["parent_id"]
            collision = self._db.execute(
                """SELECT 1 FROM folders AS child
                   JOIN folders AS sibling ON sibling.parent_id IS ?
                       AND sibling.id != ? AND sibling.name_key = child.name_key
                   WHERE child.parent_id = ? LIMIT 1""",
                (parent_id, id, id),
            ).fetchone()
            if collision:
                raise ValueError("Cannot delete the folder: a promoted folder name already exists.")
            # Deferred foreign keys allow a child to have the deleted folder's name.
            self._db.execute("DELETE FROM folders WHERE id = ?", (id,))
            self._db.execute("UPDATE folders SET parent_id = ? WHERE parent_id = ?", (parent_id, id))
            self._db.execute("UPDATE meetings SET folder_id = ? WHERE folder_id = ?", (parent_id, id))

    @_storage_errors
    def search(self, query):
        if not isinstance(query, str):
            raise ValueError("Enter a search term.")
        query_key = _key(query)
        folders = {row["id"]: row for row in self.list_folders()}
        matches = []
        for meeting in self.list_meetings():
            names = []
            folder_id = meeting["folder_id"]
            seen = set()
            while folder_id in folders and folder_id not in seen:
                seen.add(folder_id)
                folder = folders[folder_id]
                names.append(folder["name"])
                folder_id = folder["parent_id"]
            path = " ".join(reversed(names))
            if query_key in _key(meeting["name"]) or query_key in _key(path):
                matches.append(meeting)
        return matches

    @_storage_errors
    def backup(self, destination_path):
        """Create a new, unencrypted SQLite backup without overwriting a file."""
        try:
            fd = os.open(destination_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except OSError as exc:
            raise ValueError("Cannot create the backup; choose a new, writable file.") from exc
        try:
            os.close(fd)
            destination = sqlite3.connect(destination_path)
            try:
                self._db.backup(destination)
            finally:
                destination.close()
        except BaseException:
            try:
                os.unlink(destination_path)
            except OSError:
                pass
            raise

    @_storage_errors
    def restore_backup(self, source_path):
        """Replace the meeting library from a validated, read-only SQLite backup."""
        path = Path(source_path).resolve(strict=True)
        current_path = self._db.execute("PRAGMA database_list").fetchone()["file"]
        if current_path and os.path.samefile(path, current_path):
            raise ValueError("Choose a backup file, not the current meeting library.")
        source = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        try:
            if (source.execute("PRAGMA application_id").fetchone()[0] != _APPLICATION_ID
                    or source.execute("PRAGMA user_version").fetchone()[0] != _SCHEMA_VERSION):
                raise ValueError("This is not a supported Perspective meeting-library backup.")
            if source.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("The backup failed its integrity check.")
            if source.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise ValueError("The backup contains invalid folder references.")
            source.execute("SELECT id, name, name_key, parent_id FROM folders LIMIT 0")
            source.execute("SELECT id, name, url, folder_id, deleted FROM meetings LIMIT 0")
            source.backup(self._db)
        finally:
            source.close()

    @_storage_errors
    def _transfer_snapshot(self):
        """Return a consistent snapshot, including empty folders but not Trash."""
        with self._write():
            return self.list_folders(), self.list_meetings()

    @_storage_errors
    def _merge_transfer(self, folders, meetings, *, preview=False):
        """Merge a validated, parent-first archive; Trash uses the deleted flag."""
        with self._write():
            local_folders = self.list_folders()
            local_meetings = self.list_meetings(include_deleted=True)
            try:
                by_id = {str(UUID(row["id"])): row for row in local_folders}
                known = {str(UUID(row["id"])) for row in local_meetings}
            except (ValueError, TypeError, AttributeError):
                raise ValueError("The meeting library contains invalid IDs.") from None
            if len(by_id) != len(local_folders) or len(known) != len(local_meetings):
                raise ValueError("The meeting library contains duplicate IDs.")
            siblings = {(row["parent_id"], _key(row["name"])): row
                        for row in local_folders}
            resolved = {}
            added_folders = 0
            for folder in folders:
                parent = resolved.get(folder["parentID"])
                key = (parent, _key(folder["name"]))
                local = by_id.get(folder["id"]) or siblings.get(key)
                if local is None:
                    if not preview:
                        self._db.execute(
                            "INSERT INTO folders (id, name, name_key, parent_id) VALUES (?, ?, ?, ?)",
                            (folder["id"], folder["name"], key[1], parent),
                        )
                    local = {"id": folder["id"]}
                    by_id[folder["id"]] = local
                    siblings[key] = local
                    added_folders += 1
                resolved[folder["id"]] = local["id"]
            added_meetings = 0
            for meeting in meetings:
                if meeting["id"] in known:
                    continue
                if not preview:
                    self._db.execute(
                        "INSERT INTO meetings (id, name, url, folder_id) VALUES (?, ?, ?, ?)",
                        (meeting["id"], meeting["name"], meeting["link"],
                         resolved.get(meeting["folderID"])),
                    )
                added_meetings += 1
            return {
                "folders_added": added_folders,
                "meetings_added": added_meetings,
                "meetings_skipped": len(meetings) - added_meetings,
            }
