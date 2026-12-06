#!/usr/bin/env bash
# Report the debug APK after `make android`, and say whether this build wrote it.
#
# Gradle skips `packageDebug` when every input hashes the same, so an
# `UP-TO-DATE` build legitimately leaves the APK's mtime and size untouched.
# Without this note the closing `APK: /path` line names a file the build did not
# touch, which reads as "the build silently did nothing" (docs/LESSONS-android.md).
#
# Usage: scripts/report-apk.sh <apk-path> <mtime-before-build>
#
# The Makefile stats the APK before Gradle runs and passes that mtime in; `0`
# means the file did not exist yet, so anything there now was written by this
# build.

set -euo pipefail

APK="${1:?usage: report-apk.sh <apk-path> <mtime-before-build>}"
BEFORE="${2:?usage: report-apk.sh <apk-path> <mtime-before-build>}"

if [ ! -f "$APK" ]; then
	printf 'error: the build succeeded but did not produce an APK\n' >&2
	printf '       expected: %s\n' "$APK" >&2
	exit 1
fi

AFTER=$(stat -c %Y "$APK")
SIZE=$(numfmt --to=iec --suffix=B "$(stat -c %s "$APK")")
STAMP=$(date -d "@$AFTER" '+%Y-%m-%d %H:%M:%S')

if [ "$BEFORE" = "$AFTER" ]; then
	# No inputs changed, so Gradle skipped the task that writes this file. Say it
	# plainly: the APK below is the previous one, and its timestamp is honest.
	printf '\nAPK unchanged — nothing to package, so it was not rewritten: %s\n' "$APK"
	printf '  built %s, %s, sha256 %s\n' "$STAMP" "$SIZE" "$(sha256sum "$APK" | cut -d' ' -f1)"
	printf '  This is the same file as before this run: every Gradle task was up-to-date.\n'
else
	printf '\nAPK written by this run: %s\n' "$APK"
	printf '  built %s, %s, sha256 %s\n' "$STAMP" "$SIZE" "$(sha256sum "$APK" | cut -d' ' -f1)"
fi
