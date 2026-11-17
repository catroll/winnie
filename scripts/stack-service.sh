#!/usr/bin/env bash
# Install, check and manage the Winnie service systemd user units.
#
# The units are tracked in git as deploy/systemd/winnie-{api,index,admin}.service.in.
# This script is the only writer of the installed copies under
# ~/.config/systemd/user, so the repository is the source of truth: change a
# template, run `install`, and later changes can be verified with `diff`.
#
#   scripts/stack-service.sh install  [api|index|admin ...]  render, enable and start
#   scripts/stack-service.sh diff     [name ...]             report drift; non-zero on drift
#   scripts/stack-service.sh render   [name ...]             print the rendered unit(s)
#   scripts/stack-service.sh start    [name ...]             start and wait for health
#   scripts/stack-service.sh stop     [name ...]             stop
#   scripts/stack-service.sh restart  [name ...]             restart and wait for health
#   scripts/stack-service.sh status   [name ...]             state, port and health
#   scripts/stack-service.sh uninstall[name ...]             disable and remove
#
# With no name, all three units are acted on. The user manager starts them at
# login; start them before login with `sudo loginctl enable-linger catroll`.

set -euo pipefail

ROOT="${ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
INDEX_CONFIG="${INDEX_CONFIG:-${XDG_CONFIG_HOME:-$HOME/.config}/winnie-index/config.yaml}"
ALL_NAMES=(api index admin)
HEALTH_TIMEOUT="${HEALTH_TIMEOUT:-30}"

die() {
    printf 'error: %s\n' "$*" >&2
    exit 1
}

unit_name() {
    case "$1" in
        api|index|admin) printf 'winnie-%s.service' "$1" ;;
        *) return 1 ;;
    esac
}

unit_port() {
    case "$1" in
        api) printf '8000' ;;
        index) printf '8790' ;;
        admin) printf '5173' ;;
        *) return 1 ;;
    esac
}

health_url() {
    case "$1" in
        api) printf 'http://127.0.0.1:8000/healthz' ;;
        index) printf 'http://127.0.0.1:8790/healthz' ;;
        admin) printf 'http://127.0.0.1:5173/' ;;
        *) return 1 ;;
    esac
}

render() {
    local name="$1" template="$ROOT/deploy/systemd/$(unit_name "$name").in"
    [ -f "$template" ] || die "missing template: $template"
    sed -e "s|@ROOT@|$ROOT|g" -e "s|@INDEX_CONFIG@|$INDEX_CONFIG|g" "$template"
}

named_or_all() {
    if [ "$#" -eq 0 ]; then
        printf '%s\n' "${ALL_NAMES[@]}"
        return 0
    fi
    local name
    for name in "$@"; do
        unit_name "$name" >/dev/null || die "unknown unit: $name (expected api, index or admin)"
        printf '%s\n' "$name"
    done
}

is_active() {
    systemctl --user is-active --quiet "$(unit_name "$1")"
}

wait_healthy() {
    local name="$1" url deadline
    url="$(health_url "$name")"
    deadline=$((SECONDS + HEALTH_TIMEOUT))
    while [ "$SECONDS" -lt "$deadline" ]; do
        if curl -fsS -m 2 "$url" >/dev/null 2>&1; then
            printf '  %s healthy (%s)\n' "$(unit_name "$name")" "$url"
            return 0
        fi
        if ! is_active "$name"; then
            break
        fi
        sleep 0.25
    done
    printf '  %s did not become healthy (%s)\n' "$(unit_name "$name")" "$url" >&2
    systemctl --user status --no-pager --lines=15 "$(unit_name "$name")" >&2 || true
    return 1
}

cmd_install() {
    local names name template unit tmp rc=0
    mapfile -t names < <(named_or_all "$@")
    for name in "${names[@]}"; do
        template="$ROOT/deploy/systemd/$(unit_name "$name").in"
        [ -f "$template" ] || die "missing template: $template"
    done
    install -d "$UNIT_DIR"
    for name in "${names[@]}"; do
        unit="$UNIT_DIR/$(unit_name "$name")"
        tmp="$unit.tmp.$$"
        render "$name" >"$tmp"
        install -m 644 "$tmp" "$unit"
        rm -f "$tmp"
        printf 'installed %s\n' "$unit"
    done
    systemctl --user daemon-reload
    for name in "${names[@]}"; do
        unit="$(unit_name "$name")"
        systemctl --user enable "$unit" >/dev/null
        # restart, not enable --now: an existing unit must pick up the new file.
        systemctl --user restart "$unit" || rc=1
        wait_healthy "$name" || rc=1
    done
    if [ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null || true)" != "yes" ]; then
        printf '\nnote: linger is off; these units start at login, not at boot.\n'
        printf '      for start-before-login run: sudo loginctl enable-linger %s\n' "$USER"
    fi
    return "$rc"
}

cmd_render() {
    local name
    for name in $(named_or_all "$@"); do
        render "$name"
    done
}

cmd_diff() {
    local names name unit rc=0
    mapfile -t names < <(named_or_all "$@")
    for name in "${names[@]}"; do
        unit="$UNIT_DIR/$(unit_name "$name")"
        if [ ! -f "$unit" ]; then
            printf 'not installed: %s\n' "$unit" >&2
            rc=1
            continue
        fi
        if diff -u <(render "$name") "$unit" >/dev/null; then
            printf 'in sync: %s\n' "$unit"
        else
            printf 'drift: %s differs from deploy/systemd/%s.in\n' \
                "$unit" "$(unit_name "$name")" >&2
            diff -u <(render "$name") "$unit" >&2 || true
            rc=1
        fi
    done
    return "$rc"
}

cmd_start() {
    local names name rc=0
    mapfile -t names < <(named_or_all "$@")
    for name in "${names[@]}"; do
        systemctl --user start "$(unit_name "$name")" || rc=1
        wait_healthy "$name" || rc=1
    done
    return "$rc"
}

cmd_stop() {
    local names name rc=0
    mapfile -t names < <(named_or_all "$@")
    for name in "${names[@]}"; do
        systemctl --user stop "$(unit_name "$name")" || rc=1
        printf 'stopped %s\n' "$(unit_name "$name")"
    done
    return "$rc"
}

cmd_restart() {
    local names name rc=0
    mapfile -t names < <(named_or_all "$@")
    for name in "${names[@]}"; do
        systemctl --user restart "$(unit_name "$name")" || rc=1
        wait_healthy "$name" || rc=1
    done
    return "$rc"
}

cmd_status() {
    local names name unit port state health
    mapfile -t names < <(named_or_all "$@")
    printf '%-24s %-9s %-6s %s\n' 'UNIT' 'STATE' 'PORT' 'HEALTH'
    for name in "${names[@]}"; do
        unit="$(unit_name "$name")"
        port="$(unit_port "$name")"
        if systemctl --user is-active --quiet "$unit"; then
            state='active'
        else
            state="$(systemctl --user is-active "$unit" 2>/dev/null || true)"
            [ -n "$state" ] || state='unknown'
        fi
        if [ "$state" = 'active' ] && curl -fsS -m 2 "$(health_url "$name")" >/dev/null 2>&1; then
            health='ok'
        else
            health='-'
        fi
        printf '%-24s %-9s %-6s %s\n' "$unit" "$state" "$port" "$health"
    done
}

cmd_uninstall() {
    local names name unit
    mapfile -t names < <(named_or_all "$@")
    for name in "${names[@]}"; do
        unit="$(unit_name "$name")"
        systemctl --user disable --now "$unit" 2>/dev/null || true
        rm -f "$UNIT_DIR/$unit"
        printf 'removed %s\n' "$UNIT_DIR/$unit"
    done
    systemctl --user daemon-reload
}

case "${1:-}" in
    install|diff|render|start|stop|restart|status|uninstall)
        action="$1"
        shift
        "cmd_$action" "$@"
        ;;
    *)
        sed -n '2,22p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
        exit 2
        ;;
esac