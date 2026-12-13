from datetime import datetime, timedelta, timezone

import pytest

from perspective_meetings.ics import calendar_event, write_new_event

START = datetime(2026, 12, 12, 23, 30, tzinfo=timezone.utc)
END = START + timedelta(hours=2)
LINK = "https://example.invalid/join?pwd=one%2Btwo&next=three"


def unfold(content):
    return content.replace(b"\r\n ", b"").decode("utf-8")


def test_export_preserves_link_and_utc_times_and_escapes_text():
    content = calendar_event("Design, planning; notes\npart 2", LINK, START, END,
                             now=START, uid="test-id")
    text = unfold(content)
    assert "DTSTART:20261212T233000Z\r\n" in text
    assert "DTEND:20261213T013000Z\r\n" in text
    assert "SUMMARY:Design\\, planning\\; notes\\npart 2\r\n" in text
    assert f"URL:{LINK}\r\n" in text
    assert "ATTENDEE" not in text and "METHOD:PUBLISH" in text


def test_utf8_lines_are_folded_without_splitting_characters():
    content = calendar_event("日本語" * 50, LINK + "&q=" + "x" * 120, START, END)
    for line in content.split(b"\r\n"):
        assert len(line) <= 75
        line.decode("utf-8")
    assert "SUMMARY:" + "日本語" * 50 in unfold(content)


def test_uri_encodes_bare_percent_without_double_encoding_existing_escape():
    link = "https://example.invalid/join?pwd=50%off&encoded=a%2Bb"
    text = unfold(calendar_event("Event", link, START, END))
    assert "URL:https://example.invalid/join?pwd=50%25off&encoded=a%2Bb\r\n" in text


def test_rejects_bad_times_invalid_links_and_control_characters():
    with pytest.raises(ValueError, match="end"):
        calendar_event("Event", LINK, START, START)
    with pytest.raises(ValueError, match="time zone"):
        calendar_event("Event", LINK, START.replace(tzinfo=None), END)
    with pytest.raises(ValueError, match="link"):
        calendar_event("Event", "javascript:alert(1)", START, END)
    with pytest.raises(ValueError, match="control"):
        calendar_event("Event\0title", LINK, START, END)


def test_export_refuses_to_overwrite(tmp_path):
    path = tmp_path / "event.ics"
    write_new_event(path, calendar_event("Event", LINK, START, END))
    original = path.read_bytes()
    with pytest.raises(FileExistsError):
        write_new_event(path, b"different")
    assert path.read_bytes() == original


def test_export_dialog_requires_confirmation_and_preserves_input(tmp_path, monkeypatch):
    wx = pytest.importorskip("wx")
    from perspective_meetings.context_help import context_help_for
    from perspective_meetings.ics_ui import EventExportDialog

    app = wx.GetApp() or wx.App(False)
    window = wx.Frame(None)
    destination = tmp_path / "event.ics"

    class SaveDialog:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

        def GetPath(self):
            return str(destination)

    messages = []
    answer = [wx.NO]

    def message(*args, **kwargs):
        messages.append(args[0])
        return answer[0]

    monkeypatch.setattr(wx, "MessageBox", message)
    monkeypatch.setattr(wx, "FileDialog", SaveDialog)
    try:
        with EventExportDialog(window, {"name": "Planning", "url": LINK}) as dialog:
            dialog.inputs["start"].SetValue("2026-12-12 23:30")
            dialog.inputs["end"].SetValue("2026-12-13 01:30")
            assert "UTC" in context_help_for(dialog, dialog.inputs["start"])
            dialog.on_export(None)
            assert not destination.exists()
            assert dialog.inputs["title"].GetValue() == "Planning"
            answer[0] = wx.YES
            wx.CallAfter(dialog.on_export, None)
            assert dialog.ShowModal() == wx.ID_OK
        assert f"URL:{LINK}\r\n" in unfold(destination.read_bytes())
        assert "No invitations" in messages[0]
    finally:
        window.Destroy()
        app.ProcessPendingEvents()
