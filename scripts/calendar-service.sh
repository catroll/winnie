#!/usr/bin/env bash
# Install and manage the WLB calendar/contact side of the schedule sync:
#
#   winnie-radicale.service      the loopback CalDAV/CardDAV store
#   winnie-cal-tunnel.service    the reverse tunnel to the markjour relay
#   winnie-schedule-sync.timer   one reconciliation cycle per minute
#   winnie-cal-relay-watch.timer one public-path health probe every five minutes
#
# The tracked copies are deploy/radicale/config.in and deploy/systemd/*.in; this
# script is the only writer of the installed files. Radicale itself is pinned in
# a private venv, and the htpasswd password is generated once and stored in
# apps/api/.env (mode 0600), never in git. The installer also creates the
# `个人通讯录` CardDAV address book; contacts have no Markdown bridge.
#
#   scripts/calendar-service.sh install
#   scripts/calendar-service.sh diff
#   scripts/calendar-service.sh status
#   scripts/calendar-service.sh start|stop|restart
#   scripts/calendar-service.sh uninstall
#
# The public relay is provisioned separately by scripts/calendar-relay.sh; the
# nginx location lives in the staticize repository.

set -euo pipefail

ROOT="${ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/radicale"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/winnie/radicale"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}/winnie"
RADICALE_VENV="$DATA_HOME/radicale-venv"
RADICALE_VERSION=3.9.2
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
ENV_FILE="$ROOT/apps/api/.env"
SSH_KEY="$HOME/.ssh/winnie-cal-relay"
# The public entry the clients use. `winnie-dav` is the neutral path that
# discovers both services; `winnie-cal` is the calendar-only alias kept for
# clients configured before the rename.
PUBLIC_URL="${WINNIE_CALDAV_PUBLIC_URL:-https://www.markjour.com/winnie-dav/}"
UNITS=(winnie-radicale.service winnie-cal-tunnel.service winnie-schedule-sync.service winnie-schedule-sync.timer winnie-cal-relay-watch.service winnie-cal-relay-watch.timer)

die() { printf 'error: %s\n' "$*" >&2; exit 1; }

render_unit() {
    local name="$1"
    sed -e "s|@ROOT@|$ROOT|g" \
        -e "s|@HOME@|$HOME|g" \
        -e "s|@CONFIG_DIR@|$CONFIG_DIR|g" \
        -e "s|@RADICALE_VENV@|$RADICALE_VENV|g" \
        "$ROOT/deploy/systemd/$name.in"
}

render_config() {
    sed -e "s|@HOME@|$HOME|g" \
        -e "s|@CONFIG_DIR@|$CONFIG_DIR|g" \
        -e "s|@STATE_DIR@|$STATE_DIR|g" \
        "$ROOT/deploy/radicale/config.in"
}

read_env_password() {
    [ -f "$ENV_FILE" ] || return 0
    sed -n 's/^WINNIE_CALDAV_PASSWORD=//p' "$ENV_FILE" | tail -n 1
}

write_env_password() {
    local password="$1" tmp
    tmp="$(mktemp)"
    if [ -f "$ENV_FILE" ]; then
        grep -v '^WINNIE_CALDAV_PASSWORD=' "$ENV_FILE" >"$tmp" || true
    fi
    printf 'WINNIE_CALDAV_PASSWORD=%s\n' "$password" >>"$tmp"
    install -m 600 "$tmp" "$ENV_FILE"
    rm -f "$tmp"
}

ensure_radicale() {
    if [ ! -x "$RADICALE_VENV/bin/radicale" ]; then
        printf 'installing Radicale %s in %s\n' "$RADICALE_VERSION" "$RADICALE_VENV"
        python3 -m venv "$RADICALE_VENV"
        "$RADICALE_VENV/bin/pip" install -q "radicale==$RADICALE_VERSION" "bcrypt>=4.0"
    else
        local current
        current="$("$RADICALE_VENV/bin/radicale" --version 2>/dev/null | tail -n 1)"
        if [ "$current" != "$RADICALE_VERSION" ]; then
            printf 'updating Radicale %s -> %s\n' "${current:-unknown}" "$RADICALE_VERSION"
            "$RADICALE_VENV/bin/pip" install -q --upgrade "radicale==$RADICALE_VERSION" "bcrypt>=4.0"
        fi
    fi
}

ensure_credentials() {
    install -d -m 700 "$CONFIG_DIR"
    local password
    password="$(read_env_password)"
    if [ -f "$CONFIG_DIR/users" ] && [ -n "$password" ] &&
        htpasswd -vb "$CONFIG_DIR/users" winnie "$password" >/dev/null 2>&1; then
        return
    fi
    if [ -z "$password" ]; then
        password="$(openssl rand -hex 32)"
    fi
    printf 'generating a new CalDAV password for user winnie\n'
    printf '%s\n%s\n' "$password" "$password" | htpasswd -B -c "$CONFIG_DIR/users" winnie >/dev/null
    chmod 600 "$CONFIG_DIR/users"
    write_env_password "$password"
    printf 'caldav user: winnie\npassword:   %s\n' "$password"
    printf 'The same value is in %s (mode 0600).\n' "$ENV_FILE"
}

ensure_addressbook() {
    local password body code
    password="$(read_env_password)"
    [ -n "$password" ] || return 0
    body='<?xml version="1.0" encoding="utf-8"?><d:mkcol xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:carddav"><d:set><d:prop><d:resourcetype><d:collection/><c:addressbook/></d:resourcetype><d:displayname>个人通讯录</d:displayname><c:supported-address-data><c:address-data-type content-type="text/vcard" version="3.0"/></c:supported-address-data></d:prop></d:set></d:mkcol>'
    code="$(curl -s -o /dev/null -m 5 -w '%{http_code}' -u "winnie:$password" \
        -X MKCOL http://127.0.0.1:5232/winnie/contacts/ \
        -H 'Content-Type: application/xml' --data "$body" || true)"
    case "$code" in
        201|405|409) printf 'address book /winnie/contacts/ is present\n' ;;
        *) printf 'warning: address book MKCOL answered %s\n' "${code:-000}" >&2 ;;
    esac
}

ensure_calendar() {
    local path="$1" display="$2" password body code
    password="$(read_env_password)"
    [ -n "$password" ] || return 0
    # The principal home must exist before a child calendar; ignore 405/409
    # when it already does.
    body='<?xml version="1.0" encoding="utf-8"?><d:mkcol xmlns:d="DAV:"><d:set><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop></d:set></d:mkcol>'
    curl -s -o /dev/null -m 5 -u "winnie:$password" -X MKCOL \
        http://127.0.0.1:5232/winnie/ -H 'Content-Type: application/xml' \
        --data "$body" || true
    body="<?xml version=\"1.0\" encoding=\"utf-8\"?><d:mkcol xmlns:d=\"DAV:\" xmlns:c=\"urn:ietf:params:xml:ns:caldav\"><d:set><d:prop><d:resourcetype><d:collection/><c:calendar/></d:resourcetype><d:displayname>$display</d:displayname><c:supported-calendar-component-set><c:comp name=\"VEVENT\"/></c:supported-calendar-component-set></d:prop></d:set></d:mkcol>"
    code="$(curl -s -o /dev/null -m 5 -w '%{http_code}' -u "winnie:$password" \
        -X MKCOL "$path" -H 'Content-Type: application/xml' --data "$body" || true)"
    case "$code" in
        201|405|409) printf 'calendar %s is present\n' "$path" ;;
        *) printf 'warning: calendar %s MKCOL answered %s\n' "$path" "${code:-000}" >&2 ;;
    esac
}

ensure_wlb_calendar() {
    ensure_calendar http://127.0.0.1:5232/winnie/wlb/ 'WLB 计划'
}

ensure_phone_mirror() {
    ensure_calendar http://127.0.0.1:5232/winnie/phone/ '手机镜像'
}

wait_radicale() {
    local attempt
    for attempt in $(seq 1 40); do
        if curl -s -o /dev/null -m 2 -u "winnie:$(read_env_password)" \
            -X PROPFIND -H 'Depth: 0' http://127.0.0.1:5232/; then
            return 0
        fi
        sleep 0.25
    done
    systemctl --user status --no-pager --lines=10 winnie-radicale.service >&2 || true
    return 1
}

cmd_install() {
    ensure_radicale
    install -d -m 700 "$CONFIG_DIR"
    install -d -m 700 "$STATE_DIR"
    install -d -m 700 "$UNIT_DIR"
    render_config >"$CONFIG_DIR/config.tmp"
    install -m 600 "$CONFIG_DIR/config.tmp" "$CONFIG_DIR/config"
    rm -f "$CONFIG_DIR/config.tmp"
    ensure_credentials
    local name
    for name in "${UNITS[@]}"; do
        render_unit "$name" >"$UNIT_DIR/$name.tmp"
        install -m 644 "$UNIT_DIR/$name.tmp" "$UNIT_DIR/$name"
        rm -f "$UNIT_DIR/$name.tmp"
    done
    systemctl --user daemon-reload
    systemctl --user enable winnie-radicale.service >/dev/null
    systemctl --user restart winnie-radicale.service
    wait_radicale
    ensure_wlb_calendar
    ensure_addressbook
    ensure_phone_mirror
    # Older runs created the collection with the default umask; make it owner-only.
    chmod -R go-rwx "$STATE_DIR/collections"
    if [ "${NO_START:-0}" = "1" ]; then
        printf 'NO_START=1: radicale is up; timer and tunnel are installed but not started\n'
        return
    fi
    systemctl --user enable winnie-schedule-sync.timer >/dev/null
    systemctl --user start winnie-schedule-sync.timer
    # The relay watch is what turns a silent outage into a push notification;
    # it starts even when the tunnel key is missing, because that is exactly a
    # case the owner should hear about.
    systemctl --user enable winnie-cal-relay-watch.timer >/dev/null
    systemctl --user start winnie-cal-relay-watch.timer
    if [ -f "$SSH_KEY" ]; then
        systemctl --user enable winnie-cal-tunnel.service >/dev/null
        systemctl --user restart winnie-cal-tunnel.service
        printf 'installed tunnel for %s\n' "$SSH_KEY"
    else
        printf 'note: %s is missing; run scripts/calendar-relay.sh provision\n' "$SSH_KEY"
    fi
    printf 'installed %s units\n' "${#UNITS[@]}"
}

cmd_diff() {
    local rc=0 name tmp
    tmp="$(mktemp -d)"
    if ! diff -u <(render_config) "$CONFIG_DIR/config" >"$tmp/config.diff" 2>&1; then
        printf 'DRIFT %s\n' "$CONFIG_DIR/config"
        cat "$tmp/config.diff"
        rc=1
    fi
    for name in "${UNITS[@]}"; do
        if ! diff -u <(render_unit "$name") "$UNIT_DIR/$name" >"$tmp/$name.diff" 2>&1; then
            printf 'DRIFT %s\n' "$UNIT_DIR/$name"
            cat "$tmp/$name.diff"
            rc=1
        fi
    done
    rm -rf "$tmp"
    [ "$rc" -eq 0 ] && printf 'calendar units and config match the templates\n'
    return "$rc"
}

# One authenticated PROPFIND, reported as a status code.
#
# The credential goes through a curl config on stdin rather than `-u`: an
# argument is visible in `ps` to every local user, and the calendar password is
# the only key to the public collection. A transport failure prints curl's exit
# code instead of an HTTP status, which is how a dead tunnel differs from a 502.
caldav_code() {
    local password="$1" timeout="$2" url="$3" code rc
    code="$(printf 'user = "winnie:%s"\n' "$password" |
        curl -sS --config - -o /dev/null -m "$timeout" -w '%{http_code}' \
            -X PROPFIND -H 'Depth: 0' "$url")" && rc=0 || rc=$?
    if [ "$rc" -ne 0 ]; then
        printf 'unreachable (curl exit %s)\n' "$rc"
    else
        printf '%s\n' "${code:-000}"
    fi
}

cmd_status() {
    local name state password
    password="$(read_env_password)"
    for name in "${UNITS[@]}"; do
        state="$(systemctl --user is-active "$name" 2>/dev/null || true)"
        printf '%-34s %s\n' "$name" "${state:-inactive}"
    done
    if [ -n "$password" ]; then
        printf 'radicale: '
        caldav_code "$password" 3 http://127.0.0.1:5232/ || true
        printf 'public:   '
        caldav_code "$password" 8 "$PUBLIC_URL" || true
    else
        printf 'radicale: no password in %s\n' "$ENV_FILE"
    fi
}

cmd_action() {
    local action="$1" name
    case "$action" in
        start) systemctl --user start winnie-radicale.service winnie-schedule-sync.timer \
                  winnie-cal-relay-watch.timer ;;
        stop) systemctl --user stop winnie-schedule-sync.timer winnie-cal-relay-watch.timer \
                  winnie-cal-tunnel.service winnie-radicale.service ;;
        restart)
            systemctl --user restart winnie-radicale.service
            wait_radicale
            systemctl --user restart winnie-cal-tunnel.service 2>/dev/null || true
            systemctl --user restart winnie-schedule-sync.timer
            ;;
        *) die "unknown action: $action" ;;
    esac
}

cmd_uninstall() {
    local name
    systemctl --user disable --now winnie-schedule-sync.timer winnie-cal-relay-watch.timer \
        winnie-cal-tunnel.service winnie-radicale.service 2>/dev/null || true
    for name in "${UNITS[@]}"; do
        rm -f "$UNIT_DIR/$name"
    done
    systemctl --user daemon-reload
    printf 'removed the units; kept %s and %s (delete them by hand to purge)\n' "$CONFIG_DIR" "$STATE_DIR"
}

usage() {
    cat <<'USAGE'
usage: scripts/calendar-service.sh <command>

  install    install/refresh Radicale, credentials, tunnel and timer; start them
  diff       compare installed units and config with git; non-zero on drift
  status     show unit states and the Radicale health character
  start      start Radicale and the sync timer
  stop       stop the timer, tunnel and Radicale
  restart    restart them
  uninstall  disable and remove the installed units, keep data
USAGE
}

main() {
    case "${1:-}" in
        install) cmd_install ;;
        diff) cmd_diff ;;
        status) cmd_status ;;
        start|stop|restart) cmd_action "$1" ;;
        uninstall) cmd_uninstall ;;
        help|-h|--help|"") usage ;;
        *) usage; exit 2 ;;
    esac
}

main "$@"
