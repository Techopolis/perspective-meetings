import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows wx shell")
wx = pytest.importorskip("wx")

from perspective_meetings.app import MainFrame, MeetingDialog
from perspective_meetings.library import Library


@pytest.fixture
def frame():
    app = wx.GetApp() or wx.App(False)
    window = MainFrame(Library(":memory:"))
    window.Show()
    app.Yield()
    yield window
    window.Destroy()
    app.ProcessPendingEvents()


class Clipboard:
    def __init__(self, text="https://example.org/room?pwd=secret"):
        self.text = text
        self.available = True
        self.supported = True
        self.readable = True
        self.opens = 0
        self.closes = 0

    def Open(self):
        self.opens += 1
        return self.available

    def Close(self):
        self.closes += 1

    def IsSupported(self, _format):
        return self.supported

    def GetData(self, data):
        if self.readable:
            data.SetText(self.text)
        return self.readable


class Activation:
    def __init__(self, active):
        self.active = active
        self.skipped = False

    def GetActive(self):
        return self.active

    def Skip(self):
        self.skipped = True


@pytest.fixture
def workflow(frame, monkeypatch):
    dialog = MeetingDialog(frame)
    clipboard = Clipboard()
    callbacks = []
    messages = []
    monkeypatch.setattr(wx, "TheClipboard", clipboard)
    monkeypatch.setattr(wx, "CallAfter", lambda func, *args: callbacks.append((func, args)))
    monkeypatch.setattr(wx, "GetActiveWindow", lambda: dialog)
    monkeypatch.setattr(dialog, "_clipboard_dialog_ready", lambda: True)
    monkeypatch.setattr(
        wx, "MessageBox",
        lambda *args: messages.append(args) or wx.NO,
    )
    yield dialog, clipboard, callbacks, messages
    dialog.Destroy()
    wx.GetApp().ProcessPendingEvents()


def activate(dialog, active):
    event = Activation(active)
    dialog._on_clipboard_app_activation(event)
    assert event.skipped


def returned(dialog, callbacks):
    activate(dialog, False)
    activate(dialog, True)
    assert len(callbacks) == 1
    callback, args = callbacks.pop()
    callback(*args)


def test_only_return_after_deactivation_checks_and_offers_once(workflow):
    dialog, clipboard, callbacks, messages = workflow
    activate(dialog, True)
    assert not callbacks and clipboard.opens == 0
    returned(dialog, callbacks)
    assert clipboard.opens == clipboard.closes == 1
    assert len(messages) == 1
    assert "secret" not in repr(messages)
    assert dialog.url.GetValue() == ""
    returned(dialog, callbacks)
    assert len(messages) == 1
    clipboard.text = "https://example.org/another"
    returned(dialog, callbacks)
    assert len(messages) == 2


def test_yes_required_and_replacement_warned(workflow, monkeypatch):
    dialog, clipboard, callbacks, messages = workflow
    dialog.url.SetValue("existing private text")
    returned(dialog, callbacks)
    assert dialog.url.GetValue() == "existing private text"
    assert "replace" in messages[0][0]
    assert "existing private text" not in repr(messages)
    assert "secret" not in repr(messages)
    assert messages[0][2] & wx.NO_DEFAULT
    clipboard.text = "https://example.org/second?pwd=other-secret"
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    returned(dialog, callbacks)
    assert dialog.url.GetValue() == clipboard.text


def test_do_not_replace_text_changed_while_prompt_open(workflow, monkeypatch):
    dialog, _, callbacks, _ = workflow
    dialog.url.SetValue("original")

    def answer(*_args):
        dialog.url.SetValue("changed while prompt open")
        return wx.YES

    monkeypatch.setattr(wx, "MessageBox", answer)
    returned(dialog, callbacks)
    assert dialog.url.GetValue() == "changed while prompt open"


def test_prompt_restores_focus_without_opening_a_link(workflow, monkeypatch):
    dialog, _, callbacks, _ = workflow
    focused = []
    opened = []
    monkeypatch.setattr(wx.Window, "FindFocus", lambda: dialog.name)
    monkeypatch.setattr(dialog.name, "SetFocus", lambda: focused.append(True))
    monkeypatch.setattr("perspective_meetings.app.os.startfile", opened.append)
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    returned(dialog, callbacks)
    assert focused == [True]
    assert not opened
    assert dialog.url.GetValue()


@pytest.mark.parametrize("failure", ["busy", "read", "runtime", "os", "wx"])
def test_unavailable_clipboard_is_nonintrusive_and_retryable(workflow, monkeypatch, failure):
    dialog, clipboard, callbacks, messages = workflow
    if failure == "busy":
        clipboard.available = False
    elif failure == "read":
        clipboard.readable = False
    else:
        exception = {"runtime": RuntimeError, "os": OSError, "wx": wx.wxAssertionError}[failure]

        def broken(_data):
            raise exception("secret failure detail")

        monkeypatch.setattr(clipboard, "GetData", broken)
    returned(dialog, callbacks)
    assert not messages
    assert "unavailable" in dialog.clipboard_status.GetValue().lower()
    assert "secret" not in dialog.clipboard_status.GetValue()
    assert clipboard.closes == (0 if failure == "busy" else 1)
    clipboard.available = clipboard.readable = True
    monkeypatch.setattr(clipboard, "GetData", Clipboard.GetData.__get__(clipboard))
    returned(dialog, callbacks)
    assert len(messages) == 1


def test_nontext_and_unsupported_links_are_ignored(workflow):
    dialog, clipboard, callbacks, messages = workflow
    clipboard.supported = False
    returned(dialog, callbacks)
    clipboard.supported = True
    for text in ("", "not a link", "javascript:alert(1)", "https://"):
        clipboard.text = text
        returned(dialog, callbacks)
    assert not messages
    assert clipboard.opens == clipboard.closes == 5


def test_inactive_dialog_or_stale_callback_never_reads(workflow, monkeypatch):
    dialog, clipboard, callbacks, _ = workflow
    monkeypatch.setattr(dialog, "_clipboard_dialog_ready", lambda: False)
    activate(dialog, False)
    activate(dialog, True)
    assert not callbacks
    monkeypatch.setattr(dialog, "_clipboard_dialog_ready", lambda: True)
    activate(dialog, False)
    activate(dialog, True)
    callback, args = callbacks.pop()
    activate(dialog, False)
    callback(*args)
    assert clipboard.opens == 0
    activate(dialog, True)
    callback, args = callbacks.pop()
    monkeypatch.setattr(wx, "GetActiveWindow", lambda: None)
    callback(*args)
    assert clipboard.opens == 0


def test_queued_callback_after_destroy_does_not_read(frame, monkeypatch):
    dialog = MeetingDialog(frame)
    clipboard = Clipboard()
    callbacks = []
    monkeypatch.setattr(wx, "TheClipboard", clipboard)
    monkeypatch.setattr(wx, "CallAfter", lambda func, *args: callbacks.append((func, args)))
    monkeypatch.setattr(dialog, "_clipboard_dialog_ready", lambda: True)
    activate(dialog, False)
    activate(dialog, True)
    dialog.Destroy()
    wx.GetApp().ProcessPendingEvents()
    callback, args = callbacks.pop()
    callback(*args)
    assert clipboard.opens == 0
    assert not wx.GetApp().Unbind(
        wx.EVT_ACTIVATE_APP, handler=dialog._on_clipboard_app_activation
    )


def test_nested_prompt_activation_never_schedules_a_second_check(workflow, monkeypatch):
    dialog, clipboard, callbacks, _ = workflow

    def prompt(*_args):
        activate(dialog, False)
        activate(dialog, True)
        return wx.NO

    # Use the real readiness check's prompting guard with modal conditions simulated.
    monkeypatch.setattr(
        dialog, "_clipboard_dialog_ready", lambda: not dialog._clipboard_prompting
    )
    monkeypatch.setattr(wx, "MessageBox", prompt)
    returned(dialog, callbacks)
    assert not callbacks
    assert clipboard.opens == 1


def test_real_readiness_and_edit_dialog_never_bind(frame, monkeypatch):
    clipboard = Clipboard()
    monkeypatch.setattr(wx, "TheClipboard", clipboard)
    with MeetingDialog(frame) as dialog:
        assert not dialog._clipboard_dialog_ready()  # Not shown or modal.
    record = {"name": "Edit", "url": "https://example.org", "folder_id": None, "id": 1}
    with MeetingDialog(frame, record) as edit:
        event = wx.ActivateEvent(wx.wxEVT_ACTIVATE_APP, False)
        wx.GetApp().ProcessEvent(event)
        event = wx.ActivateEvent(wx.wxEVT_ACTIVATE_APP, True)
        wx.GetApp().ProcessEvent(event)
        assert not hasattr(edit, "clipboard_status")
    wx.GetApp().ProcessPendingEvents()
    assert clipboard.opens == 0


def test_app_activation_binding_in_live_modal_and_unbinding(frame, monkeypatch):
    clipboard = Clipboard()
    monkeypatch.setattr(wx, "TheClipboard", clipboard)
    prompts = []
    monkeypatch.setattr(wx, "MessageBox", lambda *args: prompts.append(args) or wx.NO)
    dialog = MeetingDialog(frame)
    errors = []

    def finish():
        try:
            assert clipboard.opens == 1
            assert len(prompts) == 1
        except AssertionError as error:
            errors.append(error)
        finally:
            dialog.EndModal(wx.ID_CANCEL)

    def dispatch():
        try:
            assert dialog._clipboard_dialog_ready()
            # Use the actual wx.App binding and event loop, not direct handler calls.
            for active in (False, True):
                wx.GetApp().ProcessEvent(wx.ActivateEvent(wx.wxEVT_ACTIVATE_APP, active))
            wx.CallAfter(finish)
        except Exception as error:  # noqa: BLE001 - always exit the native modal loop
            errors.append(error)
            dialog.EndModal(wx.ID_CANCEL)

    wx.CallAfter(dispatch)
    try:
        dialog.ShowModal()
    finally:
        dialog.Destroy()
    wx.GetApp().ProcessPendingEvents()
    for active in (False, True):
        wx.GetApp().ProcessEvent(wx.ActivateEvent(wx.wxEVT_ACTIVATE_APP, active))
    wx.GetApp().ProcessPendingEvents()
    assert not errors
    assert clipboard.opens == 1


def test_unrelated_modal_blocks_clipboard_on_app_return(frame, monkeypatch):
    clipboard = Clipboard()
    monkeypatch.setattr(wx, "TheClipboard", clipboard)
    dialog = MeetingDialog(frame)
    errors = []

    def inside_child(child):
        try:
            assert not dialog._clipboard_dialog_ready()
            for active in (False, True):
                wx.GetApp().ProcessEvent(wx.ActivateEvent(wx.wxEVT_ACTIVATE_APP, active))
        except Exception as error:  # noqa: BLE001 - always exit the native modal loop
            errors.append(error)
        finally:
            child.EndModal(wx.ID_CANCEL)

    def open_child():
        try:
            with wx.Dialog(dialog, title="Other modal") as child:
                wx.CallAfter(inside_child, child)
                child.ShowModal()
        except Exception as error:  # noqa: BLE001 - always exit the native modal loop
            errors.append(error)
        finally:
            dialog.EndModal(wx.ID_CANCEL)

    wx.CallAfter(open_child)
    try:
        dialog.ShowModal()
    finally:
        dialog.Destroy()
    wx.GetApp().ProcessPendingEvents()
    assert not errors
    assert clipboard.opens == 0


def test_f6_focuses_status_and_other_keys_propagate(workflow, monkeypatch):
    dialog, _, _, _ = workflow
    focused = []
    monkeypatch.setattr(dialog.clipboard_status, "SetFocus", lambda: focused.append(True))

    class Key:
        def __init__(self, code):
            self.code = code
            self.skipped = False

        def GetKeyCode(self):
            return self.code

        def GetModifiers(self):
            return wx.MOD_NONE

        def Skip(self):
            self.skipped = True

    f6, f1 = Key(wx.WXK_F6), Key(wx.WXK_F1)
    dialog._on_clipboard_key(f6)
    dialog._on_clipboard_key(f1)
    assert focused == [True]
    assert not f6.skipped and f1.skipped
