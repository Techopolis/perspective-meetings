#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
xcodebuild -project "Perspective Meetings.xcodeproj" -scheme "Perspective Meetings" \
  -configuration Debug -destination "generic/platform=iOS Simulator" \
  -derivedDataPath "$PWD/build" CODE_SIGNING_ALLOWED=NO \
  PRODUCT_BUNDLE_IDENTIFIER=online.techopolis.Perspective-Meetings.Local \
  SWIFT_ACTIVE_COMPILATION_CONDITIONS='$(inherited) LOCAL_MEETINGS' build
