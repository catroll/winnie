#!/usr/bin/env bash
# Rehearse a calendar restore: open the newest snapshot somewhere harmless and
# prove an event can be written and read back through a real Radicale.
#
# A backup that has never been restored is a hope. This extraction never touches
# the live store: everything happens in a scratch directory, and the scratch
# Radicale listens on a free loopback port with its own throwaway password. The
# production service is only *observed* (its final status line is printed) so a
# rehearsal cannot be mistaken for an outage.
#
# Checks, in order of how early they fail:
#   1. the gzip/tar stream is intact and lists;
#   2. the bridge's SQLite state passes `PRAGMA integrity_check`;
#   3. the calendar collection came back with its Radicale props;
#   4. a real Radicale serves the restored tree (PROPFIND 207);
#   5. an event round-trips: PUT 201, GET 200 with the same UID, DELETE 200;
#   6. every calendar item that was in the snapshot can be fetched.
#
# Usage: calendar-restore-check.sh [--file ARCHIVE]
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
dest="${WINNIE_BACKUP_DIR:-$HOME/.cache/winnie-backup}/calendar"
radicale_venv="${WINNIE_RADICALE_VENV:-${XDG_DATA_HOME:-$HOME/.local/share}/winnie/radicale-venv}"
archive=""

while [ $# -gt 0 ]; do
	case "$1" in
	--file) archive="$2"; shift 2 ;;
	*) echo "usage: $0 [--file ARCHIVE]" >&2; exit 2 ;;
	esac
done

if [ -z "$archive" ]; then
	archive="$(find "$dest" -mindepth 2 -maxdepth 2 -name calendar.tar.gz -printf '%T@ %p\n' 2>/dev/null |
		sort -n | tail -1 | cut -d' ' -f2-)"
fi
[ -n "$archive" ] && [ -f "$archive" ] || {
	echo "no snapshot found under $dest" >&2
	exit 1
}

fail() { echo "FAIL: $*" >&2; exit 1; }

scratch="$(mktemp -d)"
radicale_pid=""
cleanup() {
	[ -n "$radicale_pid" ] && kill "$radicale_pid" 2>/dev/null || true
	wait "$radicale_pid" 2>/dev/null || true
	rm -rf -- "$scratch"
}
trap cleanup EXIT

echo "snapshot: $archive"
gzip -t "$archive" || fail "the archive is not a valid gzip stream"
mkdir -p "$scratch/restored"
tar -xzf "$archive" -C "$scratch/restored" || fail "the archive does not extract"
echo "extract:  ok ($(tar -tzf "$archive" | wc -l) entries)"

state_db="$scratch/restored/schedule-sync/state.sqlite3"
if [ -f "$state_db" ]; then
	integrity="$(sqlite3 "$state_db" 'PRAGMA integrity_check;')"
	[ "$integrity" = "ok" ] || fail "bridge state integrity_check: $integrity"
	echo "state:    ok ($(sqlite3 "$state_db" 'SELECT COUNT(*) FROM links;' 2>/dev/null || echo '?') paired item(s))"
else
	fail "no schedule-sync/state.sqlite3 in the archive"
fi

collections="$scratch/restored/radicale/collections"
wlb="$collections/collection-root/winnie/wlb"
[ -f "$wlb/.Radicale.props" ] || fail "the wlb collection props are missing"
items="$(find "$wlb" -maxdepth 1 -name '*.ics' | wc -l)"
contacts="$collections/collection-root/winnie/contacts"
vcards="$(find "$contacts" -maxdepth 1 -name '*.vcf' 2>/dev/null | wc -l)"
echo "collections: wlb=$items calendar item(s), contacts=$vcards card(s)"

[ -x "$radicale_venv/bin/radicale" ] || fail "Radicale is not installed at $radicale_venv"

server_port="$(python3 -c 'import socket
s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()')"
password="$(python3 -c 'import secrets; print(secrets.token_hex(16))')"
mkdir -p "$scratch/cfg"
printf 'winnie:%s\n' "$password" >"$scratch/cfg/users"
chmod 600 "$scratch/cfg/users"

# Rehearse with the tracked config, not a hand-written one: a template change
# that breaks a restore should break this check too.
sed -e "s|@HOME@|$HOME|g" \
	-e "s|@CONFIG_DIR@|$scratch/cfg|g" \
	-e "s|@STATE_DIR@|$scratch/restored/radicale|g" \
	"$root/deploy/radicale/config.in" |
	sed -e "s|^hosts = .*|hosts = 127.0.0.1:$server_port|" \
		-e 's|^level = .*|level = warning|' >"$scratch/cfg/config"

# The server's own log stays in the scratch directory: it is only interesting
# when the rehearsal fails, and it would otherwise bury the check results.
"$radicale_venv/bin/radicale" --config "$scratch/cfg/config" \
	>"$scratch/radicale.log" 2>&1 &
radicale_pid=$!

# One credential, one helper: the password must never reach argv (ps).
dav() {
	local method="$1" url="$2"
	shift 2
	printf 'user = "winnie:%s"\n' "$password" |
		curl -sS --config - -m 10 -X "$method" "$@" "$url"
}
dav_code() {
	local method="$1" url="$2"
	shift 2
	printf 'user = "winnie:%s"\n' "$password" |
		curl -sS --config - -o /dev/null -m 10 -w '%{http_code}' -X "$method" "$@" "$url"
}

base="http://127.0.0.1:$server_port"
for _ in $(seq 1 60); do
	code="$(dav_code PROPFIND "$base/" -H 'Depth: 0' 2>/dev/null || true)"
	[ "$code" = "207" ] && break
	sleep 0.25
done
[ "${code:-}" = "207" ] || {
	tail -n 20 "$scratch/radicale.log" >&2
	fail "the scratch Radicale did not answer (last: ${code:-none})"
}
echo "radicale:  ok (PROPFIND 207 on port $server_port)"

collection_code="$(dav_code PROPFIND "$base/winnie/wlb/" -H 'Depth: 1')"
[ "$collection_code" = "207" ] || fail "the restored collection answered $collection_code"
echo "collection: ok (PROPFIND 207)"

uid="restore-check-$(date +%s)"
body="BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Winnie//Restore Check//EN
BEGIN:VEVENT
UID:$uid
DTSTAMP:$(date -u +%Y%m%dT%H%M%SZ)
DTSTART;VALUE=DATE:$(date +%Y%m%d)
SUMMARY:restore rehearsal
END:VEVENT
END:VCALENDAR"

[ "$(dav_code PUT "$base/winnie/wlb/$uid.ics" -H 'Content-Type: text/calendar' --data-binary "$body")" = "201" ] ||
	fail "PUT of the rehearsal event did not answer 201"
fetched="$(dav GET "$base/winnie/wlb/$uid.ics")"
printf '%s' "$fetched" | grep -q "UID:$uid" || fail "GET did not return the event that was written"
echo "round trip: ok (PUT 201, GET 200 with UID $uid)"
[ "$(dav_code DELETE "$base/winnie/wlb/$uid.ics")" = "200" ] || fail "DELETE of the rehearsal event failed"
echo "cleanup:  ok (DELETE 200)"

# Every item that survived in the snapshot must be readable, not merely present.
failed=0
while IFS= read -r href; do
	code="$(dav_code GET "$base/winnie/wlb/$href")"
	if [ "$code" != "200" ]; then
		echo "  unreadable: $href -> $code" >&2
		failed=1
	fi
done < <(find "$wlb" -maxdepth 1 -name '*.ics' -printf '%f\n')
[ "$failed" -eq 0 ] || fail "some restored calendar items did not read back"
[ "$items" -gt 0 ] && echo "restored items: ok ($items read back)"

echo
echo "production is untouched; its status:"
bash "$root/scripts/calendar-service.sh" status | tail -2

echo
echo "PASS: $archive restored and served an event round trip"
