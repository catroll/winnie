#!/usr/bin/env bash
# Install, check and remove the winnie-roomd systemd user unit.
#
# The unit is tracked in git as deploy/systemd/winnie-roomd.service.in. This
# script is the only thing that writes the installed copy, so the repository is
# the source of truth: change the template, run `install`, and later changes
# can be verified with `diff`.
#
#   scripts/roomd-service.sh install    render + install + enable --now
#   scripts/roomd-service.sh diff       report drift between template and unit
#   scripts/roomd-service.sh status     systemctl status
#   scripts/roomd-service.sh restart    restart the running daemon
#   scripts/roomd-service.sh uninstall  disable and remove the unit
#
# The user manager starts the unit at login; start it before login with
# `sudo loginctl enable-linger catroll`.

set -euo pipefail

ROOT="${ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
TEMPLATE="$ROOT/deploy/systemd/winnie-roomd.service.in"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
UNIT="$UNIT_DIR/winnie-roomd.service"
UNIT_NAME="winnie-roomd.service"

die() {
    printf 'error: %s\n' "$*" >&2
    exit 1
}

render() {
    [ -f "$TEMPLATE" ] || die "missing template: $TEMPLATE"
    sed "s|@ROOT@|$ROOT|g" "$TEMPLATE"
}

case "${1:-status}" in
    render)
        render
        ;;
    diff)
        [ -f "$UNIT" ] || die "not installed: $UNIT"
        if diff -u <(render) "$UNIT"; then
            printf 'in sync: %s\n' "$UNIT"
        else
            printf 'drift: %s differs from %s\n' "$UNIT" "$TEMPLATE" >&2
            exit 1
        fi
        ;;
    install)
        render > "$UNIT.tmp.$$"
        trap 'rm -f "$UNIT.tmp.$$"' EXIT
        install -d "$UNIT_DIR"
        install -m 644 "$UNIT.tmp.$$" "$UNIT"
        systemctl --user daemon-reload
        systemctl --user enable --now "$UNIT_NAME"
        printf 'installed %s\n' "$UNIT"
        ;;
    restart)
        systemctl --user restart "$UNIT_NAME"
        printf 'restarted %s\n' "$UNIT_NAME"
        ;;
    uninstall)
        systemctl --user disable --now "$UNIT_NAME" 2>/dev/null || true
        rm -f "$UNIT"
        systemctl --user daemon-reload
        printf 'removed %s\n' "$UNIT"
        ;;
    status)
        systemctl --user status "$UNIT_NAME" --no-pager "${@:2}"
        ;;
    *)
        sed -n '2,17p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
        exit 2
        ;;
esac
