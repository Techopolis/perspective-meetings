@echo off
setlocal
cd /d "%~dp0"
if errorlevel 1 (
    echo Could not open the Perspective Meetings source directory.
    pause
    exit /b 1
)

set "runner="
where python >nul 2>&1
if not errorlevel 1 (
    call python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
    if not errorlevel 1 set "runner=python"
)
if not defined runner (
    where py >nul 2>&1
    if not errorlevel 1 (
        call py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
        if not errorlevel 1 set "runner=py -3"
    )
)
if not defined runner (
    echo Python 3.10 or later could not be started. Install Python and add it or the py launcher to PATH.
    pause
    exit /b 1
)
call %runner% -c "import wx" >nul 2>&1
if errorlevel 1 (
    echo wxPython could not be loaded. From this directory, run:
    echo     %runner% -m pip install -e .
    echo For details, run: %runner% -c "import wx"
    pause
    exit /b 1
)

call %runner% -m perspective_meetings
set "result=%errorlevel%"
if not "%result%"=="0" (
    echo Perspective Meetings exited with an error.
    pause
)
exit /b %result%
