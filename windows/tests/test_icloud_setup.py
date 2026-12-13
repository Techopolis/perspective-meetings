import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows wx shell")
wx = pytest.importorskip("wx")

from perspective_meetings import context_help
from perspective_meetings.icloud_setup import APPLE_ACCOUNT_URL, ICloudSetupDialog


def test_icloud_setup_opens_only_the_apple_account_site(monkeypatch):
    app = wx.GetApp() or wx.App(False)
    calls = []
    monkeypatch.setattr(wx, "LaunchDefaultBrowser", lambda url: calls.append(url) or True)
    dialog = ICloudSetupDialog(None)
    try:
        assert not dialog.instructions.IsEditable()
        assert "experimental" in dialog.instructions.GetValue()
        assert "not your main" in dialog.instructions.GetValue()
        assert "official Apple Account" in context_help.context_help_for(dialog, dialog.apple_button)
        dialog.on_open_account(None)
        assert calls == [APPLE_ACCOUNT_URL]
    finally:
        dialog.Destroy()
        del app


def test_browser_failure_is_reported(monkeypatch):
    app = wx.GetApp() or wx.App(False)
    monkeypatch.setattr(wx, "LaunchDefaultBrowser", lambda _url: False)
    errors = []
    monkeypatch.setattr(wx, "MessageBox", lambda *args: errors.append(args))
    dialog = ICloudSetupDialog(None)
    try:
        dialog.on_open_account(None)
        assert len(errors) == 1
        assert APPLE_ACCOUNT_URL in errors[0][0]
    finally:
        dialog.Destroy()
        del app
