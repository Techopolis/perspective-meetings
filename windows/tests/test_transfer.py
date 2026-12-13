import copy
import json
import os
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from perspective_meetings.library import Library
from perspective_meetings.transfer import (
    export_file,
    import_archive,
    import_file,
    prepare_import,
    preview_import,
)

WORK = "10000000-0000-4000-8000-000000000001"
DESIGN = "20000000-0000-4000-8000-000000000002"
FIRST = "30000000-0000-4000-8000-000000000003"
SECOND = "40000000-0000-4000-8000-000000000004"
URL = "https://example.org/room?pwd=a%2Bb&lang=en"


def sample():
    # The published example is reproduced here so the tests are self-contained.
    return {
        "version": 1,
        "folders": [
            {"id": DESIGN, "name": "Design", "parentID": WORK},
            {"id": WORK, "name": "Work"},
        ],
        "meetings": [
            {"id": FIRST, "name": "Weekly", "link": URL, "folderID": DESIGN},
            {"id": SECOND, "name": "Weekly", "link": "facetime:hello@example.org",
             "folderID": None},
        ],
    }


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path("transfer-test-" + uuid4().hex)
        self.directory.mkdir()
        self.addCleanup(shutil.rmtree, self.directory)
        self.library = Library(":memory:")
        self.addCleanup(self.library.close)
        self.path = self.directory / "archive.json"

    def write(self, data):
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def test_sample_repeat_export_and_roundtrip(self):
        self.write(sample())
        self.assertEqual(import_file(self.library, self.path), {
            "folders_added": 2, "meetings_added": 2, "meetings_skipped": 0,
        })
        self.assertEqual(import_file(self.library, self.path), {
            "folders_added": 0, "meetings_added": 0, "meetings_skipped": 2,
        })
        self.library.add_folder("Empty")
        deleted = self.library.add_meeting("Trash", "https://example.org")
        self.library.delete_meeting(deleted)
        result = self.directory / "export.json"
        self.assertIsNone(export_file(self.library, result))
        archive = json.loads(result.read_text(encoding="utf-8"))
        self.assertEqual(len(archive["folders"]), 3)
        self.assertIn("Empty", [folder["name"] for folder in archive["folders"]])
        self.assertEqual({m["id"] for m in archive["meetings"]}, {FIRST, SECOND})
        self.assertEqual(next(m for m in archive["meetings"] if m["id"] == FIRST)["link"], URL)
        self.assertEqual(next(f for f in archive["folders"] if f["id"] == DESIGN)["parentID"], WORK)
        other = Library(":memory:")
        self.addCleanup(other.close)
        self.assertEqual(import_file(other, result), {
            "folders_added": 3, "meetings_added": 2, "meetings_skipped": 0,
        })
        self.assertEqual(other.list_meetings(), self.library.list_meetings())
        self.assertEqual(other.list_folders(), self.library.list_folders())
        original = result.read_bytes()
        with self.assertRaises(OSError):
            export_file(self.library, result)
        self.assertEqual(result.read_bytes(), original)

    def test_utf8_bom_and_unsupported_version(self):
        self.path.write_bytes(b"\xef\xbb\xbf" + json.dumps(sample()).encode("utf-8"))
        self.assertEqual(import_file(self.library, self.path)["meetings_added"], 2)
        archive = sample()
        archive["version"] = 2
        self.write(archive)
        with self.assertRaisesRegex(ValueError, "version is not supported"):
            import_file(self.library, self.path)

    def test_preview_is_read_only_and_uses_the_same_validated_snapshot(self):
        self.write(sample())
        archive = prepare_import(self.path)
        preview = preview_import(self.library, archive)
        self.assertEqual(preview, {
            "folders_added": 2, "meetings_added": 2, "meetings_skipped": 0,
        })
        self.assertEqual(self.library.list_meetings(True), [])
        self.assertEqual(self.library.list_folders(), [])
        self.path.write_text("invalid replacement", encoding="utf-8")
        self.assertEqual(import_archive(self.library, archive), preview)
        self.assertEqual(preview_import(self.library, archive), {
            "folders_added": 0, "meetings_added": 0, "meetings_skipped": 2,
        })

    def test_moved_subfolder_exports_with_its_original_identity(self):
        self.write(sample())
        import_file(self.library, self.path)
        self.library.edit_folder(DESIGN, "Creative", None)
        destination = self.directory / "moved.json"
        export_file(self.library, destination)
        exported = json.loads(destination.read_text(encoding="utf-8"))
        folder = next(item for item in exported["folders"] if item["id"] == DESIGN)
        meeting = next(item for item in exported["meetings"] if item["id"] == FIRST)
        self.assertEqual(folder["name"], "Creative")
        self.assertIsNone(folder["parentID"])
        self.assertEqual(meeting["folderID"], DESIGN)
        self.assertEqual(meeting["link"], URL)

    def test_selected_export_contains_only_meeting_and_ancestor_folders(self):
        self.write(sample())
        import_file(self.library, self.path)
        self.library.add_folder("Unrelated")
        destination = self.directory / "selected.json"
        export_file(self.library, destination, meeting_ids=[FIRST])
        archive = json.loads(destination.read_text(encoding="utf-8"))
        self.assertEqual({folder["id"] for folder in archive["folders"]}, {WORK, DESIGN})
        self.assertEqual([meeting["id"] for meeting in archive["meetings"]], [FIRST])
        self.assertEqual(archive["meetings"][0]["link"], URL)
        self.library.delete_meeting(FIRST)
        with self.assertRaisesRegex(ValueError, "missing or in Trash"):
            export_file(self.library, self.directory / "trash.json", meeting_ids=[FIRST])
        self.assertFalse((self.directory / "trash.json").exists())

    def test_resolution_id_first_normalized_names_and_trash(self):
        local_work = self.library.add_folder(" Wörk ")
        local_design = self.library.add_folder("DESIGN", local_work)
        deleted = self.library.add_meeting("Local", "https://example.org")
        self.library.delete_meeting(deleted)
        archive = sample()
        archive["meetings"][0]["id"] = deleted.upper()
        archive["meetings"].append({
            "id": str(uuid4()).upper(), "name": "Weekly", "link": URL,
            "folderID": DESIGN.upper(),
        })
        self.write(archive)
        self.assertEqual(import_file(self.library, self.path), {
            "folders_added": 0, "meetings_added": 2, "meetings_skipped": 1,
        })
        rows = self.library.list_meetings(True)
        self.assertTrue(next(m for m in rows if m["id"] == deleted)["deleted"])
        self.assertEqual(next(m for m in rows if m["url"] == URL)["folder_id"], local_design)

        # A local ID wins even if its location and name differ from the archive.
        incoming_id = self.library.add_folder("Existing")
        archive = {"version": 1, "folders": [
            {"id": incoming_id.upper(), "name": "Different", "parentID": WORK},
            {"id": WORK, "name": "Work"},
        ], "meetings": [{"id": str(uuid4()), "name": "Here", "link": URL,
                          "folderID": incoming_id}]}
        self.write(archive)
        import_file(self.library, self.path)
        self.assertEqual(next(m for m in self.library.list_meetings() if m["name"] == "Here")
                         ["folder_id"], incoming_id)
        self.assertIsNone(next(f for f in self.library.list_folders() if f["id"] == incoming_id)
                          ["parent_id"])

    def test_validation_is_complete_and_never_leaks_links(self):
        broken = []
        archive = sample()
        for field, value in (("version", True), ("version", 2), ("folders", {}),
                             ("meetings", None)):
            item = copy.deepcopy(archive)
            item[field] = value
            broken.append(item)
        for change in (
            lambda x: x["folders"].append(None),
            lambda x: x["meetings"].append("bad"),
            lambda x: x["folders"][0].update(id=WORK.upper()),
            lambda x: x["meetings"][0].update(id=SECOND.upper()),
            lambda x: x["folders"][0].update(parentID=str(uuid4())),
            lambda x: x["meetings"][0].update(folderID=str(uuid4())),
            lambda x: x["folders"][1].update(parentID=DESIGN),
            lambda x: x["folders"][0].update(name=" \t "),
            lambda x: x["folders"][0].update(name="\u0301"),
            lambda x: x["meetings"][0].update(name=[]),
            lambda x: x["meetings"][0].update(link="javascript:secret"),
            lambda x: x["meetings"][0].update(link=None),
            lambda x: x["meetings"][0].update(id="not-a-uuid"),
            lambda x: x["meetings"][0].update(name="\ud800"),
        ):
            item = copy.deepcopy(archive)
            change(item)
            broken.append(item)
        before = (self.library.list_folders(), self.library.list_meetings(True))
        for item in broken:
            with self.subTest(item=repr(item)):
                self.write(item)
                with self.assertRaises(ValueError) as error:
                    import_file(self.library, self.path)
                self.assertNotIn(URL, str(error.exception))
                self.assertNotIn("javascript:secret", str(error.exception))
                self.assertEqual(before, (self.library.list_folders(),
                                          self.library.list_meetings(True)))
        for raw in (b"{}", b"\xff", b'{"version":1,"version":1}', b"x" * 10_000_001):
            self.path.write_bytes(raw)
            with self.assertRaises(ValueError):
                import_file(self.library, self.path)

    def test_archive_siblings_canonicalize_and_reuse(self):
        first, second, child, meeting = (str(uuid4()) for _ in range(4))
        archive = {"version": 1, "folders": [
            {"id": child.upper(), "name": "Child", "parentID": second.upper()},
            {"id": first.upper(), "name": "  Café  "},
            {"id": second.upper(), "name": "CAFE\u0301"},
        ], "meetings": [{"id": meeting.upper(), "name": "M", "link": URL,
                          "folderID": child.upper()}]}
        self.write(archive)
        expected = {"folders_added": 2, "meetings_added": 1, "meetings_skipped": 0}
        self.assertEqual(import_file(self.library, self.path), expected)
        self.assertEqual(import_file(self.library, self.path), {
            "folders_added": 0, "meetings_added": 0, "meetings_skipped": 1,
        })
        folders = {f["id"]: f for f in self.library.list_folders()}
        self.assertEqual(set(folders), {first, child})
        self.assertEqual(folders[child]["parent_id"], first)
        self.assertEqual(self.library.list_meetings()[0]["id"], meeting)

    def test_limit_boundary_and_ignored_fields(self):
        archive = sample()
        archive["ignored"] = {"anything": [1, 2]}
        archive["folders"][0]["ignored"] = True
        data = json.dumps(archive).encode("utf-8")
        self.path.write_bytes(data + b" " * (10_000_000 - len(data)))
        self.assertEqual(import_file(self.library, self.path)["meetings_added"], 2)
        destination = self.directory / "too-big.json"
        self.library._db.execute("UPDATE meetings SET url = ? WHERE id = ?",
                                 ("https://example.org/" + "a" * 10_000_000, FIRST))
        self.library._db.commit()
        with self.assertRaises(ValueError):
            export_file(self.library, destination)
        self.assertFalse(destination.exists())

    def test_transaction_rolls_back_after_database_failure(self):
        self.write(sample())
        self.library._db.execute(
            f"CREATE TRIGGER fail_transfer BEFORE INSERT ON meetings WHEN NEW.id = '{SECOND}' "
            "BEGIN SELECT RAISE(ABORT, 'injected'); END"
        )
        with self.assertRaises(ValueError):
            import_file(self.library, self.path)
        self.assertEqual(self.library.list_folders(), [])
        self.assertEqual(self.library.list_meetings(True), [])

    def test_bad_library_export_and_write_failure_leave_no_file(self):
        self.library.add_meeting("Meeting", URL)
        self.library._db.execute("UPDATE meetings SET url = 'invalid'")
        self.library._db.commit()
        with self.assertRaises(ValueError):
            export_file(self.library, self.path)
        self.assertFalse(self.path.exists())
        self.library._db.execute("UPDATE meetings SET url = ?", (URL,))
        self.library._db.commit()
        with (patch("perspective_meetings.transfer.os.fdopen", side_effect=OSError("failure")),
              self.assertRaises(OSError)):
            export_file(self.library, self.path)
        self.assertFalse(self.path.exists())

        real_fdopen = os.fdopen

        class FailingWriter:
            def __init__(self, fd):
                self.file = real_fdopen(fd, "wb")

            def __enter__(self):
                return self

            def write(self, data):
                self.file.write(data[:10])
                raise OSError("failure")

            def __exit__(self, *_args):
                self.file.close()

        with (patch("perspective_meetings.transfer.os.fdopen",
                    side_effect=lambda fd, _mode: FailingWriter(fd)),
              self.assertRaises(OSError)):
            export_file(self.library, self.path)
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()
