import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows wx shell")

wx = pytest.importorskip("wx")

from perspective_meetings import context_help
from perspective_meetings.app import FolderDialog, MainFrame, MeetingDialog, Palette
from perspective_meetings.calendar_store import CalendarStore
from perspective_meetings.calendar_ui import CalendarDialog
from perspective_meetings.library import Library


@pytest.fixture
def app():
    instance = wx.GetApp() or wx.App(False)
    yield instance


@pytest.fixture
def frame(app):
    library = Library(":memory:")
    library.add_meeting("Private title", "https://example.org/?pwd=private-token")
    window = MainFrame(library)
    window.Show()
    app.Yield()
    yield window
    window.Destroy()
    app.ProcessPendingEvents()


def _capture_help(monkeypatch):
    messages = []

    def show(dialog):
        messages.append(dialog.help_text.GetValue())
        return wx.ID_OK

    monkeypatch.setattr(context_help.ContextHelpDialog, "ShowModal", show)
    return messages


def test_context_help_is_readable_selectable_and_focuses_text(frame, app):
    dialog = context_help.ContextHelpDialog(frame, "Control Help", "A longer help topic.")
    try:
        dialog.Show()
        app.Yield()
        assert dialog.help_text.GetValue() == "A longer help topic."
        assert not dialog.help_text.IsEditable()
        assert dialog.help_text.HasFlag(wx.TE_MULTILINE)
        assert wx.Window.FindFocus() == dialog.help_text
        dialog.help_text.SetSelection(0, 8)
        assert dialog.help_text.GetStringSelection() == "A longer"
        assert dialog.FindWindow(wx.ID_OK).GetLabel() == "Close"
    finally:
        dialog.Destroy()


def test_main_frame_f1_topics_are_control_specific_and_do_not_show_private_data(
    frame, monkeypatch
):
    messages = _capture_help(monkeypatch)
    controls = [
        frame.location,
        frame.search,
        frame.list,
        frame.action_buttons["new_meeting"],
        frame.action_buttons["details"],
        frame.action_buttons["join"],
    ]
    for control in controls:
        context_help.show_context_help(frame, control)
        assert wx.Window.FindFocus() == control

    assert len(set(messages)) == len(controls)
    assert all("private-token" not in message and "Private title" not in message
               for message in messages)
    assert "folder" in messages[0].lower()
    assert "about this window" in messages[0].lower()
    assert "about this control" in messages[0].lower()
    assert "filter" in messages[1].lower()
    assert "arrow keys" in messages[2].lower()
    assert "does not open" in messages[4].lower()


def test_meeting_dialog_f1_topics_and_dialog_fallback_preserve_unsaved_values(
    frame, monkeypatch
):
    messages = _capture_help(monkeypatch)
    dialog = MeetingDialog(frame)
    dialog.Show()
    dialog.name.SetValue("Draft meeting")
    dialog.url.SetValue("https://example.org/?pwd=draft-secret")
    dialog.folder.SetSelection(0)
    before = (dialog.name.GetValue(), dialog.url.GetValue(), dialog.folder.GetSelection())
    app = wx.GetApp()
    app.Yield()
    try:
        context_help.show_context_help(dialog, dialog.name)
        name_help = messages[-1]
        context_help.show_context_help(dialog, dialog.url)
        url_help = messages[-1]
        context_help.show_context_help(dialog, dialog.folder)
        folder_help = messages[-1]
        ok_button = dialog.FindWindow(wx.ID_OK)
        context_help.show_context_help(dialog, ok_button)

        assert "meeting name" in name_help.lower()
        assert "complete meeting link" in url_help.lower()
        assert "folder" in folder_help.lower()
        assert "choose ok" in messages[-1].lower()
        assert (dialog.name.GetValue(), dialog.url.GetValue(),
                dialog.folder.GetSelection()) == before
        assert "draft-secret" not in " ".join(messages)
    finally:
        dialog.Destroy()


def test_palette_f1_topics_and_ok_cancel_fallback(frame, monkeypatch):
    messages = _capture_help(monkeypatch)
    dialog = Palette(frame)
    dialog.Show()
    dialog.search.SetValue("unfinished query")
    app = wx.GetApp()
    app.Yield()
    before = dialog.search.GetValue()
    try:
        context_help.show_context_help(dialog, dialog.search)
        assert "search command names" in messages[-1].lower()
        context_help.show_context_help(dialog, dialog.results)
        assert "arrow keys" in messages[-1].lower()
        context_help.show_context_help(dialog, dialog.FindWindow(wx.ID_OK))
        assert "command palette" in messages[-1].lower()
        context_help.show_context_help(dialog, dialog.FindWindow(wx.ID_CANCEL))
        assert "command palette" in messages[-1].lower()
        assert dialog.search.GetValue() == before
        assert dialog.chosen is None
    finally:
        dialog.Destroy()


def test_f1_help_keeps_an_active_modal_open_and_restores_focus(frame, monkeypatch):
    messages = _capture_help(monkeypatch)
    dialog = MeetingDialog(frame)
    dialog.name.SetValue("Unsaved name")
    dialog.url.SetValue("https://example.org/?pwd=still-private")
    before = (dialog.name.GetValue(), dialog.url.GetValue())
    modal_state_during_help = []

    class Key:
        def GetKeyCode(self):
            return wx.WXK_F1

        def GetModifiers(self):
            return wx.MOD_NONE

    def show_help_while_modal():
        dialog.name.SetFocus()
        assert context_help.handle_context_help_key(dialog, Key())
        modal_state_during_help.append(dialog.IsModal())
        assert wx.Window.FindFocus() == dialog.name
        assert (dialog.name.GetValue(), dialog.url.GetValue()) == before
        dialog.EndModal(wx.ID_CANCEL)

    wx.CallAfter(show_help_while_modal)
    try:
        result = dialog.ShowModal()
        assert result == wx.ID_CANCEL
        assert modal_state_during_help == [True]
        assert "meeting name" in messages[-1].lower()
        assert "still-private" not in messages[-1]
    finally:
        dialog.Destroy()


def test_calendar_f1_topics_and_fallback_preserve_unsaved_event(app, frame, monkeypatch, tmp_path):
    messages = _capture_help(monkeypatch)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(frame, store)
    dialog.Show()
    dialog.title_input.SetValue("Uncommitted event")
    dialog.date_input.SetValue("2027-01-02")
    dialog.start_input.SetValue("09:00")
    dialog.end_input.SetValue("10:00")
    before = dialog._form_values()
    app.Yield()
    try:
        controls = [
            dialog.agenda_date,
            dialog.go_to_date_button,
            dialog.previous_button,
            dialog.next_button,
            dialog.today_button,
            dialog.source_choice,
            dialog.refresh_button,
            dialog.google_settings_button,
            dialog.google_review_button,
            dialog.google_sync_button,
            dialog.outlook_sync_button,
            dialog.agenda,
            dialog.new_button,
            dialog.edit_button,
            dialog.delete_button,
            dialog.title_input,
            dialog.date_input,
            dialog.start_input,
            dialog.end_input,
            dialog.save_button,
        ]
        for control in controls:
            context_help.show_context_help(dialog, control)
        assert len(set(messages)) == len(controls)
        assert "local and configured icloud events" in context_help.context_help_for(
            dialog, dialog.FindWindow(wx.ID_CANCEL)
        ).lower()
        assert dialog._form_values() == before
        assert all("Uncommitted event" not in message for message in messages)
    finally:
        dialog.Destroy()
        store.close()


def test_guide_viewer_has_contextual_f1_and_standard_button_fallback(frame):
    with wx.Dialog(frame, title="Offline User Guide") as guide:
        text = wx.TextCtrl(guide, value="Offline instructions", style=wx.TE_READONLY)
        context_help.bind_context_help(
            guide,
            {text: "Read the offline guide. F1 leaves the guide open."},
            "Read the guide, then choose OK to return.",
            title="User Guide Help",
        )
        assert "offline guide" in context_help.context_help_for(guide, text).lower()
        assert "choose ok" in context_help.context_help_for(
            guide, guide.FindWindow(wx.ID_OK)
        ).lower()


def test_f1_key_handler_consumes_only_unmodified_f1(frame, monkeypatch):
    calls = []
    monkeypatch.setattr(context_help, "show_context_help", lambda window: calls.append(window))

    class Key:
        def __init__(self, code, modifiers=wx.MOD_NONE):
            self.code = code
            self.modifiers = modifiers

        def GetKeyCode(self):
            return self.code

        def GetModifiers(self):
            return self.modifiers

    assert context_help.handle_context_help_key(frame, Key(wx.WXK_F1))
    assert not context_help.handle_context_help_key(frame, Key(wx.WXK_F1, wx.MOD_CONTROL))
    assert not context_help.handle_context_help_key(frame, Key(ord("A")))
    assert calls == [frame]


def test_folder_and_move_dialogs_have_contextual_fallback(frame, monkeypatch):
    seen = []
    folder_dialog = wx.TextEntryDialog(frame, "Folder name:", "New Folder")
    move_dialog = wx.SingleChoiceDialog(frame, "Choose a destination:", "Move Meeting", ["Top level"])

    def show_folder():
        seen.append(context_help.context_help_for(folder_dialog, folder_dialog.FindWindow(wx.ID_OK)))
        return wx.ID_CANCEL

    def show_move():
        seen.append(context_help.context_help_for(move_dialog, move_dialog.FindWindow(wx.ID_OK)))
        return wx.ID_CANCEL

    monkeypatch.setattr(folder_dialog, "ShowModal", show_folder)
    monkeypatch.setattr(move_dialog, "ShowModal", show_move)
    monkeypatch.setattr(wx, "TextEntryDialog", lambda *args, **kwargs: folder_dialog)
    monkeypatch.setattr(wx, "SingleChoiceDialog", lambda *args, **kwargs: move_dialog)
    frame.new_folder()
    frame.move_meeting()
    assert "folder name" in seen[0].lower()
    assert "destination folder" in seen[1].lower()


def test_f1_events_reach_each_window_handler(frame, monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(context_help, "show_context_help", lambda window: seen.append(window))
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    meeting = MeetingDialog(frame)
    palette = Palette(frame)
    calendar = CalendarDialog(frame, store)
    folder_id = frame.library.add_folder("Projects")
    frame.reload()
    folder = FolderDialog(frame, next(item for item in frame.folders if item["id"] == folder_id))
    try:
        for window in (frame, meeting, palette, calendar, folder):
            event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
            event.SetKeyCode(wx.WXK_F1)
            window.GetEventHandler().ProcessEvent(event)
        assert seen == [frame, meeting, palette, calendar, folder]
    finally:
        meeting.Destroy()
        palette.Destroy()
        calendar.Destroy()
        folder.Destroy()
        store.close()


def test_folder_navigation_and_editor_have_specific_help(frame, monkeypatch):
    messages = _capture_help(monkeypatch)
    folder_id = frame.library.add_folder("Work")
    frame.reload()
    for control in (frame.child_folders, frame.open_folder_button):
        context_help.show_context_help(frame, control)
    folder = next(item for item in frame.folders if item["id"] == folder_id)
    with FolderDialog(frame, folder) as dialog:
        dialog.name.SetValue("Draft folder")
        context_help.show_context_help(dialog, dialog.name)
        context_help.show_context_help(dialog, dialog.parent_choice)
        assert dialog.name.GetValue() == "Draft folder"
    assert "subfolder" in messages[0].lower()
    assert "folder name" in messages[2].lower()
    assert "parent folder" in messages[3].lower()
