#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
app="$scratch/MenuChecks.app"
mkdir -p "$app/Contents/MacOS"
cat > "$app/Contents/Info.plist" <<'PLIST'
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>online.techopolis.Perspective-Meetings.MenuChecks</string>
<key>CFBundleExecutable</key><string>MenuChecks</string>
<key>CFBundlePackageType</key><string>APPL</string>
</dict></plist>
PLIST
xcrun swiftc -D MEETING_TESTS Tests/TestSystem.swift \
    "Perspective Meetings/"{Item,Folder,MeetingArchive,MeetingIntents,MeetingScreen,Schedule,MeetingCommand,LibraryActions}.swift \
    Tests/MenuChecks.swift -o "$app/Contents/MacOS/MenuChecks"
open -n -W --stdout "$scratch/result" --stderr "$scratch/errors" "$app"
cat "$scratch/result"
grep -q 'stale action passed' "$scratch/result" || { cat "$scratch/errors"; exit 1; }
