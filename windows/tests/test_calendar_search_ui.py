import threading
import time
from datetime import date

import pytest
import wx

from perspective_meetings import calendar_search, calendar_search_ui, context_help
from perspective_meetings.calendar_sources import AgendaItem
from perspective_meetings.date_format import DateFormat
from perspective_meetings.icloud_agenda import ICloudPasswordRequired


@pytest.fixture
def app():
    return wx.App.Get() or wx.App(False)


class Store:
    _db = None

    def __init__(self):
        self._db = self

    @staticmethod
    def _event_select():
        return "SELECT"

    @staticmethod
    def _event(row):
        return row

    def execute(self, _sql, arguments):
        assert threading.current_thread() is threading.main_thread()
        assert arguments[:2] == ("2026-12-12", "2026-12-12")
        return self

    def fetchall(self):
        return [{"id": "local", "title": "Meeting", "date": "2026-12-12",
                 "start": "09:00", "end": "10:00"}]


def dialog_for(app, source="Combined", session=None, parent=None):
    dialog = calendar_search_ui.CalendarSearchDialog(
        parent, Store(), None, source, date(2026, 12, 12), DateFormat("iso"), session
    )
    dialog.query.SetValue("meeting")
    dialog.end.SetValue("2026-12-12")
    return dialog


def wait_for(app, predicate):
    deadline = time.monotonic() + 5
    while not predicate():
        app.Yield()
        assert time.monotonic() < deadline
        time.sleep(0.01)


def test_search_runs_local_on_ui_and_cloud_on_worker(app, monkeypatch):
    actual = calendar_search.search_events
    calls = []

    def search(store, text, **kwargs):
        calls.append((kwargs["source"], threading.current_thread() is threading.main_thread()))
        if kwargs["source"] == "Local":
            return actual(store, text, **kwargs)
        item = AgendaItem("iCloud", "id", "Meeting", date(2026, 12, 12),
                          date(2026, 12, 13), {"read_only": True})
        hit = calendar_search.SearchHit(item, frozenset({"title"}), frozenset({"participants"}))
        return calendar_search.SearchReport((hit,), frozenset(), recurring_events=2)

    monkeypatch.setattr(calendar_search, "search_events", search)
    dialog = dialog_for(app, session=("person", "secret"))
    try:
        dialog.on_search(None)
        wait_for(app, lambda: dialog.search_button.IsEnabled())
        assert calls == [("Local", True), ("iCloud", False)]
        assert dialog.results.GetCount() == 2
        assert "read-only" in dialog.results.GetString(0)
        assert "2 recurring resources" in dialog.status.GetValue()
        assert "Local descriptions and participants" in dialog.status.GetValue()
        assert "1 matches have no participants" in dialog.status.GetValue()
        assert "secret" not in dialog.status.GetValue()
        assert dialog.open_button.IsEnabled()
    finally:
        dialog.Destroy()
    assert dialog._session is None


def test_validation_and_current_source_selection(app, monkeypatch):
    dialog = dialog_for(app, source="Local")
    monkeypatch.setattr(calendar_search_ui.wx.Accessible, "NotifyEvent", lambda *_: None)
    try:
        dialog.start.SetValue("not a date")
        dialog.on_search(None)
        assert "valid date" in dialog.status.GetValue()
        dialog.start.SetValue("2026-12-12")
        dialog.on_search(None)
        assert dialog.results.GetCount() == 1
        assert "Local" in dialog.results.GetString(0)
        assert dialog.results.GetSelection() == 0
    finally:
        dialog.Destroy()


def test_unsupported_current_source_does_not_silently_search_different_source(app, monkeypatch):
    monkeypatch.setattr(calendar_search, "search_events", lambda *_a, **_kw: pytest.fail("search"))
    dialog = dialog_for(app, source="Google")
    try:
        dialog.on_search(None)
        assert "cannot be searched" in dialog.status.GetValue()
        assert "search not supported" in dialog.source.GetString(0)
    finally:
        dialog.Destroy()


def test_cloud_failure_preserves_local_results(app, monkeypatch):
    actual = calendar_search.search_events

    def search(store, text, **kwargs):
        if kwargs["source"] == "iCloud":
            raise RuntimeError("private secret")
        return actual(store, text, **kwargs)

    monkeypatch.setattr(calendar_search, "search_events", search)
    dialog = dialog_for(app)
    try:
        dialog.on_search(None)
        wait_for(app, lambda: dialog.search_button.IsEnabled())
        assert dialog.results.GetCount() == 1
        assert "iCloud could not be searched" in dialog.status.GetValue()
        assert "private secret" not in dialog.status.GetValue()
    finally:
        dialog.Destroy()


def test_local_failure_focuses_readable_error(app, monkeypatch):
    def fail(*_args, **_kwargs):
        raise RuntimeError("private secret")

    monkeypatch.setattr(calendar_search, "search_events", fail)
    dialog = dialog_for(app, source="Local")
    focus = []
    monkeypatch.setattr(dialog.status, "SetFocus", lambda: focus.append("status"))
    try:
        dialog.on_search(None)
        assert focus == ["status"]
        assert "local calendar could not be searched" in dialog.status.GetValue()
        assert "private secret" not in dialog.status.GetValue()
    finally:
        dialog.Destroy()


def test_parent_password_prompt_and_session_are_reused(app, monkeypatch):
    calls, prompts = [], []
    parent = wx.Frame(None)
    parent._icloud_session = None

    def search(_store, _text, **kwargs):
        calls.append((threading.current_thread() is threading.main_thread(), kwargs["session"]))
        if kwargs["session"] is None:
            raise ICloudPasswordRequired("person@example.com")
        return calendar_search.SearchReport((), frozenset())

    def prompt(email, *, owner):
        prompts.append((email, owner, threading.current_thread() is threading.main_thread()))
        parent._icloud_session = (email, "temporary-secret")
        return True

    parent._prompt_icloud_password = prompt
    monkeypatch.setattr(calendar_search, "search_events", search)
    dialog = dialog_for(app, source="iCloud", parent=parent, session=("stale", "unused"))
    try:
        dialog.on_search(None)
        wait_for(app, lambda: dialog.search_button.IsEnabled())
        assert calls == [(False, None), (False, ("person@example.com", "temporary-secret"))]
        assert prompts == [("person@example.com", dialog, True)]
        assert "temporary-secret" not in dialog.status.GetValue()
    finally:
        dialog.Destroy()
    assert parent._icloud_session == ("person@example.com", "temporary-secret")
    assert dialog._session is None
    parent.Destroy()


def test_cancel_parent_password_prompt_keeps_existing_session_and_local_results(app, monkeypatch):
    parent = wx.Frame(None)
    original_session = ("other@example.com", "existing-secret")
    parent._icloud_session = original_session
    calls, prompts = [], []
    actual = calendar_search.search_events

    def search(store, text, **kwargs):
        if kwargs["source"] == "Local":
            return actual(store, text, **kwargs)
        calls.append(kwargs["session"])
        raise ICloudPasswordRequired("person@example.com")

    def prompt(email, *, owner):
        prompts.append((email, owner))
        return False

    parent._prompt_icloud_password = prompt
    monkeypatch.setattr(calendar_search, "search_events", search)
    dialog = dialog_for(app, parent=parent)
    focus = []
    monkeypatch.setattr(dialog.status, "SetFocus", lambda: focus.append("status"))
    monkeypatch.setattr(dialog.status, "HasFocus", lambda: True)
    monkeypatch.setattr(dialog.results, "SetFocus", lambda: focus.append("results"))
    try:
        dialog.on_search(None)
        wait_for(app, lambda: dialog.search_button.IsEnabled())
        assert calls == [original_session]
        assert prompts == [("person@example.com", dialog)]
        assert parent._icloud_session == original_session
        assert dialog.results.GetCount() == 1
        assert focus == ["status", "status", "results"]
        assert "sign-in was not completed" in dialog.status.GetValue()
        assert "existing-secret" not in dialog.status.GetValue()
    finally:
        dialog.Destroy()
        parent.Destroy()


def test_open_search_returns_selected_result_and_destroys(monkeypatch):
    hit = object()
    observed = []

    class Dialog:
        def __init__(self, *args):
            observed.append(args)
            self.selected_result = hit

        def ShowModal(self):
            return wx.ID_OK

        def Destroy(self):
            observed.append("destroyed")

    monkeypatch.setattr(calendar_search_ui, "CalendarSearchDialog", Dialog)
    parent, store = object(), object()
    result = calendar_search_ui.open_search(parent, store, "data", "Local",
                                            date(2026, 12, 12), session=("u", "p"))
    assert result is hit
    assert observed[0][:5] == (parent, store, "data", "Local", date(2026, 12, 12))
    assert observed[-1] == "destroyed"


def test_key_navigation_selects_result(app, monkeypatch):
    dialog = dialog_for(app, source="Local")
    try:
        dialog.on_search(None)
        endings = []
        monkeypatch.setattr(dialog, "EndModal", endings.append)
        event = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
        event.SetKeyCode(wx.WXK_RETURN)
        dialog.results.GetEventHandler().ProcessEvent(event)
        assert endings == [wx.ID_OK]
        assert dialog.selected_result.item.event_id == "local"
    finally:
        dialog.Destroy()


def test_f1_topics_cover_controls_and_do_not_expose_search_data(app, monkeypatch):
    dialog = dialog_for(app, source="Local")
    try:
        dialog.query.SetValue("private query")
        controls = (dialog.query, dialog.source, dialog.start, dialog.end, dialog.search_button,
                    dialog.results, dialog.status, dialog.open_button, dialog.cancel_button)
        assert all(context_help.context_help_for(dialog, control)
                   != dialog._context_help_fallback for control in controls)
        assert "do not store descriptions or participants" in context_help.context_help_for(
            dialog, dialog.query
        )
        assert "unsupported" in dialog._context_help_fallback
        assert "Press Enter" in context_help.context_help_for(dialog, dialog.results)
        assert "does not edit" in context_help.context_help_for(dialog, dialog.open_button)
        assert "private query" not in repr(dialog._context_help_topics)
        shown = []
        monkeypatch.setattr(context_help, "show_context_help", lambda window: shown.append(window))
        event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
        event.SetKeyCode(wx.WXK_F1)
        dialog.GetEventHandler().ProcessEvent(event)
        assert shown == [dialog]
        assert dialog.query.GetValue() == "private query"
    finally:
        dialog.Destroy()


@pytest.mark.parametrize(("outcome", "expected"), [
    ("hit", "results"), ("empty", "query"), ("error", "status"),
])
def test_focus_during_and_after_cloud_search(app, monkeypatch, outcome, expected):
    started, release = threading.Event(), threading.Event()
    item = AgendaItem("iCloud", "id", "Meeting", date(2026, 12, 12),
                      date(2026, 12, 13), {})
    hit = calendar_search.SearchHit(item, frozenset({"title"}), frozenset())

    def search(_store, _text, **_kwargs):
        started.set()
        assert release.wait(5)
        if outcome == "error":
            raise RuntimeError("private secret")
        return calendar_search.SearchReport((hit,) if outcome == "hit" else (), frozenset())

    monkeypatch.setattr(calendar_search, "search_events", search)
    dialog = dialog_for(app, source="iCloud")
    focus = []
    monkeypatch.setattr(dialog.status, "SetFocus", lambda: focus.append("status"))
    monkeypatch.setattr(dialog.status, "HasFocus", lambda: True)
    monkeypatch.setattr(dialog.results, "SetFocus", lambda: focus.append("results"))
    monkeypatch.setattr(dialog.query, "SetFocus", lambda: focus.append("query"))
    enable = dialog._enable_search

    def checked_enable(enabled):
        if not enabled:
            assert focus == ["status"]
            assert dialog.status.IsEnabled()
        enable(enabled)

    monkeypatch.setattr(dialog, "_enable_search", checked_enable)
    try:
        dialog.on_search(None)
        assert started.wait(5)
        assert not dialog.search_button.IsEnabled()
        assert dialog.status.IsEnabled() and not dialog.status.IsEditable()
        release.set()
        wait_for(app, lambda: dialog.search_button.IsEnabled())
        assert focus == ["status", expected]
        if outcome == "error":
            assert "could not be searched" in dialog.status.GetValue()
            assert "private secret" not in dialog.status.GetValue()
    finally:
        release.set()
        dialog.Destroy()


def test_completion_does_not_steal_focus_when_user_moves_away(app, monkeypatch):
    from concurrent.futures import Future

    dialog = dialog_for(app, source="iCloud")
    focused = []
    monkeypatch.setattr(dialog.status, "HasFocus", lambda: False)
    monkeypatch.setattr(dialog.query, "SetFocus", lambda: focused.append("query"))
    future = Future()
    future.set_result(calendar_search.SearchReport((), frozenset()))
    try:
        dialog._cloud_done(future, "meeting", date(2026, 12, 12), date(2026, 12, 12),
                           [], 0, False)
        assert not focused
    finally:
        dialog.Destroy()


def test_long_date_range_and_truncation_are_disclosed(app, monkeypatch):
    seen = []

    def search(_store, _text, **kwargs):
        seen.append((kwargs["start_date"], kwargs["end_date"]))
        return calendar_search.SearchReport((), frozenset(), truncated_recurrences=1)

    monkeypatch.setattr(calendar_search, "search_events", search)
    dialog = dialog_for(app, source="iCloud")
    try:
        dialog.end.SetValue("2036-12-12")
        dialog.on_search(None)
        wait_for(app, lambda: dialog.search_button.IsEnabled())
        assert seen == [(date(2026, 12, 12), date(2036, 12, 12))]
        assert "1 recurring resources were truncated" in dialog.status.GetValue()
    finally:
        dialog.Destroy()


def test_close_during_network_search_discards_late_result(app, monkeypatch):
    started, release, finished = threading.Event(), threading.Event(), threading.Event()

    def search(_store, _text, **_kwargs):
        started.set()
        assert release.wait(5)
        finished.set()
        return calendar_search.SearchReport((), frozenset())

    monkeypatch.setattr(calendar_search, "search_events", search)
    dialog = dialog_for(app, source="iCloud", session=("person", "secret"))
    try:
        dialog.on_search(None)
        assert started.wait(5)
        dialog.Destroy()
        assert dialog._session is None
        release.set()
        wait_for(app, finished.is_set)
        app.Yield()
        assert dialog._closed
    finally:
        release.set()
        if not dialog._closed:
            dialog.Destroy()
