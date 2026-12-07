#!/usr/bin/env bash
# Install, check or remove the daily database snapshot units.
#
# The checkout owns the unit text; ~/.config/systemd/user holds the rendered
# copy. Usage: backup-service.sh install|diff|status
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
units=(winnie-backup.service winnie-backup.timer)

render() {
	sed -e "s|@ROOT@|$root|g" "$root/deploy/systemd/$1.in"
}

case "${1:-install}" in
install)
	mkdir -p "$unit_dir"
	for unit in "${units[@]}"; do
		render "$unit" >"$unit_dir/$unit"
		echo "wrote $unit_dir/$unit"
	done
	systemctl --user daemon-reload
	systemctl --user enable --now winnie-backup.timer
	systemctl --user list-timers winnie-backup.timer --no-pager | head -2
	;;
diff)
	failed=0
	for unit in "${units[@]}"; do
		if diff -u <(render "$unit") "$unit_dir/$unit"; then
			echo "ok: $unit matches this checkout"
		else
			echo "drift: $unit differs from this checkout" >&2
			failed=1
		fi
	done
	exit "$failed"
	;;
status)
	systemctl --user list-timers winnie-backup.timer --all --no-pager
	systemctl --user status winnie-backup.service --no-pager | head -12
	;;
*)
	echo "usage: $0 install|diff|status" >&2
	exit 2
	;;
esac
