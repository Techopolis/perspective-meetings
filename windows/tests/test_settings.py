import json

import pytest

from perspective_meetings.settings import (
    Preferences,
    load_preferences,
    save_preferences,
)


def test_preferences_default_and_persist_without_enabling_tray_implicitly(tmp_path):
    path = tmp_path / "preferences.json"
    assert load_preferences(path) == Preferences()
    saved = Preferences(tray_enabled=True, close_to_tray=True)
    save_preferences(path, saved)
    assert load_preferences(path) == saved


def test_legacy_preferences_upgrade_with_new_opt_ins_disabled(tmp_path):
    path = tmp_path / "preferences.json"
    legacy = {
        "tray_enabled": True,
        "close_to_tray": True,
        "minimize_to_tray": False,
    }
    path.write_text(json.dumps(legacy), encoding="utf-8")

    preferences = load_preferences(path)
    assert preferences == Preferences(tray_enabled=True, close_to_tray=True)
    assert json.loads(path.read_text(encoding="utf-8")) == legacy

    save_preferences(path, preferences)
    upgraded = json.loads(path.read_text(encoding="utf-8"))
    assert upgraded == {
        **legacy,
        "start_at_sign_in": False,
        "reminder_notifications": False,
        "date_format": "windows",
    }
    assert load_preferences(path) == preferences


def test_startup_preferences_gain_opt_in_notifications_default(tmp_path):
    path = tmp_path / "preferences.json"
    path.write_text(json.dumps({
        "tray_enabled": False,
        "close_to_tray": False,
        "minimize_to_tray": False,
        "start_at_sign_in": True,
    }), encoding="utf-8")
    assert load_preferences(path) == Preferences(start_at_sign_in=True)


def test_invalid_preferences_are_reported_without_replacing_file(tmp_path):
    path = tmp_path / "preferences.json"
    original = json.dumps({"tray_enabled": "yes", "close_to_tray": False,
                           "minimize_to_tray": False})
    path.write_text(original, encoding="utf-8")
    with pytest.raises(ValueError, match="invalid"):
        load_preferences(path)
    assert path.read_text(encoding="utf-8") == original
    with pytest.raises(ValueError, match="Enable the tray"):
        Preferences(close_to_tray=True)


def test_unknown_preference_key_is_not_migrated_or_overwritten(tmp_path):
    path = tmp_path / "preferences.json"
    original = json.dumps({
        "tray_enabled": False,
        "close_to_tray": False,
        "minimize_to_tray": False,
        "unknown": True,
    })
    path.write_text(original, encoding="utf-8")
    with pytest.raises(ValueError, match="invalid"):
        load_preferences(path)
    assert path.read_text(encoding="utf-8") == original


def test_preferences_write_failure_preserves_existing_file(tmp_path, monkeypatch):
    path = tmp_path / "preferences.json"
    original = Preferences()
    save_preferences(path, original)
    monkeypatch.setattr("perspective_meetings.settings.os.replace",
                        lambda *_args: (_ for _ in ()).throw(OSError("injected")))
    with pytest.raises(OSError):
        save_preferences(path, Preferences(tray_enabled=True))
    assert load_preferences(path) == original
    assert sorted(item.name for item in tmp_path.iterdir()) == ["preferences.json"]


def test_startup_registration_is_per_user_reversible_and_restores_exact_value(
    monkeypatch,
):
    from perspective_meetings import settings

    class Key:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    class Registry:
        HKEY_CURRENT_USER = object()
        KEY_QUERY_VALUE = 1
        KEY_SET_VALUE = 2
        REG_SZ = 3

        def __init__(self):
            self.values = {}

        def OpenKey(self, *_args):
            if not self.values:
                raise FileNotFoundError
            return Key()

        def CreateKeyEx(self, *_args):
            return Key()

        def QueryValueEx(self, _key, _name):
            try:
                return self.values["Perspective Meetings"]
            except KeyError:
                raise FileNotFoundError from None

        def SetValueEx(self, _key, name, _reserved, value_type, value):
            self.values[name] = (value, value_type)

        def DeleteValue(self, _key, name):
            try:
                del self.values[name]
            except KeyError:
                raise FileNotFoundError from None

    registry = Registry()
    monkeypatch.setattr(settings, "_startup_registry", lambda: registry)
    original = ("existing command", 9)
    registry.values["Perspective Meetings"] = original

    snapshot = settings.get_startup_registration()
    settings.set_startup_registration(True)
    assert registry.values["Perspective Meetings"][1] == registry.REG_SZ
    settings.set_startup_registration(False)
    assert settings.get_startup_registration() is None
    settings.restore_startup_registration(snapshot)
    assert settings.get_startup_registration() == original


def test_startup_registration_fails_closed_when_unavailable(monkeypatch):
    from perspective_meetings import settings

    monkeypatch.setattr(
        settings, "_startup_registry",
        lambda: (_ for _ in ()).throw(OSError("unavailable")),
    )
    assert not settings.startup_registration_available()
    with pytest.raises(OSError, match="unavailable"):
        settings.set_startup_registration(True)


def test_source_startup_command_uses_explicit_quoted_project_path(
    tmp_path, monkeypatch
):
    from perspective_meetings import settings

    source_root = tmp_path / "Source Checkout" / "windows"
    package_dir = source_root / "perspective_meetings"
    package_dir.mkdir(parents=True)
    monkeypatch.setattr(settings, "__file__", str(package_dir / "settings.py"))
    executable = tmp_path / "Python Install" / "python.exe"
    monkeypatch.setattr(settings.sys, "executable", str(executable))
    monkeypatch.delattr(settings.sys, "frozen", raising=False)

    launch = (
        "import sys; "
        f"sys.path.insert(0, {str(source_root.resolve())!r}); "
        "from perspective_meetings.app import main; main()"
    )
    expected = settings.subprocess.list2cmdline([str(executable), "-c", launch])

    assert settings.startup_command() == expected
    assert "Source Checkout" in expected
    assert "perspective_meetings.app import main" in expected
    assert "-m perspective_meetings" not in expected
