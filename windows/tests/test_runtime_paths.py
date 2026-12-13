import sys

import pytest

from perspective_meetings import runtime_paths


def test_source_and_installed_use_localappdata_not_cwd(tmp_path, monkeypatch):
    executable_dir = tmp_path / "installed"
    executable_dir.mkdir()
    (tmp_path / runtime_paths.PORTABLE_MARKER).touch()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "executable", str(executable_dir / "app.exe"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert runtime_paths.edition() == "installed"
    assert runtime_paths.meeting_database_path() == (
        tmp_path / "local" / "Perspective Meetings" / "meetings.sqlite3"
    )
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert runtime_paths.edition() == "installed"


def test_portable_marker_is_adjacent_to_frozen_executable(tmp_path, monkeypatch):
    executable_dir = tmp_path / "portable"
    executable_dir.mkdir()
    (executable_dir / runtime_paths.PORTABLE_MARKER).touch()
    monkeypatch.setattr(sys, "executable", str(executable_dir / "app.exe"))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    assert runtime_paths.edition() == "portable"
    assert runtime_paths.meeting_database_path() == executable_dir / "data" / "meetings.sqlite3"
    monkeypatch.setattr(sys, "frozen", False)
    assert runtime_paths.edition() == "installed"


def test_portable_unwritable_fails_without_fallback(tmp_path, monkeypatch):
    (tmp_path / runtime_paths.PORTABLE_MARKER).touch()
    monkeypatch.setattr(sys, "executable", str(tmp_path / "app.exe"))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "elsewhere"))

    def deny_write(*args, **kwargs):
        raise PermissionError("access denied")

    monkeypatch.setattr(runtime_paths.tempfile, "TemporaryFile", deny_write)
    with pytest.raises(OSError, match="Move the entire portable folder"):
        runtime_paths.meeting_database_path()
    assert not (tmp_path / "elsewhere").exists()


def test_installed_requires_localappdata(monkeypatch):
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    with pytest.raises(RuntimeError, match="LOCALAPPDATA"):
        runtime_paths.meeting_database_path()


def test_marker_must_be_a_file(tmp_path, monkeypatch):
    (tmp_path / runtime_paths.PORTABLE_MARKER).mkdir()
    monkeypatch.setattr(sys, "executable", str(tmp_path / "app.exe"))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert runtime_paths.edition() == "installed"
