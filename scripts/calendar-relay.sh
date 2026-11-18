#!/usr/bin/env bash
# Provision the woodyhosted01 side of the markjour.com CalDAV/CardDAV relay.
#
# Public traffic is HTTPS to https://www.markjour.com/winnie-dav/ (CalDAV and
# CardDAV), served by
# nginx on woodyhosted01, which proxies 127.0.0.1:15232. That port is opened by
# an SSH reverse tunnel from this host, and only a restricted key may open it.
#
#   scripts/calendar-relay.sh provision   create the key, user and sshd rule
#   scripts/calendar-relay.sh check       verify the remote side and the key
#   scripts/calendar-relay.sh test        open the tunnel briefly and prove the
#                                         remote listener appears
#
# The nginx location itself belongs to the staticize repository
# (staticize/nginx.conf and tools/deploy-nginx.sh); this script never edits it.

set -euo pipefail

ROOT="${ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
HOST="woodyhosted01.hosts.d3v.cn"
REMOTE_USER="winnie-cal"
REMOTE_PORT=15232
KEY="$HOME/.ssh/winnie-cal-relay"
SSH="ssh -F $HOME/.ssh/config -o BatchMode=yes -o ConnectTimeout=10"
KEY_OPTIONS="restrict,port-forwarding,permitlisten=\"127.0.0.1:$REMOTE_PORT\""

die() { printf 'error: %s\n' "$*" >&2; exit 1; }

ensure_key() {
    install -d -m 700 "$HOME/.ssh"
    if [ ! -f "$KEY" ]; then
        ssh-keygen -q -t ed25519 -N '' -C "winnie-cal-relay" -f "$KEY"
        printf 'generated %s\n' "$KEY"
    fi
    chmod 600 "$KEY"
    chmod 644 "$KEY.pub"
}

cmd_provision() {
    ensure_key
    local pubkey_b64 options_b64
    pubkey_b64="$(base64 -w0 "$KEY.pub")"
    options_b64="$(printf '%s' "$KEY_OPTIONS" | base64 -w0)"
    $SSH "$HOST" 'true' || die "cannot reach $HOST"
    $SSH "$HOST" bash -s -- "$REMOTE_USER" "$REMOTE_PORT" "$options_b64" "$pubkey_b64" <<'REMOTE'
set -euo pipefail
user="$1"; port="$2"; options="$(printf '%s' "$3" | base64 -d)"; pubkey="$(printf '%s' "$4" | base64 -d)"
if ! id "$user" >/dev/null 2>&1; then
    useradd --system --home-dir "/var/lib/$user" --create-home --shell /usr/sbin/nologin "$user"
fi
home="$(getent passwd "$user" | cut -d: -f6)"
install -d -m 700 -o "$user" -g "$user" "$home/.ssh"
printf '%s %s\n' "$options" "$pubkey" > "$home/.ssh/authorized_keys"
chown "$user:$user" "$home/.ssh/authorized_keys"
chmod 600 "$home/.ssh/authorized_keys"
settings="$(sshd -T)"
if ! grep -q '^allowtcpforwarding yes' <<<"$settings"; then
    echo "error: sshd does not allow TCP forwarding" >&2
    exit 1
fi
if ! grep -q '^gatewayports no' <<<"$settings"; then
    echo "error: sshd GatewayPorts must stay 'no' (the listener is loopback-only)" >&2
    exit 1
fi
if ss -ltn | grep -q "127.0.0.1:$port"; then
    echo "error: 127.0.0.1:$port is already in use on this host" >&2
    exit 1
fi
echo "provisioned $user; loopback port $port is free"
REMOTE
}

cmd_check() {
    [ -f "$KEY" ] || die "missing $KEY; run provision"
    local mode
    mode="$(stat -c %a "$KEY")"
    [ "$mode" = "600" ] || die "$KEY mode is $mode, expected 600"
    $SSH "$HOST" bash -s -- "$REMOTE_USER" "$REMOTE_PORT" <<'REMOTE'
set -euo pipefail
user="$1"; port="$2"
id "$user" >/dev/null || { echo "missing user $user" >&2; exit 1; }
home="$(getent passwd "$user" | cut -d: -f6)"
grep -qF 'restrict,port-forwarding,permitlisten="127.0.0.1:'"$port"'"' "$home/.ssh/authorized_keys" ||
    { echo "authorized_keys lacks the restricted permitlisten option" >&2; exit 1; }
settings="$(sshd -T)"
grep -q '^allowtcpforwarding yes' <<<"$settings" || { echo "sshd forwarding disabled" >&2; exit 1; }
grep -q '^gatewayports no' <<<"$settings" || { echo "sshd GatewayPorts is not 'no'" >&2; exit 1; }
echo "remote $user and sshd forwarding settings are correct"
REMOTE
    printf 'relay checks passed\n'
}

cmd_test() {
    [ -f "$KEY" ] || die "missing $KEY; run provision"
    local log
    log="$(mktemp)"
    trap 'rm -f "$log"' EXIT
    $SSH -i "$KEY" -o IdentitiesOnly=yes -N -T \
        -o ExitOnForwardFailure=yes -o BatchMode=yes \
        -o ControlMaster=no -o ControlPath=none \
        -R "127.0.0.1:$REMOTE_PORT:127.0.0.1:5232" "$REMOTE_USER@$HOST" 2>"$log" &
    local pid=$!
    sleep 2
    if kill -0 "$pid" 2>/dev/null; then
        if $SSH "$HOST" "ss -ltn | grep -q '127.0.0.1:$REMOTE_PORT'"; then
            printf 'tunnel is up: %s:127.0.0.1:%s -> 127.0.0.1:5232\n' "$HOST" "$REMOTE_PORT"
        else
            cat "$log" >&2
            kill "$pid" 2>/dev/null || true
            die "remote listener did not appear"
        fi
    else
        cat "$log" >&2
        die "tunnel exited immediately"
    fi
    kill "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
}

usage() {
    cat <<'USAGE'
usage: scripts/calendar-relay.sh <provision|check|test>

  provision  create ~/.ssh/winnie-cal-relay and the restricted remote account
  check      verify the remote user, key options and sshd settings
  test       open the tunnel briefly and assert the remote listener exists
USAGE
}

case "${1:-}" in
    provision) cmd_provision ;;
    check) cmd_check ;;
    test) cmd_test ;;
    help|-h|--help|"") usage ;;
    *) usage; exit 2 ;;
esac
