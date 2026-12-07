#!/usr/bin/env bash
# Notice when the public CalDAV/CardDAV entry stops working, and say so.
#
# The problem this exists for: on 2026-12-05 the tunnel unit restarted 619 times
# over a network outage and nothing told the owner. `systemctl is-active` said
# "active" the whole time, because the unit was restarting successfully — the
# failure was only visible at the far end, on the public URL. So the probe here
# is the public path, not the local unit.
#
# Two rules keep it from becoming noise:
#
#   1. A transition, not a tick. One push when the relay goes down and one when
#      it comes back; a probe that keeps failing after the alert has been sent
#      stays quiet.
#   2. A threshold. The tunnel reconnects on its own after a brief blip, so
#      WINNIE_RELAY_FAILURES (default 3) consecutive failures must be seen
#      before the alert. At the 5-minute timer that is ~15 minutes of outage.
#
# The alert goes through the API's push channel, which writes a durable row
# before it fans out, so an alert raised while the phone is offline is delivered
# on its next connect. When the API itself is unreachable there is nowhere to
# send to: the failure is printed (journald) and the notification is retried on
# the next run, because the state file still records "alert not sent".
#
# Usage:
#   scripts/calendar-relay-watch.sh            # probe once, alert on transition
#   scripts/calendar-relay-watch.sh --dry-run  # probe and report, never notify
#   scripts/calendar-relay-watch.sh --status   # print the recorded state
set -euo pipefail

ROOT="${ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
ENV_FILE="$ROOT/apps/api/.env"
PUBLIC_URL="${WINNIE_CALDAV_PUBLIC_URL:-https://www.markjour.com/winnie-dav/}"
API_URL="${WINNIE_API_URL:-http://127.0.0.1:8000}"
TOKEN_FILE="${WINNIE_PUSH_TOKEN_FILE:-$HOME/.config/winnie/eqr-task.token}"
STATE_FILE="${WINNIE_RELAY_WATCH_STATE:-${XDG_STATE_HOME:-$HOME/.local/state}/winnie/calendar-relay-watch.state}"
FAILURE_THRESHOLD="${WINNIE_RELAY_FAILURES:-3}"
TIMEOUT="${WINNIE_RELAY_TIMEOUT:-8}"

mode="check"
case "${1:-}" in
"" | --check) mode="check" ;;
--dry-run) mode="dry-run" ;;
--status) mode="status" ;;
--help | -h)
    # The header comment is the usage text; stop at the first non-comment line.
    awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' \
        "${BASH_SOURCE[0]}"
    exit 0
    ;;
*) echo "usage: $0 [--dry-run|--status]" >&2; exit 2 ;;
esac

read_env_password() {
    [ -f "$ENV_FILE" ] || return 0
    sed -n 's/^WINNIE_CALDAV_PASSWORD=//p' "$ENV_FILE" | tail -n 1
}

# The state is four scalars, so a key=value file is enough and stays readable
# (and `cat`-able during an incident) without a parser or a database.
state_get() {
    local key="$1" default="${2:-}"
    [ -f "$STATE_FILE" ] || { printf '%s' "$default"; return 0; }
    local value
    value="$(sed -n "s/^$key=//p" "$STATE_FILE" | tail -n 1)"
    printf '%s' "${value:-$default}"
}

state_put() {
    local state="$1" failures="$2" alerted="$3" code="$4" dir tmp
    dir="$(dirname "$STATE_FILE")"
    # Do not chmod a directory that already exists (or, worse, /tmp): the state
    # file's own mode is what protects it.
    [ -d "$dir" ] || install -d -m 700 "$dir"
    tmp="$(mktemp "$dir/.relay-watch.XXXXXX")"
    {
        printf 'state=%s\n' "$state"
        printf 'failures=%s\n' "$failures"
        printf 'alerted=%s\n' "$alerted"
        printf 'last_code=%s\n' "$code"
        printf 'checked_at=%s\n' "$(date -Iseconds)"
        printf 'url=%s\n' "$PUBLIC_URL"
    } >"$tmp"
    mv -- "$tmp" "$STATE_FILE"
    chmod 600 "$STATE_FILE"
}

# One authenticated PROPFIND against the public entry.
# Prints "<status> <detail>": status is "up", "auth" or "down".
probe() {
    local password code rc
    password="$(read_env_password)"
    if [ -z "$password" ]; then
        printf 'down no password in %s' "$ENV_FILE"
        return 0
    fi
    code="$(printf 'user = "winnie:%s"\n' "$password" |
        curl -sS --config - -o /dev/null -m "$TIMEOUT" -w '%{http_code}' \
            -X PROPFIND -H 'Depth: 0' "$PUBLIC_URL")" && rc=0 || rc=$?
    if [ "$rc" -ne 0 ]; then
        printf 'down curl exit %s' "$rc"
    elif [ "$code" = "207" ] || [ "${code#2}" != "$code" ]; then
        printf 'up HTTP %s' "$code"
    elif [ "$code" = "401" ]; then
        printf 'auth HTTP 401 (password rotated, or the htpasswd file is gone)'
    else
        printf 'down HTTP %s' "$code"
    fi
}

notify() {
    local title="$1" body="$2" token
    if [ ! -r "$TOKEN_FILE" ]; then
        printf 'relay-watch: no push token at %s; alert kept for the next run\n' "$TOKEN_FILE" >&2
        return 1
    fi
    token="$(tr -d '\r\n' <"$TOKEN_FILE")"
    # The token goes through a header built from a here-doc piped into curl's
    # config, so it never appears in the process list either.
    if printf 'header = "Authorization: Bearer %s"\n' "$token" |
        curl -sS --config - -o /dev/null -m 10 -w '%{http_code}' \
            -X POST -H 'Content-Type: application/json' \
            --data "$(printf '{"title":%s,"body":%s,"source":"calendar-relay"}' \
                "$(json_string "$title")" "$(json_string "$body")")" \
            "$API_URL/api/v1/push/notify" | grep -q '^201$'; then
        return 0
    fi
    printf 'relay-watch: push to %s failed; alert kept for the next run\n' "$API_URL" >&2
    return 1
}

# Minimal JSON string escaping for the two fields we send. The body can contain
# curl's error text, so this is a correctness requirement, not a nicety.
json_string() {
    local s="$1"
    s="${s//\\/\\\\}"
    s="${s//\"/\\\"}"
    s="${s//$'\n'/\\n}"
    s="${s//$'\t'/\\t}"
    printf '"%s"' "$s"
}

main() {
    local state failures alerted code detail result
    state="$(state_get state unknown)"
    failures="$(state_get failures 0)"
    alerted="$(state_get alerted 0)"

    if [ "$mode" = "status" ]; then
        printf 'url:      %s\n' "$PUBLIC_URL"
        printf 'state:    %s\n' "$state"
        printf 'failures: %s\n' "$failures"
        printf 'alerted:  %s\n' "$((alerted == 1))"
        printf 'last:     %s (%s)\n' "$(state_get last_code unknown)" "$(state_get checked_at never)"
        return 0
    fi

    # One request per run: the probe is a network call, so split what it
    # returned instead of asking a second time (a retry would also make a
    # single blip look like two failures).
    result="$(probe)"
    code="${result%% *}"
    detail="${result#* }"

    if [ "$code" = "up" ]; then
        if [ "$state" = "down" ]; then
            if [ "$mode" = "check" ] && [ "$alerted" = "1" ]; then
                notify "日历公网中继已恢复" \
                    "$PUBLIC_URL 又能响应了（$detail）。中断期间手机和 Ubuntu 的日历同步可能落后，客户端下次同步会自动补齐。"
            fi
            state_put up 0 0 "$detail"
            printf 'relay: up (%s) after an outage\n' "$detail"
        else
            state_put up 0 0 "$detail"
            printf 'relay: up (%s)\n' "$detail"
        fi
        return 0
    fi

    failures=$((failures + 1))
    printf 'relay: %s (%s), %s consecutive failure(s)\n' "$code" "$detail" "$failures"

    if [ "$failures" -lt "$FAILURE_THRESHOLD" ]; then
        state_put "$state" "$failures" "$alerted" "$detail"
        return 0
    fi

    if [ "$alerted" = "1" ]; then
        state_put down "$failures" 1 "$detail"
        return 0
    fi

    if [ "$mode" = "dry-run" ]; then
        printf 'relay: would notify now (dry run)\n'
        state_put down "$failures" 0 "$detail"
        return 0
    fi

    if notify "日历公网中继不可达" \
        "访问 $PUBLIC_URL 失败：$detail（连续 $failures 次）。手机和 Ubuntu 的日历同步会暂停；查看 systemctl --user status winnie-cal-tunnel.service 与 make calendar-status。"; then
        state_put down "$failures" 1 "$detail"
    else
        state_put down "$failures" 0 "$detail"
    fi
}

main "$@"
