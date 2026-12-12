#!/usr/bin/env bash
# Provision and run the home side of the Winnie API relay.
#
# The home line has no usable inbound HTTP: the upstream filter drops 80/443
# and only SSH (22) is known to pass. The API therefore rides an outbound SSH
# reverse tunnel. The home host opens 127.0.0.1:18000 on woodyhosted01, and the
# relay's nginx terminates TLS for a filed name and proxies to that port.
#
#   scripts/api-relay.sh provision   create the key, the remote user and rule
#   scripts/api-relay.sh check       verify the remote side and sshd settings
#   scripts/api-relay.sh test        open the tunnel briefly and prove it
#   scripts/api-relay.sh install     render and start the user unit
#   scripts/api-relay.sh diff        show drift in the installed unit
#
# The nginx server block belongs to the staticize repository
# (staticize/nginx.conf, deployed by tools/deploy-nginx.sh); this script never
# edits it.

set -euo pipefail

ROOT="${ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
HOST="woodyhosted01.hosts.d3v.cn"
REMOTE_USER="winnie-api"
REMOTE_PORT=18000
LOCAL_PORT=8000
REMOTE_AUTH_PORT=18001
LOCAL_AUTH_PORT=3000
KEY="$HOME/.ssh/winnie-api-relay"
UNIT="winnie-api-tunnel.service"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
SSH="ssh -F $HOME/.ssh/config -o BatchMode=yes -o ConnectTimeout=10"
KEY_OPTIONS="restrict,port-forwarding,permitlisten=\"127.0.0.1:$REMOTE_PORT\",permitlisten=\"127.0.0.1:$REMOTE_AUTH_PORT\""

die() { printf 'error: %s\n' "$*" >&2; exit 1; }

ensure_key() {
    install -d -m 700 "$HOME/.ssh"
    if [ ! -f "$KEY" ]; then
        ssh-keygen -q -t ed25519 -N '' -C "winnie-api-relay" -f "$KEY"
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
    $SSH "$HOST" bash -s -- "$REMOTE_USER" "$REMOTE_PORT" "$REMOTE_AUTH_PORT" "$options_b64" "$pubkey_b64" <<'REMOTE'
set -euo pipefail
die() { echo "error: $*" >&2; exit 1; }
user="$1"; port="$2"; auth_port="$3"; options="$(printf '%s' "$4" | base64 -d)"; pubkey="$(printf '%s' "$5" | base64 -d)"
created=0
if ! id "$user" >/dev/null 2>&1; then
    useradd --system --home-dir "/var/lib/$user" --create-home --shell /usr/sbin/nologin "$user"
    created=1
fi
home="$(getent passwd "$user" | cut -d: -f6)"
install -d -m 700 -o "$user" -g "$user" "$home/.ssh"
printf '%s %s\n' "$options" "$pubkey" > "$home/.ssh/authorized_keys"
chown "$user:$user" "$home/.ssh/authorized_keys"
chmod 600 "$home/.ssh/authorized_keys"
settings="$(sshd -T)"
grep -q '^allowtcpforwarding yes' <<<"$settings" || die "sshd does not allow TCP forwarding"
grep -q '^gatewayports no' <<<"$settings" || die "sshd GatewayPorts must stay 'no'"
# A re-provision runs while our own tunnel holds the ports; only a fresh
# account has to find them free, or a restart of the unit would be blocked.
if [ "$created" = "1" ]; then
    for p in "$port" "$auth_port"; do
        if ss -ltn | grep -q "127.0.0.1:$p"; then
            die "127.0.0.1:$p is already in use on this host"
        fi
    done
fi
echo "provisioned $user; loopback ports $port and $auth_port are free"
REMOTE
}

cmd_check() {
    [ -f "$KEY" ] || die "missing $KEY; run provision"
    [ "$(stat -c %a "$KEY")" = "600" ] || die "$KEY must be mode 600"
    $SSH "$HOST" bash -s -- "$REMOTE_USER" "$REMOTE_PORT" <<'REMOTE'
set -euo pipefail
user="$1"; port="$2"
id "$user" >/dev/null || die "missing user $user"
home="$(getent passwd "$user" | cut -d: -f6)"
grep -qF 'restrict,port-forwarding,permitlisten="127.0.0.1:'"$port"'"' "$home/.ssh/authorized_keys" ||
    die "authorized_keys lacks the restricted permitlisten option"
settings="$(sshd -T)"
grep -q '^allowtcpforwarding yes' <<<"$settings" || die "sshd forwarding disabled"
grep -q '^gatewayports no' <<<"$settings" || die "sshd GatewayPorts is not 'no'"
echo "remote $user and sshd forwarding settings are correct"
REMOTE
    printf 'relay checks passed\n'
}

cmd_test() {
    [ -f "$KEY" ] || die "missing $KEY; run provision"
    local log
    log="$(mktemp)"
    trap "rm -f '$log'" EXIT
    $SSH -i "$KEY" -o IdentitiesOnly=yes -N -T \
        -o ExitOnForwardFailure=yes -o BatchMode=yes \
        -o ControlMaster=no -o ControlPath=none \
        -R "127.0.0.1:$REMOTE_PORT:127.0.0.1:$LOCAL_PORT" "$REMOTE_USER@$HOST" 2>"$log" &
    local pid=$!
    sleep 2
    if kill -0 "$pid" 2>/dev/null; then
        if $SSH "$HOST" "ss -ltn | grep -q '127.0.0.1:$REMOTE_PORT'"; then
            printf 'tunnel is up: %s:127.0.0.1:%s -> 127.0.0.1:%s\n' "$HOST" "$REMOTE_PORT" "$LOCAL_PORT"
            $SSH "$HOST" "curl -fsS -m 5 -o /dev/null -w 'healthz=%{http_code}\n' http://127.0.0.1:$REMOTE_PORT/healthz" || true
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

render_unit() {
    sed -e "s|@ROOT@|$ROOT|g" -e "s|@HOME@|$HOME|g" \
        "$ROOT/deploy/systemd/$UNIT.in"
}

cmd_install() {
    [ -f "$KEY" ] || die "missing $KEY; run provision first"
    install -d -m 700 "$UNIT_DIR"
    render_unit >"$UNIT_DIR/$UNIT.tmp"
    install -m 644 "$UNIT_DIR/$UNIT.tmp" "$UNIT_DIR/$UNIT"
    rm -f "$UNIT_DIR/$UNIT.tmp"
    systemctl --user daemon-reload
    systemctl --user enable "$UNIT" >/dev/null
    systemctl --user restart "$UNIT"
    sleep 2
    systemctl --user --no-pager --lines=5 status "$UNIT" >&2 || true
    $SSH "$HOST" "ss -ltn | grep -q '127.0.0.1:$REMOTE_PORT'" ||
        die "remote listener 127.0.0.1:$REMOTE_PORT is missing after install"
    printf 'installed %s; remote 127.0.0.1:%s is up\n' "$UNIT" "$REMOTE_PORT"
}

cmd_diff() {
    local installed="$UNIT_DIR/$UNIT"
    [ -f "$installed" ] || die "missing $installed; run install"
    if ! diff -u <(render_unit) "$installed"; then
        printf 'DRIFT %s\n' "$installed"
        exit 1
    fi
    printf 'no drift in %s\n' "$installed"
}

usage() {
    cat <<'USAGE'
usage: scripts/api-relay.sh <provision|check|test|install|diff>

  provision  create ~/.ssh/winnie-api-relay and the restricted remote account
  check      verify the remote user, key options and sshd settings
  test       open the tunnel briefly and hit /healthz through it
  install    render and start winnie-api-tunnel.service
  diff       compare the installed unit with the tracked template
USAGE
}

case "${1:-}" in
    provision) cmd_provision ;;
    check) cmd_check ;;
    test) cmd_test ;;
    install) cmd_install ;;
    diff) cmd_diff ;;
    help|-h|--help|"") usage ;;
    *) usage; exit 2 ;;
esac
