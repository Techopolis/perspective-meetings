"""Local, opt-in desktop preferences."""

import json
import os
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from .date_format import FORMATS


@dataclass(frozen=True)
class Preferences:
    tray_enabled: bool = False
    close_to_tray: bool = False
    minimize_to_tray: bool = False
    start_at_sign_in: bool = False
    reminder_notifications: bool = False
    date_format: str = "windows"

    def __post_init__(self):
        if any(type(value) is not bool for key, value in asdict(self).items()
               if key != "date_format"):
            raise ValueError("Preferences must contain true or false values.")
        if not isinstance(self.date_format, str) or self.date_format not in FORMATS:
            raise ValueError("Unrecognized calendar date format.")
        if not self.tray_enabled and (self.close_to_tray or self.minimize_to_tray):
            raise ValueError("Enable the tray icon before choosing tray behavior.")


def load_preferences(path: Path) -> Preferences:
    try:
        content = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return Preferences()
    except UnicodeError as exc:
        raise ValueError("Preferences are invalid. They were not changed.") from exc
    try:
        data = json.loads(content)
        legacy_keys = {"tray_enabled", "close_to_tray", "minimize_to_tray"}
        startup_keys = legacy_keys | {"start_at_sign_in"}
        notification_keys = startup_keys | {"reminder_notifications"}
        current_keys = set(asdict(Preferences()))
        if not isinstance(data, dict) or set(data) not in (
            legacy_keys, startup_keys, notification_keys, current_keys
        ):
            raise ValueError("Unrecognized preferences.")
        if set(data) == legacy_keys:
            data["start_at_sign_in"] = False
        data.setdefault("reminder_notifications", False)
        data.setdefault("date_format", "windows")
        return Preferences(**data)
    except (ValueError, TypeError, UnicodeError) as exc:
        raise ValueError("Preferences are invalid. They were not changed.") from exc


def save_preferences(path: Path, preferences: Preferences) -> None:
    payload = json.dumps(asdict(preferences), indent=2) + "\n"
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False,
            prefix=".preferences-", suffix=".tmp",
        ) as file:
            temporary = Path(file.name)
            file.write(payload)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


STARTUP_REGISTRY_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_VALUE_NAME = "Perspective Meetings"


def _startup_registry():
    if os.name != "nt":
        raise OSError("Start at sign-in is available only on Windows.")
    try:
        import winreg
    except ImportError as exc:
        raise OSError("Windows startup registration is unavailable.") from exc
    return winreg


def startup_registration_available() -> bool:
    try:
        _startup_registry()
    except OSError:
        return False
    return True


def startup_command() -> str:
    """Return a quoted per-user Run command independent of the current directory."""
    if getattr(sys, "frozen", False):
        command = [sys.executable]
    else:
        source_root = Path(__file__).resolve().parent.parent
        launch = (
            "import sys; "
            f"sys.path.insert(0, {str(source_root)!r}); "
            "from perspective_meetings.app import main; main()"
        )
        command = [sys.executable, "-c", launch]
    return subprocess.list2cmdline(command)


def get_startup_registration():
    """Snapshot this app's existing per-user Run value for transactional updates."""
    winreg = _startup_registry()
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, STARTUP_REGISTRY_KEY, 0, winreg.KEY_QUERY_VALUE
        ) as key:
            try:
                return winreg.QueryValueEx(key, STARTUP_VALUE_NAME)
            except FileNotFoundError:
                return None
    except FileNotFoundError:
        return None


def set_startup_registration(enabled: bool) -> None:
    """Create or remove only this application's per-user sign-in entry."""
    if type(enabled) is not bool:
        raise ValueError("Startup registration must be enabled or disabled.")
    winreg = _startup_registry()
    if enabled:
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, STARTUP_REGISTRY_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.SetValueEx(
                key, STARTUP_VALUE_NAME, 0, winreg.REG_SZ, startup_command()
            )
        return
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, STARTUP_REGISTRY_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            try:
                winreg.DeleteValue(key, STARTUP_VALUE_NAME)
            except FileNotFoundError:
                pass
    except FileNotFoundError:
        pass


def restore_startup_registration(snapshot) -> None:
    """Restore the exact prior value after a failed preference-file commit."""
    winreg = _startup_registry()
    if snapshot is None:
        set_startup_registration(False)
        return
    value, value_type = snapshot
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER, STARTUP_REGISTRY_KEY, 0, winreg.KEY_SET_VALUE
    ) as key:
        winreg.SetValueEx(key, STARTUP_VALUE_NAME, 0, value_type, value)
