#!/usr/bin/env bash
# Snapshot the application database (the task board lives in it).
#
# Uses SQLite's own backup API, not a file copy: a copy taken while the API has
# the database open can capture a torn write-ahead log and restore as a corrupt
# file. Prunes snapshots older than RETENTION_DAYS so the directory cannot grow
# without bound.
#
# Usage: backup-db.sh [--dir DIR] [--keep DAYS]
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
db="${WINNIE_DB:-$root/data/winnie.db}"
dest="${WINNIE_BACKUP_DIR:-$HOME/.cache/winnie-backup}"
keep="${WINNIE_BACKUP_KEEP_DAYS:-30}"

while [ $# -gt 0 ]; do
	case "$1" in
	--dir) dest="$2"; shift 2 ;;
	--keep) keep="$2"; shift 2 ;;
	*) echo "usage: $0 [--dir DIR] [--keep DAYS]" >&2; exit 2 ;;
	esac
done

[ -f "$db" ] || { echo "database not found: $db" >&2; exit 1; }
command -v sqlite3 >/dev/null || { echo "sqlite3 is required" >&2; exit 1; }

stamp="$(date +%Y%m%d-%H%M%S)"
target="$dest/$stamp"
mkdir -p "$target"
# .backup writes a consistent snapshot even with the service writing.
sqlite3 "$db" ".backup '$target/winnie.db'"
printf '%s\n' "$stamp" >"$target/STAMP"
echo "backup: $target/winnie.db ($(du -h "$target/winnie.db" | cut -f1))"

# Prune old snapshots. The newest one is never removed.
find "$dest" -mindepth 1 -maxdepth 1 -type d -mtime +"$keep" -print0 |
	while IFS= read -r -d '' old; do
		[ "$old" = "$target" ] && continue
		rm -rf -- "$old"
		echo "pruned: $old"
	done
