#!/usr/bin/env bash
# Rehearse a restore: open the newest snapshot in a scratch directory and check
# that it is intact and holds the same rows as the live database.
#
# A backup nobody has restored is a hope, not a backup. This checks the snapshot
# itself (integrity, then row counts for the board tables) and never touches the
# live file.
#
# Usage: restore-check.sh [--file SNAPSHOT]
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
live="${WINNIE_DB:-$root/data/winnie.db}"
backup_dir="${WINNIE_BACKUP_DIR:-$HOME/.cache/winnie-backup}"
snapshot=""

while [ $# -gt 0 ]; do
	case "$1" in
	--file) snapshot="$2"; shift 2 ;;
	*) echo "usage: $0 [--file SNAPSHOT]" >&2; exit 2 ;;
	esac
done

if [ -z "$snapshot" ]; then
	snapshot="$(find "$backup_dir" -mindepth 2 -maxdepth 2 -name winnie.db -printf '%T@ %p\n' 2>/dev/null |
		sort -n | tail -1 | cut -d' ' -f2-)"
fi
[ -n "$snapshot" ] && [ -f "$snapshot" ] || { echo "no snapshot found under $backup_dir" >&2; exit 1; }

scratch="$(mktemp -d)"
trap 'rm -rf -- "$scratch"' EXIT
cp -- "$snapshot" "$scratch/winnie.db"

counts() {
	sqlite3 "$1" <<'SQL'
SELECT 'projects', COUNT(*) FROM projects;
SELECT 'project_tasks', COUNT(*) FROM project_tasks;
SELECT 'project_labels', COUNT(*) FROM project_labels;
SELECT 'project_task_labels', COUNT(*) FROM project_task_labels;
SELECT 'project_task_comments', COUNT(*) FROM project_task_comments;
SQL
}

integrity="$(sqlite3 "$scratch/winnie.db" 'PRAGMA integrity_check;')"
if [ "$integrity" != "ok" ]; then
	echo "FAIL integrity_check: $integrity" >&2
	exit 1
fi
echo "integrity: ok"

failed=0
while IFS='|' read -r table rows; do
	live_rows="$(sqlite3 "$live" "SELECT COUNT(*) FROM $table;")"
	if [ "$rows" = "$live_rows" ]; then
		printf '  ok        %-12s %s\n' "$table" "$rows"
	else
		printf '  MISMATCH  %-12s snapshot=%s live=%s\n' "$table" "$rows" "$live_rows"
		failed=1
	fi
done < <(counts "$scratch/winnie.db")

echo "snapshot: $snapshot"
exit "$failed"
