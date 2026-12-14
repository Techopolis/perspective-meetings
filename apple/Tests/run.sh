#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
export CLANG_MODULE_CACHE_PATH="$scratch/modules"
xcrun swiftc Tests/{LegacyItem,Seed}.swift -o "$scratch/seed"
xcrun swiftc Tests/V12/*.swift -o "$scratch/seed12"
xcrun swiftc -D MEETING_TESTS Tests/TestSystem.swift "Perspective Meetings/"{Item,Folder,MeetingArchive,MeetingIntents,MeetingScreen,Schedule,CalendarFile,AppleBackup,WindowsBackup,ContactExport,CalendarStore,Reminders}.swift Tests/Checks.swift -o "$scratch/check"
"$scratch/seed" "$scratch/default.store"
"$scratch/seed12" "$scratch/old.store"
"$scratch/check" "$scratch/default.store" "$scratch/old.store"
if [[ -n "${WINDOWS_REFERENCE:-}" ]]; then
    python3 -B Tests/interop.py "$scratch" write
    "$scratch/check" "$scratch/default.store" "$scratch/old.store" "$scratch"
    python3 -B Tests/interop.py "$scratch" read
fi
