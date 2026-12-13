#!/usr/bin/env bash
# Install, check or show the user units for the WLB <-> GitPIM bridge.
#
#   scripts/pim-sync-service.sh install
#   scripts/pim-sync-service.sh check
#   scripts/pim-sync-service.sh status
#
# The units are tracked in deploy/systemd; this script is the only writer of
# the installed copies, following the project rule for outside-the-tree files.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
UNITS=(winnie-pim-sync.service winnie-pim-sync.timer)

render() {
	local name="$1"
	sed "s|@ROOT@|$ROOT|g" "$ROOT/deploy/systemd/$name.in"
}

case "${1:-}" in
install)
	mkdir -p "$UNIT_DIR"
	for name in "${UNITS[@]}"; do
		render "$name" >"$UNIT_DIR/$name"
	done
	systemctl --user daemon-reload
	systemctl --user enable --now winnie-pim-sync.timer
	systemctl --user start winnie-pim-sync.service || true
	;;
check)
	status=0
	for name in "${UNITS[@]}"; do
		if ! diff -u "$UNIT_DIR/$name" <(render "$name"); then
			status=1
		fi
	done
	exit "$status"
	;;
status)
	systemctl --user list-timers winnie-pim-sync.timer --no-pager
	systemctl --user status winnie-pim-sync.service --no-pager | tail -12
	;;
*)
	echo "usage: $0 install|check|status" >&2
	exit 2
	;;
esac
