# Windows release build groundwork

The build script produces **unsigned development builds**, not a production
release pipeline. An owner may sign a test build afterward; a signature does
not mean it has passed release acceptance. There is no configured trusted
update feed or update installation.
Update-check and staging code is groundwork only. The release
owner must supply a reviewed, pinned build environment, sign the executable and
installer with their own approved Authenticode process, verify signatures and
hashes, and perform clean-machine, upgrade and accessibility acceptance tests
before publication. Never place signing credentials in the source or artifacts.
The installer script has compiled with Inno Setup 6.0.5, but installation,
uninstallation and upgrade behavior still need isolated-machine testing.
The provided build packages unsigned executables: for release, sign and verify
the executable in the one-folder tree first, then rebuild the ZIP and installer
from that signed tree, sign the installer, and verify the resulting artifacts.
Do not merely sign the installer around an unsigned executable. That handoff is
external to this script; its `UNSIGNED` outputs must not be published as signed.

## Prerequisites and build

Use Windows with a supported Python (3.10 or later), wxPython, its numpy
dependency, tzdata, msal, requests, pywin32, google-auth, caldav, icalendar,
recurring-ical-events, vobject, PyInstaller and their dependencies in the **same**
environment. Install or provision them separately; this script never downloads
anything. For an installer, install Inno Setup 6 separately and put `ISCC.exe`
on PATH or pass its full path. The Python and package distributions must include
their license files. Pin and audit exact versions for a release; the project
currently does not provide a release lock file. The supplied
`perspective_meetings\assets\perspective-meetings.ico` is required. PNG and ICO
files in that directory are included in PyInstaller's internal
`perspective_meetings\assets` package directory for runtime lookup, and in
`assets` beside the executable.

From `windows`:

```powershell
python packaging\build.py --output packaging\build-output
python packaging\build.py --output packaging\installer-output --installer --iscc "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
```

Each output directory must not already exist. The script fails if prerequisites
are missing and never removes or overwrites an existing output. It produces a
PyInstaller one-folder build in `dist\Perspective Meetings`, a self-contained
portable ZIP, and, when requested, a per-user Inno Setup installer. Files under
`work` and `portable` are build intermediates. License notices for the app,
Python, wxPython, numpy, PyInstaller and distributions detected in PyInstaller's
analysis are included with both editions. Build in an isolated environment to
avoid unintentionally bundling unrelated installed packages, and review all
third-party attribution and dependency licenses before publishing.

The installed/source edition uses `%LOCALAPPDATA%\Perspective Meetings`.
Only a frozen executable with `perspective-meetings.portable` **beside the
executable** selects portable mode; the working directory is irrelevant. The
portable `data` directory is created beside the executable and tested for
write access. If that fails, the app reports an error rather than writing
elsewhere; move the whole extracted folder to a writable location and retry.
Core portable use does not require installation or registry registration.

## Data and upgrades

The installer installs for the current user, makes a Start menu shortcut, and
offers an optional desktop shortcut. It does not replace the per-user database.
Uninstall retains it by default. Interactive uninstall separately asks twice
before deleting the current user's known meeting and calendar database files;
other files and backups are not removed. Silent uninstall always retains data.
Close the app before upgrading or uninstalling. Outlook's protected token cache
and preferences are retained even when database deletion is selected; use
Outlook's Disconnect command before uninstalling to remove local tokens.

For a portable upgrade, close the app and copy the entire `data` directory to a
secure backup: it can contain private links and calendar information and is not
encrypted. Extract the new ZIP to a **new** folder, verify it, then copy your
backed-up `data` into that folder without overwriting unrelated files. Keep the
old folder and backup until the new version is verified. Do not copy a portable
marker into an installed edition or install over a portable directory. No
automatic backup, migration, update verification or rollback is provided.
