#!/usr/bin/env bash
# Snapshot the calendar store: what Radicale holds and what the bridge knows.
#
# The daily database snapshot does not cover this. The task board lives in
# `data/winnie.db`; the calendar lives in `~/.local/state/winnie/radicale` and
# the bridge's paired state in `data/schedule-sync`, so a database snapshot can
# be restored perfectly and still lose every calendar item.
#
# Consistency: Radicale writes each item through `os.replace` (see
# radicale/storage/multifilesystem/base.py `_atomic_write`), so a tar taken
# while it runs captures one whole version of each resource, never a half
# written one. The archive is a directory snapshot, not a transaction: an item
# added mid-tar can be missed. That is why the daily run is at 03:10, when
# nothing is editing the schedule.
#
# Excluded: `.Radicale.lock` (transient) and `.Radicale.cache` (derived sync
# tokens and history; a client without them does one full resync, which is
# correct, just slower).
#
# Usage: calendar-backup.sh [--dir DIR] [--keep DAYS] [--quiet]
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
radicale_dir="${WINNIE_RADICALE_STATE:-${XDG_STATE_HOME:-$HOME/.local/state}/winnie/radicale}"
sync_dir="${WINNIE_SCHEDULE_SYNC_STATE:-$root/data/schedule-sync}"
mirror_dir="$root/data/phone-calendar-sync"
pim_dir="$root/data/pim-sync"
phone_dir="$root/data/phone-sync"
device_dir="$root/data/phone-device-sync"
contacts_dir="$root/data/phone-contacts-sync"
dest="${WINNIE_BACKUP_DIR:-$HOME/.cache/winnie-backup}/calendar"
keep="${WINNIE_BACKUP_KEEP_DAYS:-30}"
quiet=0

while [ $# -gt 0 ]; do
	case "$1" in
	--dir) dest="$2"; shift 2 ;;
	--keep) keep="$2"; shift 2 ;;
	--quiet) quiet=1; shift ;;
	*) echo "usage: $0 [--dir DIR] [--keep DAYS] [--quiet]" >&2; exit 2 ;;
	esac
done

[ -d "$radicale_dir/collections" ] || {
	echo "no Radicale collections at $radicale_dir/collections" >&2
	exit 1
}

stamp="$(date +%Y%m%d-%H%M%S)"
target="$dest/$stamp"
mkdir -p "$target"

tar_args=(--create --gzip --file "$target/calendar.tar.gz"
	--exclude='.Radicale.lock' --exclude='.Radicale.cache')
for dir in "$radicale_dir" "$sync_dir" "$mirror_dir" "$pim_dir" "$phone_dir" \
	"$device_dir" "$contacts_dir"; do
	[ -d "$dir" ] || continue
	tar_args+=(-C "$(dirname "$dir")" "$(basename "$dir")")
done
tar "${tar_args[@]}"

# A backup nobody opened is a hope. Cheap checks now: the gzip stream is valid
# and the archive lists. The full rehearsal is calendar-restore-check.sh.
gzip -t "$target/calendar.tar.gz"
entries="$(tar -tzf "$target/calendar.tar.gz" | wc -l)"
ics="$(tar -tzf "$target/calendar.tar.gz" | grep -c '\.ics$' || true)"

manifest="$target/MANIFEST"
{
	printf 'created_at=%s\n' "$stamp"
	printf 'radicale_state=%s\n' "$radicale_dir"
	printf 'sync_state=%s\n' "$sync_dir"
	printf 'mirror_state=%s\n' "$mirror_dir"
	printf 'pim_state=%s\n' "$pim_dir"
	printf 'phone_state=%s\n' "$phone_dir"
	printf 'phone_device_state=%s\n' "$device_dir"
	printf 'phone_contacts_state=%s\n' "$contacts_dir"
	printf 'entries=%s\n' "$entries"
	printf 'calendar_items=%s\n' "$ics"
	printf 'size_bytes=%s\n' "$(stat -c %s "$target/calendar.tar.gz")"
} >"$manifest"

if [ "$quiet" -eq 0 ]; then
	echo "calendar backup: $target/calendar.tar.gz ($entries entries, $ics calendar item(s))"
fi

# Prune whole snapshots, never the one just written.
find "$dest" -mindepth 1 -maxdepth 1 -type d -mtime +"$keep" -print0 |
	while IFS= read -r -d '' old; do
		[ "$old" = "$target" ] && continue
		rm -rf -- "$old"
		[ "$quiet" -eq 0 ] && echo "pruned: $old"
	done
