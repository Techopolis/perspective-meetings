#!/bin/bash
# Local ad hoc build for testing. No CloudKit or App Store signing.
set -euo pipefail
cd "$(dirname "$0")"
build="${1:-$PWD/build/Portable}"
xcodebuild -project "Perspective Meetings.xcodeproj" -scheme "Perspective Meetings" \
  -configuration Debug -destination "generic/platform=macOS" -derivedDataPath "$build" \
  PRODUCT_BUNDLE_IDENTIFIER=online.techopolis.Perspective-Meetings.Portable \
  CODE_SIGN_STYLE=Manual DEVELOPMENT_TEAM= CODE_SIGN_IDENTITY=- \
  CODE_SIGN_ENTITLEMENTS=Portable.entitlements \
  SWIFT_ACTIVE_COMPILATION_CONDITIONS='$(inherited) LOCAL_MEETINGS PORTABLE_MEETINGS' build
codesign --verify --strict "$build/Build/Products/Debug/Perspective Meetings.app"
