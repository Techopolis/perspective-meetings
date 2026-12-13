"""Build unsigned Windows one-folder, portable ZIP and optional installer."""

import argparse
import ast
import importlib.metadata
import importlib.util
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

WINDOWS = Path(__file__).resolve().parents[1]
PACKAGING = Path(__file__).resolve().parent
NAME = "Perspective Meetings"
MARKER = "perspective-meetings.portable"


def require_licenses(destination, analysis_path):
    destination.mkdir()
    shutil.copy2(WINDOWS.parent / "LICENSE", destination / "Perspective-Meetings-MIT.txt")
    python_license = Path(sys.base_prefix) / "LICENSE.txt"
    if not python_license.is_file():
        raise RuntimeError(f"Python license not found: {python_license}")
    shutil.copy2(python_license, destination / "Python-LICENSE.txt")
    analysis = ast.literal_eval(analysis_path.read_text(encoding="utf-8"))
    module_names = {
        entry[0].split(".")[0]
        for section in analysis if isinstance(section, list)
        for entry in section
        if isinstance(entry, tuple) and len(entry) >= 3 and isinstance(entry[0], str)
    }
    distribution_map = importlib.metadata.packages_distributions()
    packages = {"wxPython", "numpy", "PyInstaller", "altgraph", "pyinstaller-hooks-contrib"}
    packages.update(
        name for module in module_names for name in distribution_map.get(module, [])
    )
    for package in sorted(packages):
        # The project license is already copied above, including for editable installs.
        if package.lower().replace("_", "-") == "perspective-meetings-windows":
            continue
        dist = importlib.metadata.distribution(package)
        files = dist.files or []
        licenses = [
            f for f in files
            if ("license" in str(f).lower() or "copying" in str(f).lower())
            and (".dist-info" in str(f).lower() or str(f).lower().startswith("wx/"))
        ]
        if not licenses:
            raise RuntimeError(f"No installed license files found for {package}")
        package_dir = destination / f"{dist.metadata['Name']}-{dist.version}"
        for item in licenses:
            source = Path(dist.locate_file(item))
            if source.is_file():
                target = package_dir / Path(*item.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True,
                        help="new, nonexistent output directory")
    parser.add_argument("--installer", action="store_true", help="also compile Inno Setup installer")
    parser.add_argument("--iscc", help="path to ISCC.exe (defaults to PATH)")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("A Windows Python interpreter is required.")
    if importlib.util.find_spec("PyInstaller") is None:
        parser.error("PyInstaller is missing from this Python environment.")
    if importlib.util.find_spec("wx") is None or importlib.util.find_spec("numpy") is None:
        parser.error("wxPython and numpy must be installed in this Python environment.")
    if importlib.util.find_spec("tzdata") is None:
        parser.error("tzdata is required to package calendar time-zone support.")
    if any(importlib.util.find_spec(name) is None for name in ("msal", "requests", "win32crypt")):
        parser.error("msal, requests and pywin32 are required to package Outlook support.")
    if (importlib.util.find_spec("google") is None
            or importlib.util.find_spec("google.oauth2") is None):
        parser.error("google-auth is required to package Google Calendar support.")
    if any(importlib.util.find_spec(name) is None for name in
           ("caldav", "icalendar", "recurring_ical_events", "vobject", "niquests")):
        parser.error("caldav, icalendar, recurring-ical-events, vobject and niquests "
                     "are required to package iCloud support.")
    assets = WINDOWS / "perspective_meetings" / "assets"
    icon = assets / "perspective-meetings.ico"
    if not icon.is_file():
        parser.error(f"Application icon is missing: {icon}")
    asset_files = sorted(p for p in assets.iterdir() if p.is_file() and p.suffix.lower() in {".ico", ".png"})
    iscc = args.iscc or shutil.which("ISCC.exe")
    if args.installer and (not iscc or not Path(iscc).is_file()):
        parser.error("Inno Setup ISCC.exe is required; pass --iscc or add it to PATH.")
    output = args.output.resolve()
    if output.exists():
        parser.error(f"Output already exists; choose a fresh directory: {output}")
    output.mkdir(parents=True)

    module = ast.parse((WINDOWS / "perspective_meetings" / "__init__.py").read_text(encoding="utf-8"))
    app_version = next(
        ast.literal_eval(node.value)
        for node in module.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "__version__" for target in node.targets)
    )
    command = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir", "--windowed",
        "--name", NAME, "--icon", str(icon), "--paths", str(WINDOWS),
        "--distpath", str(output / "dist"), "--workpath", str(output / "work"),
        "--specpath", str(output / "work"), "--collect-all", "tzdata",
        "--collect-submodules", "caldav", "--collect-submodules", "niquests",
        "--collect-submodules", "recurring_ical_events",
    ]
    for package in ("urllib3", "urllib3_future"):
        if importlib.util.find_spec(package) is not None:
            command.extend(["--collect-submodules", package])
    for asset in asset_files:
        command.extend(["--add-data", f"{asset};perspective_meetings\\assets"])
    command.append(str(PACKAGING / "launcher.py"))
    subprocess.run(command, check=True, cwd=WINDOWS)
    application = output / "dist" / NAME
    (application / "assets").mkdir()
    for asset in asset_files:
        shutil.copy2(asset, application / "assets" / asset.name)
    require_licenses(application / "licenses", output / "work" / NAME / "Analysis-00.toc")
    for filename in ("USER-GUIDE.md", "WHATS-NEW.md", "RELEASE-NOTES.md"):
        shutil.copy2(WINDOWS / filename, application / filename)
    (application / "packaging").mkdir()
    shutil.copy2(PACKAGING / "README.md", application / "packaging" / "README.md")

    portable_root = output / "portable"
    portable_app = portable_root / NAME
    shutil.copytree(application, portable_app)
    (portable_app / MARKER).write_text("Portable edition\n", encoding="utf-8")
    (portable_app / "data").mkdir()
    (portable_app / "data" / "README.txt").write_text(
        "Private local data is stored here. Back up this folder securely before upgrading.\n",
        encoding="utf-8",
    )
    archive = output / f"Perspective-Meetings-{app_version}-portable-UNSIGNED.zip"
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED) as zf:
        for item in sorted(portable_app.rglob("*")):
            if item.is_file():
                zf.write(item, item.relative_to(portable_root))
    if args.installer:
        subprocess.run([
            str(iscc), f"/DAppSource={application}", f"/DAppVersion={app_version}",
            f"/DOutputDir={output}", str(PACKAGING / "installer.iss"),
        ], check=True, cwd=WINDOWS)
    print(f"Unsigned build artifacts: {output}")


if __name__ == "__main__":
    main()
