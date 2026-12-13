import os
from pathlib import Path
import subprocess
import sys

import pytest


pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows batch launcher")


def test_launcher_uses_source_directory_from_another_working_directory(tmp_path):
    source = Path(__file__).resolve().parents[1]
    marker = tmp_path / "working-directory.txt"
    (tmp_path / "python.cmd").write_text(
        '@echo off\r\nif "%1"=="-m" cd > "%LAUNCHER_TEST_MARKER%"\r\nexit /b 0\r\n',
        encoding="ascii",
    )
    env = os.environ.copy()
    env["PATH"] = str(tmp_path) + os.pathsep + env["PATH"]
    env["LAUNCHER_TEST_MARKER"] = str(marker)
    result = subprocess.run(
        [env["COMSPEC"], "/d", "/c", str(source / "run.bat")],
        cwd=tmp_path, env=env, input="\n", text=True, capture_output=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert Path(marker.read_text().strip()) == source


def test_launcher_explains_missing_wxpython(tmp_path):
    source = Path(__file__).resolve().parents[1]
    (tmp_path / "python.cmd").write_text(
        '@echo off\r\nif "%~2"=="import wx" exit /b 1\r\nexit /b 0\r\n',
        encoding="ascii",
    )
    env = os.environ.copy()
    env["PATH"] = str(tmp_path) + os.pathsep + env["PATH"]
    result = subprocess.run(
        [env["COMSPEC"], "/d", "/c", str(source / "run.bat")],
        cwd=tmp_path, env=env, input="\n", text=True, capture_output=True, timeout=30,
    )
    assert result.returncode == 1
    assert "wxPython could not be loaded" in result.stdout


def test_launcher_uses_python_launcher_when_python_is_not_on_path(tmp_path):
    source = Path(__file__).resolve().parents[1]
    marker = tmp_path / "working-directory.txt"
    (tmp_path / "py.cmd").write_text(
        '@echo off\r\nif "%2"=="-m" cd > "%LAUNCHER_TEST_MARKER%"\r\nexit /b 0\r\n',
        encoding="ascii",
    )
    env = os.environ.copy()
    env["PATH"] = str(tmp_path) + os.pathsep + str(Path(env["SYSTEMROOT"]) / "System32")
    env["LAUNCHER_TEST_MARKER"] = str(marker)
    result = subprocess.run(
        [env["COMSPEC"], "/d", "/c", str(source / "run.bat")],
        cwd=tmp_path, env=env, input="\n", text=True, capture_output=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert Path(marker.read_text().strip()) == source
