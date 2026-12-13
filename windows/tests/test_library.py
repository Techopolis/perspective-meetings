from contextlib import closing
import os
from pathlib import Path
import sqlite3
import unittest
from uuid import UUID, uuid4

from perspective_meetings.library import Library, validate_url


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.library = Library(":memory:")
        self.addCleanup(self.library.close)

    def test_url_validation(self):
        for value in (
            "https://example.org/room?pwd=sample#part",
            "HTTP://example.org",
            "zoommtg://zoom.us/join?action=join",
            "zoomus://zoom.us/room",
            "msteams://teams.example/meeting",
            "webex://example.org/meeting",
            "wbx://example.org/meeting",
            "facetime:person@example.org",
            "facetime-audio://person@example.org",
            "  https://example.org/room  ",
        ):
            with self.subTest(value=value):
                self.assertTrue(validate_url(value))
        for value in (
            None, "", "javascript:alert(1)", "https://", "zoommtg:join",
            "facetime:", "facetime-audio:?call=yes", "https://exa mple.org/",
            "https://[broken", "https://example.org:invalid/", "https://example.org/\nroom",
        ):
            with self.subTest(value=value):
                self.assertFalse(validate_url(value))

    def test_meeting_lifecycle_and_validation(self):
        folder = self.library.add_folder("Work")
        url = "https://example.org/meeting?pwd=example#access"
        meeting = self.library.add_meeting(" Standup ", url, folder)
        UUID(meeting)
        other = self.library.add_meeting("Standup", url)
        self.assertNotEqual(meeting, other)
        self.assertEqual(
            next(m for m in self.library.list_meetings() if m["id"] == meeting),
            {"id": meeting, "name": "Standup", "url": url, "folder_id": folder, "deleted": False},
        )
        self.library.edit_meeting(meeting, "Updated", "facetime:person@example.org")
        self.library.delete_meeting(meeting)
        self.assertNotIn(meeting, [m["id"] for m in self.library.list_meetings()])
        self.assertTrue(next(m for m in self.library.list_meetings(True) if m["id"] == meeting)["deleted"])
        with self.assertRaises(ValueError):
            self.library.edit_meeting(meeting, "Changed", url)
        self.library.restore_meeting(meeting)
        restored = next(m for m in self.library.list_meetings() if m["id"] == meeting)
        self.assertIsNone(restored["folder_id"])
        self.assertEqual(restored["name"], "Updated")
        for call in (
            lambda: self.library.add_meeting(" ", url),
            lambda: self.library.add_meeting("Name", "file:///private"),
            lambda: self.library.add_meeting("Name", url, "missing"),
            lambda: self.library.edit_meeting("missing", "Name", url),
            lambda: self.library.edit_meeting(meeting, "Name", "invalid"),
            lambda: self.library.delete_meeting("missing"),
            lambda: self.library.restore_meeting(meeting),
        ):
            with self.subTest(call=call), self.assertRaises(ValueError):
                call()
        self.assertEqual(next(m for m in self.library.list_meetings() if m["id"] == meeting), restored)

    def test_folder_names_and_hierarchy(self):
        parent = self.library.add_folder("  Café   Team  ")
        UUID(parent)
        with self.assertRaises(ValueError):
            self.library.add_folder("CAFE\u0301 team")
        with self.assertRaises(ValueError):
            self.library.add_folder(" ")
        with self.assertRaises(ValueError):
            self.library.add_folder("Orphan", "missing")
        child = self.library.add_folder("Café Team", parent)
        self.assertEqual(
            next(f for f in self.library.list_folders() if f["id"] == child),
            {"id": child, "name": "Café Team", "parent_id": parent},
        )

    def test_edit_folder_renames_and_moves_nested_subtree(self):
        source = self.library.add_folder("Source")
        destination_parent = self.library.add_folder("Destination")
        destination = self.library.add_folder("Nested", destination_parent)
        folder = self.library.add_folder("Original", source)
        child = self.library.add_folder("Child", folder)
        meeting = self.library.add_meeting("Meeting", "https://example.org", folder)

        self.library.edit_folder(folder, " ORIGINAL ", source)
        renamed = {f["id"]: f for f in self.library.list_folders()}
        self.assertEqual(renamed[folder]["name"], "ORIGINAL")
        self.assertEqual(renamed[folder]["parent_id"], source)

        self.library.edit_folder(folder, "Renamed", destination)
        moved = {f["id"]: f for f in self.library.list_folders()}
        self.assertEqual(moved[folder], {
            "id": folder, "name": "Renamed", "parent_id": destination,
        })
        self.assertEqual(moved[child]["parent_id"], folder)
        self.assertEqual(
            next(m for m in self.library.list_meetings() if m["id"] == meeting)["folder_id"],
            folder,
        )

        self.library.edit_folder(folder, "At root")
        moved = {f["id"]: f for f in self.library.list_folders()}
        self.assertEqual(moved[folder]["parent_id"], None)
        self.assertEqual(moved[child]["parent_id"], folder)

    def test_edit_folder_rejects_normalized_sibling_collision_atomically(self):
        parent = self.library.add_folder("Parent")
        folder = self.library.add_folder("Original", parent)
        sibling = self.library.add_folder("Café", parent)
        child = self.library.add_folder("Child", folder)
        meeting = self.library.add_meeting("Meeting", "https://example.org", folder)
        before = (self.library.list_folders(), self.library.list_meetings(True))

        with self.assertRaisesRegex(ValueError, "already exists"):
            self.library.edit_folder(folder, "  CAFE\u0301  ", parent)
        self.assertEqual(before, (self.library.list_folders(), self.library.list_meetings(True)))
        self.assertNotEqual(folder, sibling)
        self.assertEqual(next(f for f in self.library.list_folders() if f["id"] == child)["parent_id"], folder)
        self.assertEqual(
            next(m for m in self.library.list_meetings(True) if m["id"] == meeting)["folder_id"],
            folder,
        )

    def test_edit_folder_rejects_descendants_cycles_and_missing_parents(self):
        root = self.library.add_folder("Root")
        child = self.library.add_folder("Child", root)
        destination = self.library.add_folder("Destination")
        meeting = self.library.add_meeting("Meeting", "https://example.org", root)
        before = (self.library.list_folders(), self.library.list_meetings(True))

        for folder_id, name, parent_id in (
            (root, "Changed", child),
            (root, "Changed", "missing"),
            ("missing", "Changed", None),
        ):
            with self.subTest(folder_id=folder_id, parent_id=parent_id):
                with self.assertRaises(ValueError):
                    self.library.edit_folder(folder_id, name, parent_id)
                self.assertEqual(before, (self.library.list_folders(), self.library.list_meetings(True)))

        cycle_a = self.library.add_folder("Cycle A")
        cycle_b = self.library.add_folder("Cycle B", cycle_a)
        with self.library._db:
            self.library._db.execute(
                "UPDATE folders SET parent_id = ? WHERE id = ?", (cycle_b, cycle_a)
            )
        before_cycle_edit = (self.library.list_folders(), self.library.list_meetings(True))
        with self.assertRaisesRegex(ValueError, "cycle"):
            self.library.edit_folder(destination, "Changed", cycle_a)
        self.assertEqual(
            before_cycle_edit,
            (self.library.list_folders(), self.library.list_meetings(True)),
        )
        self.assertEqual(
            next(m for m in self.library.list_meetings(True) if m["id"] == meeting)["folder_id"],
            root,
        )

    def test_folder_deletion_promotes_direct_children_and_trashed_meetings(self):
        parent = self.library.add_folder("Parent")
        folder = self.library.add_folder("Group", parent)
        # A child can have its deleted parent's name.
        child = self.library.add_folder("Group", folder)
        grandchild = self.library.add_folder("Nested", child)
        direct = self.library.add_meeting("Direct", "https://example.org", folder)
        trashed = self.library.add_meeting("Trashed", "https://example.org", folder)
        nested = self.library.add_meeting("Nested", "https://example.org", child)
        self.library.delete_meeting(trashed)
        self.library.delete_folder(folder)
        folders = {f["id"]: f for f in self.library.list_folders()}
        meetings = {m["id"]: m for m in self.library.list_meetings(True)}
        self.assertNotIn(folder, folders)
        self.assertEqual(folders[child]["parent_id"], parent)
        self.assertEqual(folders[grandchild]["parent_id"], child)
        self.assertEqual(meetings[direct]["folder_id"], parent)
        self.assertEqual(meetings[trashed]["folder_id"], parent)
        self.assertEqual(meetings[nested]["folder_id"], child)
        self.library.restore_meeting(trashed)
        self.assertIsNone(next(m for m in self.library.list_meetings() if m["id"] == trashed)["folder_id"])

    def test_promotion_collision_does_not_change_anything(self):
        for parent in (None, self.library.add_folder("Parent")):
            with self.subTest(parent=parent):
                destination = self.library.add_folder("Café", parent)
                folder = self.library.add_folder("Folder", parent)
                self.library.add_folder(" CAFE\u0301 ", folder)
                self.library.add_meeting("Meeting", "https://example.org", folder)
                before = (self.library.list_folders(), self.library.list_meetings(True))
                with self.assertRaisesRegex(ValueError, "folder name"):
                    self.library.delete_folder(folder)
                self.assertEqual(before, (self.library.list_folders(), self.library.list_meetings(True)))
                self.library.delete_folder(destination)
                self.library.delete_folder(folder)

    def test_folder_deletion_rolls_back_on_write_failure(self):
        folder = self.library.add_folder("Folder")
        child = self.library.add_folder("Child", folder)
        self.library.add_meeting("Meeting", "https://example.org", folder)
        before = (self.library.list_folders(), self.library.list_meetings(True))
        self.library._db.execute(
            "CREATE TRIGGER fail_promotion BEFORE UPDATE ON meetings "
            "BEGIN SELECT RAISE(ABORT, 'injected'); END"
        )
        with self.assertRaises(ValueError):
            self.library.delete_folder(folder)
        self.assertEqual(before, (self.library.list_folders(), self.library.list_meetings(True)))
        self.assertEqual(next(f for f in self.library.list_folders() if f["id"] == child)["parent_id"], folder)

    def test_search_name_and_full_folder_path_not_url_or_trash(self):
        parent = self.library.add_folder("Équipe")
        folder = self.library.add_folder("  Big   Project ", parent)
        meeting = self.library.add_meeting("Réunion", "https://example.org/?pwd=private-token", folder)
        deleted = self.library.add_meeting("Réunion", "https://example.org", folder)
        self.library.delete_meeting(deleted)
        for query in ("reunion", "EQUIPE big project", "  big   PROJECT  ", ""):
            with self.subTest(query=query):
                self.assertEqual([m["id"] for m in self.library.search(query)], [meeting])
        self.assertEqual(self.library.search("private-token"), [])
        with self.assertRaises(ValueError):
            self.library.search(None)


class FileTests(unittest.TestCase):
    def setUp(self):
        self.paths = []
        self.addCleanup(self.cleanup_paths)

    def path(self):
        path = Path(__file__).parent / ("library-test-" + uuid4().hex + ".sqlite")
        self.paths.append(path)
        return path

    def cleanup_paths(self):
        for path in self.paths:
            for suffix in ("", "-journal", "-wal", "-shm"):
                try:
                    os.unlink(str(path) + suffix)
                except FileNotFoundError:
                    pass

    def test_moved_folder_hierarchy_persists_after_reopening(self):
        path = self.path()
        library = Library(path)
        work = library.add_folder("Work")
        design = library.add_folder("Design", work)
        meeting = library.add_meeting("Weekly", "https://example.org", design)
        library.edit_folder(design, "Projects", None)
        library.close()

        reopened = Library(path)
        self.addCleanup(reopened.close)
        folder = next(item for item in reopened.list_folders() if item["id"] == design)
        self.assertEqual((folder["name"], folder["parent_id"]), ("Projects", None))
        self.assertEqual(reopened.list_meetings()[0]["id"], meeting)
        self.assertEqual(reopened.list_meetings()[0]["folder_id"], design)

    def test_restore_backup_replaces_data_and_rejects_unrelated_or_current_files(self):
        path, backup, unrelated = self.path(), self.path(), self.path()
        library = Library(path)
        self.addCleanup(library.close)
        folder = library.add_folder("Work")
        meeting = library.add_meeting("Weekly", "https://example.org/?pwd=sample", folder)
        library.backup(backup)
        library.delete_meeting(meeting)
        library.add_meeting("Later", "https://example.org/later")
        with closing(sqlite3.connect(unrelated)) as other:
            with other:
                other.execute("CREATE TABLE unrelated (value TEXT)")
        before = (library.list_folders(), library.list_meetings(True))
        for invalid in (unrelated, path):
            with self.subTest(path=invalid), self.assertRaises(ValueError):
                library.restore_backup(invalid)
            self.assertEqual(before, (library.list_folders(), library.list_meetings(True)))
        library.restore_backup(backup)
        self.assertEqual(library.list_folders()[0]["id"], folder)
        self.assertEqual(library.list_meetings(), [{
            "id": meeting, "name": "Weekly", "url": "https://example.org/?pwd=sample",
            "folder_id": folder, "deleted": False,
        }])

    def test_persistence_and_backup_snapshot(self):
        path, backup = self.path(), self.path()
        library = Library(path)
        folder = library.add_folder("Work")
        url = "https://example.org/join?pwd=sample#fragment"
        meeting = library.add_meeting("Standup", url, folder)
        library.backup(backup)
        library.delete_meeting(meeting)
        library.close()
        reopened = Library(path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.list_meetings(), [])
        saved = Library(backup)
        self.addCleanup(saved.close)
        self.assertEqual(saved.list_meetings()[0]["url"], url)
        self.assertEqual(saved.list_meetings()[0]["folder_id"], folder)
        self.assertEqual(saved.list_folders()[0]["id"], folder)
        with self.assertRaises(ValueError):
            reopened.backup(backup)
        with self.assertRaises(ValueError):
            reopened.backup(path)
        self.assertEqual(saved.list_meetings()[0]["url"], url)

    def test_unsupported_databases_are_untouched(self):
        for version in (0, 7):
            with self.subTest(version=version):
                path = self.path()
                with closing(sqlite3.connect(path)) as db:
                    with db:
                        db.execute("CREATE TABLE important (value TEXT)")
                        db.execute("INSERT INTO important VALUES ('keep')")
                        db.execute(f"PRAGMA user_version = {version}")
                with self.assertRaisesRegex(ValueError, "unsupported"):
                    Library(path)
                with closing(sqlite3.connect(path)) as db:
                    self.assertEqual(db.execute("SELECT value FROM important").fetchone()[0], "keep")
                    self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], version)

    def test_failed_backup_removes_new_destination(self):
        library = Library(":memory:")
        library.close()
        backup = self.path()
        with self.assertRaises(ValueError):
            library.backup(backup)
        self.assertFalse(backup.exists())


if __name__ == "__main__":
    unittest.main()
