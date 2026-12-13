import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows wx shell")

wx = pytest.importorskip("wx")

from perspective_meetings.app import (
    WHATS_NEW,
    FolderDialog,
    MainFrame,
    MeetingDialog,
    Palette,
)
from perspective_meetings.library import Library
from perspective_meetings.settings import Preferences, load_preferences


@pytest.fixture
def frame():
    app = wx.GetApp() or wx.App(False)
    library = Library(":memory:")
    folder = library.add_folder("Work")
    library.add_meeting("Standup", "https://example.org/room?pwd=sample", folder)
    window = MainFrame(library)
    yield window
    window.Close()
    app.ProcessPendingEvents()


def test_search_location_and_palette_share_commands(frame):
    assert frame.list.GetString(0) == "Standup — Work"
    frame.search.SetValue("work")
    assert frame.list.GetCount() == 1
    frame.search.SetValue("sample")
    assert frame.list.GetCount() == 0
    frame.search.SetValue("")
    with Palette(frame) as palette:
        palette.search.SetValue("ctrl+j")
        assert [command.title for command in palette.filtered] == ["Join Meeting"]
        assert palette.filtered[0] in [command for _, command in frame.menu_items]
    frame.select_location("trash")
    with Palette(frame) as palette:
        palette.search.SetValue("join meeting")
        assert palette.filtered[0].reason() == "Select a meeting first."


def test_native_menu_items_have_unique_mnemonics_per_menu(frame):
    bar = frame.GetMenuBar()
    for menu_index in range(bar.GetMenuCount()):
        menu = bar.GetMenu(menu_index)
        used = set()
        for item in menu.GetMenuItems():
            if item.IsSeparator():
                continue
            label = item.GetItemLabel().split("\t", 1)[0]
            markers = []
            index = 0
            while index < len(label):
                if label[index] == "&":
                    if index + 1 < len(label) and label[index + 1] == "&":
                        index += 2
                        continue
                    if index + 1 < len(label):
                        markers.append(label[index + 1].casefold())
                        index += 2
                        continue
                index += 1
            assert len(markers) == 1, f"{label!r} should have one mnemonic"
            assert markers[0] not in used, f"{label!r} repeats a menu mnemonic"
            used.add(markers[0])


def test_main_window_control_mnemonics_do_not_conflict_with_menu_bar(frame):
    bar = frame.GetMenuBar()
    labels = [bar.GetMenuLabel(index) for index in range(bar.GetMenuCount())]
    panel = next(child for child in frame.GetChildren() if isinstance(child, wx.Panel))
    labels.extend(child.GetLabel() for child in panel.GetChildren()
                  if isinstance(child, (wx.StaticText, wx.Button)))
    keys = [label[label.index("&") + 1].casefold() for label in labels if "&" in label]
    assert len(keys) == len(set(keys))
    assert bar.GetMenuLabel(0) == "&File"


def test_update_check_and_releases_page_are_distinct_palette_commands(frame):
    update = next(command for command in frame.commands
                  if command.title == "Check for Updates")
    releases = next(command for command in frame.commands
                    if command.title == "Open Project Releases Page")
    assert update is not releases

    with Palette(frame) as palette:
        palette.search.SetValue("updates")
        assert [command for command in palette.filtered if command is update] == [update]
        palette.search.SetValue("releases")
        assert releases in palette.filtered
        assert update not in palette.filtered


def test_whats_new_is_an_offline_help_command_and_appears_in_palette(frame, monkeypatch):
    command = next(command for command in frame.commands if command.title == "What's New")
    with Palette(frame) as palette:
        palette.search.SetValue("what's new")
        assert command in palette.filtered

    shown = []

    def show_modal(dialog):
        body = next(child.GetValue() for child in dialog.GetChildren()
                    if isinstance(child, wx.TextCtrl))
        shown.append((dialog.GetTitle(), body))
        return wx.ID_OK

    monkeypatch.setattr(wx.Dialog, "ShowModal", show_modal)
    frame.execute(command)
    assert shown == [("What's New", WHATS_NEW)]
    assert "not implemented" in shown[0][1]
    assert "not been verified" in shown[0][1]


def test_details_does_not_join_and_join_is_explicit(frame, monkeypatch):
    opened = []
    messages = []
    monkeypatch.setattr("perspective_meetings.app.os.startfile", opened.append)
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: messages.append(args))
    frame.details()
    assert opened == []
    assert "Standup" in messages[0][0]
    frame.join()
    assert opened == ["https://example.org/room?pwd=sample"]


def test_meeting_type_updates_from_link_and_appears_in_details(frame, monkeypatch):
    with MeetingDialog(frame) as dialog:
        assert dialog.provider.GetValue() == "Not detected"
        dialog.url.SetValue("https://meet.google.com/abc-defg-hij?authuser=1")
        assert dialog.provider.GetValue() == "Google Meet"
        dialog.url.SetValue("https://example.org/room")
        assert dialog.provider.GetValue() == "Other"
        dialog.url.SetValue("invalid")
        assert dialog.provider.GetValue() == "Not detected"

    record = frame.selected()
    frame.library.edit_meeting(record["id"], record["name"],
                               "https://facetime.apple.com/join#private", record["folder_id"])
    frame.reload()
    messages = []
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: messages.append(args))
    frame.details()
    assert "Meeting type: FaceTime" in messages[0][0]


def test_join_rechecks_that_meeting_is_not_in_trash(frame, monkeypatch):
    opened = []
    messages = []
    monkeypatch.setattr("perspective_meetings.app.os.startfile", opened.append)
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: messages.append(args))
    frame.library.delete_meeting(frame.selected()["id"])
    frame.join()
    assert not opened
    assert "deleted" in messages[0][0]


def test_join_uses_current_link_not_stale_selection(frame, monkeypatch):
    opened = []
    monkeypatch.setattr("perspective_meetings.app.os.startfile", opened.append)
    record = frame.selected()
    frame.library.edit_meeting(record["id"], record["name"], "https://example.org/new",
                               record["folder_id"])
    frame.join()
    assert opened == ["https://example.org/new"]


def test_calendar_command_uses_the_local_database_location(frame, monkeypatch):
    calls = []
    module = ModuleType("perspective_meetings.calendar_ui")
    module.open_calendar = lambda parent, path: calls.append((parent, path))
    monkeypatch.setitem(sys.modules, module.__name__, module)
    frame.database_path = Path("example.sqlite3")
    command = next(command for command in frame.commands if command.title == "Open Calendar")
    frame.execute(command)
    assert calls == [(frame, Path("example.sqlite3"))]


def test_remote_calendar_commands_are_hidden_in_release(frame, monkeypatch):
    frame.database_path = Path("example.sqlite3")
    assert not {"Google Calendar", "Outlook Calendar"} & {command.title for command in frame.commands}
    module = ModuleType("perspective_meetings.google_ui")
    calls = []
    module.open_google = lambda parent, data_dir: calls.append((parent, data_dir))
    monkeypatch.setitem(sys.modules, module.__name__, module)
    frame.open_google()
    assert calls == [(frame, Path("."))]


def test_experimental_icloud_command_opens_session(frame, monkeypatch):
    calls = []
    module = ModuleType("perspective_meetings.icloud_ui")
    module.open_icloud = lambda parent: calls.append(parent)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    command = next(command for command in frame.commands if command.title == "iCloud Calendar")
    frame.execute(command)
    assert calls == [frame]


def test_icloud_contacts_menu_opens_independent_session(frame, monkeypatch):
    calls = []
    module = ModuleType("perspective_meetings.icloud_contacts_ui")
    module.open_icloud_contacts = lambda parent: calls.append(parent)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    command = next(command for command in frame.commands if command.title == "iCloud Contacts")
    frame.execute(command)
    assert calls == [frame]
    assert any("ont" in frame.GetMenuBar().GetMenuLabel(index).casefold()
               for index in range(frame.GetMenuBar().GetMenuCount()))


@pytest.mark.parametrize("source", ["Local", "iCloud", "Combined"])
def test_view_menu_opens_requested_calendar_source(frame, monkeypatch, source):
    calls = []
    module = ModuleType("perspective_meetings.calendar_ui")
    module.open_calendar = lambda parent, database, **kwargs: calls.append((parent, database, kwargs))
    monkeypatch.setitem(sys.modules, module.__name__, module)
    frame.database_path = Path("calendar.sqlite3")
    command = next(command for command in frame.commands
                   if command.title == f"Show {source} Calendar")
    frame.execute(command)
    assert calls == [(frame, frame.database_path, {"initial_source": source})]


def test_icloud_meeting_command_prefills_fresh_meeting_without_sending(frame, monkeypatch):
    calls = []
    module = ModuleType("perspective_meetings.icloud_ui")
    module.open_icloud = lambda parent, meeting: calls.append((parent, meeting))
    monkeypatch.setitem(sys.modules, module.__name__, module)
    selected = frame.selected()
    frame.library.edit_meeting(selected["id"], "Updated", "https://example.org/new",
                               selected["folder_id"])
    command = next(command for command in frame.commands
                   if command.title == "Create iCloud Calendar Event from Selected Meeting")
    frame.execute(command)
    assert calls == [(frame, {"name": "Updated", "url": "https://example.org/new"})]
    frame.search.SetValue("no meeting matches this")
    assert command.reason()


def test_meeting_buttons_follow_selection_and_filter(frame):
    frame.search.SetValue("no meeting matches this")
    assert not frame.action_buttons["details"].IsEnabled()
    assert not frame.action_buttons["join"].IsEnabled()
    frame.search.SetValue("")
    assert frame.action_buttons["details"].IsEnabled()
    assert frame.action_buttons["join"].IsEnabled()


def test_schedule_selected_meeting_prefills_fresh_title_and_link_without_saving(
    frame, monkeypatch
):
    module = ModuleType("perspective_meetings.calendar_ui")
    calls = []

    def open_calendar(parent, database_path, meeting=None):
        calls.append((parent, database_path, meeting))

    module.open_calendar = open_calendar
    monkeypatch.setitem(sys.modules, module.__name__, module)
    frame.database_path = Path("example.sqlite3")
    selected = frame.selected()
    frame.library.edit_meeting(
        selected["id"], "Updated title", "https://example.org/current?pwd=private",
        selected["folder_id"],
    )
    command = next(command for command in frame.commands
                   if command.title == "Create Local Calendar Event from Selected Meeting")
    assert command.reason() == ""

    with Palette(frame) as palette:
        palette.search.SetValue("schedule selected")
        assert command in palette.filtered
    frame.execute(command)

    assert calls == [(
        frame,
        Path("example.sqlite3"),
        {"name": "Updated title", "url": "https://example.org/current?pwd=private"},
    )]
    assert frame.library.list_meetings()[0]["name"] == "Updated title"


def test_schedule_command_availability_is_shared_with_palette_and_menu(frame):
    command = next(command for command in frame.commands
                   if command.title == "Create Local Calendar Event from Selected Meeting")
    assert command.reason() == "Local calendar storage is unavailable."
    item = next(item for item, registered in frame.menu_items if registered is command)
    event = wx.UpdateUIEvent(item.GetId())
    frame.GetEventHandler().ProcessEvent(event)
    assert not event.GetEnabled()

    with Palette(frame) as palette:
        palette.search.SetValue("create local event")
        assert command in palette.filtered
        assert "Local calendar storage is unavailable." in palette.results.GetString(0)

    frame.database_path = Path("example.sqlite3")
    assert command.reason() == ""
    event = wx.UpdateUIEvent(item.GetId())
    frame.GetEventHandler().ProcessEvent(event)
    assert event.GetEnabled()

    frame.search.SetValue("no matching meeting")
    assert command.reason() == "Select a meeting first."
    event = wx.UpdateUIEvent(item.GetId())
    frame.GetEventHandler().ProcessEvent(event)
    assert not event.GetEnabled()
    with Palette(frame) as palette:
        palette.search.SetValue("create local event")
        assert "Select a meeting first." in palette.results.GetString(0)


def test_update_check_is_separate_and_lazily_invokes_updater_api(frame, monkeypatch):
    module = ModuleType("perspective_meetings.updater_ui")
    calls = []
    module.open_update_check = calls.append
    monkeypatch.setitem(sys.modules, module.__name__, module)
    command = next(command for command in frame.commands
                   if command.title == "Check for Updates")
    assert command in [item for _, item in frame.menu_items]
    frame.execute(command)
    assert calls == [frame]


def test_ics_export_command_is_registered_and_passes_active_meeting(frame, monkeypatch):
    module = ModuleType("perspective_meetings.ics_ui")
    calls = []
    module.export_meeting_event = lambda parent, meeting: calls.append((parent, meeting))
    monkeypatch.setitem(sys.modules, module.__name__, module)

    command = next(command for command in frame.commands
                   if command.title == "Export Calendar Event (.ics)")
    assert command.reason() == ""
    record = frame.selected()
    frame.library.edit_meeting(record["id"], "Updated", "https://example.org/new",
                               record["folder_id"])
    frame.execute(command)
    assert calls[0][0] is frame
    assert calls[0][1]["url"] == "https://example.org/new"

    frame.list.SetSelection(wx.NOT_FOUND)
    assert command.reason() == "Select a meeting first."
    frame.list.SetSelection(0)
    with Palette(frame) as palette:
        palette.search.SetValue("ics")
        assert command in palette.filtered


def test_log_folder_command_opens_only_the_log_directory(frame, monkeypatch, tmp_path):
    log_file = tmp_path / "logs" / "perspective-meetings.log"
    frame.log_path = log_file
    opened = []
    monkeypatch.setattr("perspective_meetings.app.os.startfile", opened.append, raising=False)
    frame.open_log_folder()
    assert opened == [str(log_file.parent)]

    frame.log_path = None
    assert frame.log_folder_reason() == (
        "The diagnostics log folder is unavailable because log creation failed."
    )


def test_tray_reminders_action_restores_before_using_safe_reminders_dialog(
    frame, monkeypatch
):
    calls = []
    monkeypatch.setattr(frame, "restore_from_tray", lambda: calls.append("restore"))
    monkeypatch.setattr(frame, "open_reminders", lambda: calls.append("open_reminders"))
    frame.reminders_from_tray()
    assert calls == ["restore", "open_reminders"]


def test_selected_meeting_export_warns_and_exports_only_fresh_active_record(
    frame, monkeypatch, tmp_path
):
    module = ModuleType("perspective_meetings.transfer")
    calls = []
    events = []

    def export_file(library, path, *, meeting_ids=None):
        calls.append((library, path, meeting_ids))

    module.export_file = export_file
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr(
        "perspective_meetings.app._record_diagnostic_event",
        lambda event, *, status: events.append((event, status)),
    )
    warnings = []
    monkeypatch.setattr(
        wx, "MessageBox",
        lambda message, title, *_args: warnings.append((message, title)) or wx.YES,
    )

    class FileDialog:
        def __init__(self, _parent, title, **_kwargs):
            assert title == "Export Selected Perspective Meeting"

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def ShowModal(self):
            return wx.ID_OK

        def GetPath(self):
            return str(tmp_path / "selected.json")

    monkeypatch.setattr(wx, "FileDialog", FileDialog)
    meeting_id = frame.selected()["id"]
    command = next(command for command in frame.commands
                   if command.title == "Export Selected Meeting")
    assert command.reason() == ""
    frame.execute(command)

    assert "full link may contain a password" in warnings[0][0]
    assert "not encrypted" in warnings[0][0]
    assert calls == [(frame.library, tmp_path / "selected.json", [meeting_id])]
    assert events == [("meeting_export", "started"), ("meeting_export", "success")]


def test_selected_meeting_export_rechecks_trash_after_dialog(frame, monkeypatch, tmp_path):
    module = ModuleType("perspective_meetings.transfer")
    calls = []
    module.export_file = lambda *args, **kwargs: calls.append((args, kwargs))
    monkeypatch.setitem(sys.modules, module.__name__, module)
    meeting_id = frame.selected()["id"]
    messages = []

    def confirm(*_args, **_kwargs):
        frame.library.delete_meeting(meeting_id)
        messages.append("confirmed")
        return wx.YES

    monkeypatch.setattr(wx, "MessageBox", confirm)

    class FileDialog:
        def __init__(self, *_args, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def ShowModal(self):
            return wx.ID_OK

        def GetPath(self):
            return str(tmp_path / "selected.json")

    monkeypatch.setattr(wx, "FileDialog", FileDialog)
    with pytest.raises(ValueError, match="no longer available"):
        frame.export_selected_meeting()
    assert messages == ["confirmed"]
    assert calls == []


def test_transfer_commands_confirm_before_accessing_files(frame, monkeypatch):
    calls = []
    messages = []
    module = ModuleType("perspective_meetings.transfer")
    module.prepare_import = lambda path: path
    module.preview_import = lambda library, archive: {
        "meetings_added": 2, "meetings_skipped": 0, "folders_added": 2,
    }
    module.import_archive = lambda library, archive: calls.append(("import", archive)) or {
        "meetings_added": 2, "meetings_skipped": 0, "folders_added": 2,
    }
    module.export_file = lambda library, path: calls.append(("export", path))
    monkeypatch.setitem(sys.modules, module.__name__, module)

    class FileDialog:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

        def GetPath(self):
            return "test.json"

    monkeypatch.setattr(wx, "FileDialog", FileDialog)
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: messages.append(args[0]) or wx.NO)
    frame.import_meetings()
    frame.export_meetings()
    assert calls == []
    assert "passwords" in messages[1]

    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
    frame.import_meetings()
    frame.export_meetings()
    assert calls == [("import", Path("test.json")), ("export", Path("test.json"))]


def test_restore_backup_requires_confirmation(frame, monkeypatch, tmp_path):
    backup = tmp_path / "backup.sqlite3"
    frame.library.backup(backup)
    frame.library.add_meeting("Later", "https://example.org/later")
    frame.refresh()

    class FileDialog:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

        def GetPath(self):
            return str(backup)

    monkeypatch.setattr(wx, "FileDialog", FileDialog)
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
    frame.restore_backup()
    assert len(frame.library.list_meetings()) == 2
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
    frame.restore_backup()
    assert [row["name"] for row in frame.library.list_meetings()] == ["Standup"]


def test_transfer_commands_import_and_export_actual_files(frame, monkeypatch, tmp_path):
    source = tmp_path / "input.json"
    destination = tmp_path / "output.json"
    source.write_text(json.dumps({
        "version": 1,
        "folders": [{"id": "10000000-0000-4000-8000-000000000001", "name": "Design"}],
        "meetings": [{"id": "30000000-0000-4000-8000-000000000003", "name": "Weekly",
                      "link": "https://example.org/room?pwd=a%2Bb",
                      "folderID": "10000000-0000-4000-8000-000000000001"}],
    }), encoding="utf-8")

    class FileDialog:
        def __init__(self, _parent, title, **_kwargs):
            self.path = source if title.startswith("Import") else destination

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

        def GetPath(self):
            return str(self.path)

    monkeypatch.setattr(wx, "FileDialog", FileDialog)
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
    frame.import_meetings()
    frame.export_meetings()
    exported = json.loads(destination.read_text(encoding="utf-8"))
    assert any(meeting["link"] == "https://example.org/room?pwd=a%2Bb"
               for meeting in exported["meetings"])


def test_nested_folder_navigation_and_parent_choice(frame):
    work = frame.library.list_folders()[0]["id"]
    design = frame.library.add_folder("Design", work)
    frame.library.add_folder("Research", design)
    frame.reload()
    assert frame.child_folders.GetString(0) == "Work"
    frame.open_child_folder()
    assert frame.current_key() == work
    assert frame.child_folders.GetString(0) == "Design"
    frame.open_child_folder()
    assert frame.current_key() == design
    assert frame.child_folders.GetString(0) == "Research"
    frame.parent_folder()
    assert frame.current_key() == work
    folder = next(f for f in frame.folders if f["id"] == work)
    with FolderDialog(frame, folder) as dialog:
        assert work not in dialog.folder_ids
        assert design not in dialog.folder_ids


def test_folder_editor_preserves_input_when_save_fails(frame, monkeypatch):
    folder = frame.library.list_folders()[0]
    with FolderDialog(frame, folder) as dialog:
        messages = []
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: messages.append(args))
        dialog.name.SetValue(" ")
        dialog.on_save(None)
        assert messages
        assert dialog.name.GetValue() == " "


def test_folder_editor_renames_and_moves_subfolder(frame):
    work = frame.library.list_folders()[0]["id"]
    design = frame.library.add_folder("Design", work)
    meeting = frame.library.add_meeting("Design meeting", "https://example.org", design)
    frame.reload()
    folder = next(item for item in frame.folders if item["id"] == design)
    with FolderDialog(frame, folder) as dialog:
        dialog.name.SetValue("Projects")
        dialog.parent_choice.SetSelection(0)
        wx.CallAfter(dialog.on_save, None)
        assert dialog.ShowModal() == wx.ID_OK
    frame.reload()
    moved = next(item for item in frame.folders if item["id"] == design)
    assert moved["name"] == "Projects"
    assert moved["parent_id"] is None
    assert next(item for item in frame.library.list_meetings() if item["id"] == meeting)["folder_id"] == design


def test_deleting_selected_subfolder_promotes_children_and_keeps_parent_view(frame, monkeypatch):
    work = frame.library.list_folders()[0]["id"]
    design = frame.library.add_folder("Design", work)
    research = frame.library.add_folder("Research", design)
    frame.reload()
    frame.select_location(work)
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
    frame.delete_child_folder()
    assert frame.current_key() == work
    assert frame.child_folders.GetString(0) == "Research"
    assert next(item for item in frame.folders if item["id"] == research)["parent_id"] == work


def test_tray_preferences_are_opt_in_and_explicit_exit_quits(tmp_path, monkeypatch):
    app = wx.GetApp() or wx.App(False)
    destroyed = []
    module = ModuleType("perspective_meetings.tray")

    class Tray:
        def __init__(self, _frame):
            pass

        def Destroy(self):
            destroyed.append(True)

    module.AppTray = Tray
    monkeypatch.setitem(sys.modules, module.__name__, module)
    frame = MainFrame(Library(":memory:"), tmp_path / "meetings.sqlite3")
    try:
        assert frame.tray is None
        preferences = Preferences(tray_enabled=True, close_to_tray=True)
        frame.apply_preferences(preferences)
        assert load_preferences(tmp_path / "preferences.json") == preferences

        class CloseEvent:
            vetoed = False

            def CanVeto(self):
                return True

            def GetEventType(self):
                return wx.wxEVT_CLOSE_WINDOW

            def GetLoggingOff(self):
                raise AssertionError("GetLoggingOff is not valid for a normal close")

            def Veto(self):
                self.vetoed = True

            def Skip(self):
                raise AssertionError("close-to-tray must not exit")

        event = CloseEvent()
        frame.on_close(event)
        assert event.vetoed
        assert not destroyed
        assert frame.library.list_meetings() == []
    finally:
        frame.exit_app()
        app.ProcessPendingEvents()
    assert destroyed == [True]


def test_startup_registration_failure_keeps_preferences_unchanged(tmp_path, monkeypatch):
    app = wx.GetApp() or wx.App(False)
    frame = MainFrame(Library(":memory:"), tmp_path / "meetings.sqlite3")
    original_preferences = load_preferences(tmp_path / "preferences.json")
    monkeypatch.setattr(
        "perspective_meetings.app.get_startup_registration",
        lambda: None,
    )

    def fail_registration(_enabled):
        raise OSError("registration denied")

    monkeypatch.setattr("perspective_meetings.app.set_startup_registration", fail_registration)
    try:
        with pytest.raises(OSError, match="registration denied"):
            frame.apply_preferences(Preferences(start_at_sign_in=True))
        assert frame.preferences == original_preferences
        assert load_preferences(tmp_path / "preferences.json") == original_preferences
    finally:
        frame.exit_app()
        app.ProcessPendingEvents()


def test_startup_registration_rolls_back_if_preferences_save_fails(tmp_path, monkeypatch):
    app = wx.GetApp() or wx.App(False)
    frame = MainFrame(Library(":memory:"), tmp_path / "meetings.sqlite3")
    calls = []
    monkeypatch.setattr(
        "perspective_meetings.app.get_startup_registration",
        lambda: ("old command", 1),
    )
    monkeypatch.setattr(
        "perspective_meetings.app.set_startup_registration",
        lambda enabled: calls.append(("set", enabled)),
    )
    monkeypatch.setattr(
        "perspective_meetings.app.restore_startup_registration",
        lambda value: calls.append(("restore", value)),
    )
    monkeypatch.setattr(
        "perspective_meetings.app.save_preferences",
        lambda *_args: (_ for _ in ()).throw(OSError("disk unavailable")),
    )
    try:
        with pytest.raises(OSError, match="disk unavailable"):
            frame.apply_preferences(Preferences(start_at_sign_in=True))
        assert calls == [("set", True), ("restore", ("old command", 1))]
        assert not frame.preferences.start_at_sign_in
    finally:
        frame.exit_app()
        app.ProcessPendingEvents()


@pytest.mark.parametrize(
    "contents",
    [
        (
            '{"tray_enabled": "not-a-bool", "close_to_tray": false, '
            '"minimize_to_tray": false}'
        ),
        (
            '{"tray_enabled": false, "close_to_tray": false, '
            '"minimize_to_tray": false, "unknown": true}'
        ),
    ],
)
def test_corrupt_or_unknown_preferences_are_not_overwritten(
    tmp_path, monkeypatch, contents
):
    app = wx.GetApp() or wx.App(False)
    database_path = tmp_path / "meetings.sqlite3"
    preferences_path = tmp_path / "preferences.json"
    preferences_path.write_text(contents, encoding="utf-8")
    messages = []
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: messages.append(args))
    frame = MainFrame(Library(":memory:"), database_path)
    try:
        with pytest.raises(ValueError, match="could not be loaded"):
            frame.apply_preferences(Preferences())
        assert preferences_path.read_text(encoding="utf-8") == contents
        assert messages
    finally:
        frame.exit_app()
        app.ProcessPendingEvents()


def test_notification_test_requires_confirmation_and_reports_failure(frame, monkeypatch):
    import wx.adv

    requests = []

    class Notification:
        def __init__(self, title, message, parent):
            requests.append((title, message, parent))

        def Show(self):
            return False

    monkeypatch.setattr(wx.adv, "NotificationMessage", Notification)
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
    frame.notify_test()
    assert not requests

    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
    with pytest.raises(OSError, match="could not request"):
        frame.notify_test()
    assert len(requests) == 1


def test_due_reminder_notification_is_opt_in_and_contains_no_event_details(
    frame, monkeypatch
):
    import wx.adv

    requests = []

    class Notification:
        def __init__(self, title, message, parent):
            requests.append((title, message, parent))

        def Show(self):
            return True

    monkeypatch.setattr(wx.adv, "NotificationMessage", Notification)
    frame.notify_due_reminder()
    assert requests == []

    frame.preferences = Preferences(reminder_notifications=True)
    frame.notify_due_reminder()
    assert requests == [(
        "Perspective Meetings",
        "A local reminder is due. Open Perspective Meetings to review it.",
        frame,
    )]
    assert "Standup" not in requests[0][1]
    assert "sample" not in requests[0][1]


def test_failed_reminder_notification_is_explicit_and_nonfatal(frame, monkeypatch):
    import wx.adv

    class Notification:
        def __init__(self, *_args, **_kwargs):
            pass

        def Show(self):
            return False

    monkeypatch.setattr(wx.adv, "NotificationMessage", Notification)
    frame.preferences = Preferences(reminder_notifications=True)
    with pytest.raises(OSError, match="in-app reminder is still available"):
        frame.notify_due_reminder()


def test_reminder_scheduler_starts_and_stops_with_frame(tmp_path, monkeypatch):
    app = wx.GetApp() or wx.App(False)
    calls = []
    module = ModuleType("perspective_meetings.reminder_ui")

    class Scheduler:
        def __init__(self, parent, database_path, *, on_due=None):
            self.on_due = on_due
            calls.append(("created", parent, database_path, on_due))

        def start(self):
            calls.append(("started",))

        def stop(self):
            calls.append(("stopped",))

    module.ReminderScheduler = Scheduler
    monkeypatch.setitem(sys.modules, module.__name__, module)
    database_path = tmp_path / "meetings.sqlite3"
    window = MainFrame(Library(":memory:"), database_path)
    window.start_reminders()
    assert calls[:2] == [("created", window, database_path, None), ("started",)]
    assert window.reminder_scheduler.on_due is None
    window.apply_preferences(Preferences(reminder_notifications=True))
    assert window.reminder_scheduler.on_due == window.notify_due_reminder
    window.apply_preferences(Preferences())
    assert window.reminder_scheduler.on_due is None
    window.exit_app()
    app.ProcessPendingEvents()
    assert calls[-1] == ("stopped",)


def test_outlook_command_opens_opt_in_dialog(frame, monkeypatch):
    module = ModuleType("perspective_meetings.outlook_ui")
    calls = []
    module.open_outlook = lambda parent, data_dir, *, meetings_provider: calls.append(
        (parent, data_dir, meetings_provider)
    )
    monkeypatch.setitem(sys.modules, module.__name__, module)
    frame.database_path = Path("example") / "meetings.sqlite3"
    frame.open_outlook()
    assert calls == [(frame, Path("example"), frame.library.list_meetings)]


def test_official_icon_loads_in_multiple_sizes(frame):
    from perspective_meetings.icons import icon_bundle

    icons = icon_bundle()
    assert icons.GetIconCount() >= 2
    assert icons.GetIcon(wx.Size(16, 16)).IsOk()
    assert icons.GetIcon(wx.Size(32, 32)).IsOk()
