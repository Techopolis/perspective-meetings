import sys
import threading

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows wx dialog")
wx = pytest.importorskip("wx")

from perspective_meetings.context_help import context_help_for
from perspective_meetings.updater import Release, UpdateChecker, UpdateError
from perspective_meetings.updater_ui import UpdateCheckDialog


@pytest.fixture
def app():
    return wx.GetApp() or wx.App(False)


def test_unconfigured_dialog_is_offline_and_has_help(app, monkeypatch):
    checker = UpdateChecker(feed_url=None, pinned_key=None, edition=None, channel=None)
    monkeypatch.setattr(checker, "check", lambda: pytest.fail("unexpected check"))
    dialog = UpdateCheckDialog(None, checker)
    try:
        assert "not configured" in dialog.details.GetValue()
        assert not dialog.check_button.IsEnabled()
        assert "review" in context_help_for(dialog, dialog.details)
        assert "contact" in context_help_for(dialog, dialog.check_button)
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_explicit_check_runs_off_ui_thread_and_displays_result(app):
    calls = []
    ui_thread = threading.get_ident()

    class Checker:
        def check_configuration(self):
            pass

        def check(self):
            assert threading.get_ident() != ui_thread
            calls.append(True)
            return Release("portable", "stable", "2.0", "42", "Synthetic notes",
                           "2099-01-01T00:00:00Z", "https://example.test/a",
                           123, "a" * 64)

    dialog = UpdateCheckDialog(None, Checker())
    try:
        assert not calls
        dialog.on_check(None)
        dialog._future.result(timeout=5)
        assert not dialog.check_button.IsEnabled()
        dialog._on_timer(None)
        text = dialog.details.GetValue()
        for expected in ("portable", "stable", "2.0", "42", "123", "Synthetic notes",
                         "not verify Authenticode"):
            assert expected in text
        assert dialog.check_button.IsEnabled()
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_closed_dialog_discards_background_result(app):
    started = threading.Event()
    release_worker = threading.Event()

    class Checker:
        def check_configuration(self):
            pass

        def check(self):
            started.set()
            assert release_worker.wait(5)
            return Release("portable", "stable", "2", "1", "", "2099-01-01T00:00:00Z",
                           "https://example.test/a", 1, "a" * 64)

    dialog = UpdateCheckDialog(None, Checker())
    try:
        dialog.on_check(None)
        assert started.wait(5)
        future = dialog._future
        dialog.on_close(None)
        release_worker.set()
        future.result(timeout=5)
        assert dialog._future is None
        assert not dialog._timer.IsRunning()
        dialog._on_timer(None)
        app.ProcessPendingEvents()
    finally:
        release_worker.set()


@pytest.mark.parametrize(("failure", "message"), [
    (UpdateError("Update metadata has expired."), "Update metadata has expired."),
    (ValueError("private secret"), "failed unexpectedly"),
])
def test_check_failures_are_reported_without_private_details(app, failure, message):
    class Checker:
        def check_configuration(self):
            pass

        def check(self):
            raise failure

    dialog = UpdateCheckDialog(None, Checker())
    try:
        dialog.on_check(None)
        with pytest.raises(type(failure)):
            dialog._future.result(timeout=5)
        dialog._on_timer(None)
        assert message in dialog.details.GetValue()
        assert "private" not in dialog.details.GetValue()
        assert dialog.check_button.IsEnabled()
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_worker_start_failure_is_reported(app, monkeypatch):
    class Checker:
        def check_configuration(self):
            pass

        def check(self):
            pytest.fail("worker should not start")

    class Executor:
        def __init__(self, **kwargs):
            pass

        def submit(self, check):
            raise RuntimeError("private thread error")

        def shutdown(self, **kwargs):
            pass

    monkeypatch.setattr("perspective_meetings.updater_ui.ThreadPoolExecutor", Executor)
    dialog = UpdateCheckDialog(None, Checker())
    try:
        dialog.on_check(None)
        assert "Could not start" in dialog.details.GetValue()
        assert dialog.check_button.IsEnabled()
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_monitor_start_failure_is_reported(app):
    class Checker:
        def check_configuration(self):
            pass

        def check(self):
            return None

    class Timer:
        def Start(self, interval):
            return False

        def Stop(self):
            pass

    dialog = UpdateCheckDialog(None, Checker())
    dialog._timer = Timer()
    try:
        dialog.on_check(None)
        assert "Could not monitor" in dialog.details.GetValue()
        assert dialog.check_button.IsEnabled()
        assert dialog._future is None
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()
