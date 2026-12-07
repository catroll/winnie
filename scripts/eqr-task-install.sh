#!/usr/bin/env bash
# Install the eqr-task client, or report drift against the installed copy.
#
# The checkout owns the content; ~/.local/bin holds a rendered copy so the
# command is on PATH. Usage: eqr-task-install.sh install|diff
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
template="$root/deploy/bin/eqr-task.in"
python="${EQRTASK_PYTHON:-$root/apps/api/.venv/bin/python}"
target="${EQRTASK_TARGET:-$HOME/.local/bin/eqr-task}"

render() {
	sed -e "s|@PYTHON@|$python|g" "$template"
}

case "${1:-install}" in
install)
	[ -x "$python" ] || { echo "interpreter missing: $python" >&2; exit 1; }
	mkdir -p "$(dirname "$target")"
	render >"$target.tmp"
	chmod 0755 "$target.tmp"
	mv "$target.tmp" "$target"
	echo "installed $target"
	;;
diff)
	[ -f "$target" ] || { echo "not installed: $target" >&2; exit 1; }
	if diff -u <(render) "$target"; then
		echo "eqr-task matches this checkout"
	else
		echo "eqr-task differs from this checkout (run: make eqr-task-install)" >&2
		exit 1
	fi
	;;
*)
	echo "usage: $0 install|diff" >&2
	exit 2
	;;
esac
