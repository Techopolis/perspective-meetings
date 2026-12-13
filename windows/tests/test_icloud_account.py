import os

import pytest

from perspective_meetings.icloud_account import ICloudAccountError, ICloudAccountStore

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI")


def test_account_is_protected_and_password_can_be_forgotten(tmp_path):
    store = ICloudAccountStore(tmp_path)
    assert store.load() is None
    store.save(" user@example.test ", "test-app-password")
    assert store.load() == {"email": "user@example.test", "password": "test-app-password"}
    assert b"test-app-password" not in store.path.read_bytes()
    store.save("user@example.test")
    assert store.load() == {"email": "user@example.test", "password": ""}
    store.clear()
    assert store.load() is None


def test_invalid_saved_account_is_not_replaced(tmp_path):
    store = ICloudAccountStore(tmp_path)
    store.cache.save({"email": "user@example.test"})
    before = store.path.read_bytes()
    with pytest.raises(ICloudAccountError, match="invalid"):
        store.load()
    assert store.path.read_bytes() == before


def test_account_settings_remembers_password_only_when_checked(tmp_path, monkeypatch):
    wx = pytest.importorskip("wx")
    from perspective_meetings.icloud_account_ui import ICloudAccountDialog

    app = wx.GetApp() or wx.App(False)
    dialog = ICloudAccountDialog(None, tmp_path)
    try:
        finished = []
        monkeypatch.setattr(dialog, "EndModal", finished.append)
        dialog.email.SetValue("person@example.test")
        dialog.password.SetValue("app-password")
        dialog.on_save(None)
        assert dialog.store.load() == {"email": "person@example.test", "password": ""}
        dialog.password.SetValue("app-password")
        dialog.remember.SetValue(True)
        dialog.on_save(None)
        assert dialog.store.load()["password"] == "app-password"
        assert finished == [wx.ID_OK, wx.ID_OK]
    finally:
        dialog.Destroy()
        del app


def test_unreadable_portable_account_can_be_removed_after_confirmation(tmp_path, monkeypatch):
    wx = pytest.importorskip("wx")
    from perspective_meetings.icloud_account_ui import ICloudAccountDialog

    app = wx.GetApp() or wx.App(False)
    path = tmp_path / "icloud-account.dpapi"
    path.write_bytes(b"not readable on this computer")
    dialog = ICloudAccountDialog(None, tmp_path)
    try:
        assert not dialog.save.IsEnabled()
        assert path.exists()
        monkeypatch.setattr(wx, "MessageBox", lambda *_args, **_kwargs: wx.YES)
        dialog.on_forget(None)
        assert not path.exists()
        assert dialog.save.IsEnabled()
        assert "removed" in dialog.error.GetValue()
    finally:
        dialog.Destroy()
        del app


def test_saved_password_is_retained_only_for_the_same_account(tmp_path, monkeypatch):
    wx = pytest.importorskip("wx")
    from perspective_meetings.icloud_account_ui import ICloudAccountDialog

    app = wx.GetApp() or wx.App(False)
    store = ICloudAccountStore(tmp_path)
    store.save("person@example.test", "existing-app-password")
    dialog = ICloudAccountDialog(None, tmp_path)
    try:
        finished, messages = [], []
        monkeypatch.setattr(dialog, "EndModal", finished.append)
        monkeypatch.setattr(wx, "MessageBox", lambda message, *_args: messages.append(message))
        dialog.on_save(None)
        assert store.load()["password"] == "existing-app-password"
        dialog.email.SetValue("different@example.test")
        dialog.on_save(None)
        assert messages and "password" in messages[0].lower()
        assert store.load()["email"] == "person@example.test"
        assert finished == [wx.ID_OK]
    finally:
        dialog.Destroy()
        del app
