#!/usr/bin/env bash
# Register the Winnie Android app as an OIDC client of tinyauth (root).
#
# tinyauth reads its clients from the environment, so the client id/secret are
# appended to /etc/tinyauth/tinyauth.env and the unit is restarted. The KeePass
# entry 主机/eqr/winnie-oidc is authoritative; that file is the runtime copy.
# Idempotent: a second run sees the client already present and changes nothing.
#
# Usage (needs root, writes a root-owned file and restarts the unit):
#     sudo bash scripts/tinyauth-oidc-client.sh
#
# Exit codes: 0 registered or already present, 1 failure (env file restored).
set -euo pipefail

KP=${KP:-/home/catroll/.agents/skills/keepass/scripts/kp}
RUN_AS=${RUN_AS:-catroll}
ENTRY=${ENTRY:-主机/eqr/winnie-oidc}
ENVFILE=${ENVFILE:-/etc/tinyauth/tinyauth.env}
UNIT=${UNIT:-tinyauth}
REDIRECT=${REDIRECT:-dev.winnie.app:/oauth}
KEY=TINYAUTH_OIDC_CLIENTS_WINNIE

die() { printf 'error: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "run as root: sudo bash $0"
[ -f "$ENVFILE" ] || die "missing $ENVFILE"

# Read the credential as its owner so HOME and the key-file defaults are right.
client_id=$(runuser -u "$RUN_AS" -- "$KP" get "$ENTRY" username) || die "cannot read $ENTRY from the vault"
secret=$(runuser -u "$RUN_AS" -- "$KP" get "$ENTRY" password) || die "cannot read $ENTRY from the vault"
[ -n "$client_id" ] || die "$ENTRY has no username (client id)"
[ -n "$secret" ] || die "$ENTRY has no password (client secret)"

if grep -q "^${KEY}_CLIENTID=" "$ENVFILE"; then
    existing=$(sed -n "s/^${KEY}_CLIENTID=//p" "$ENVFILE" | head -1)
    if [ "$existing" = "$client_id" ]; then
        printf 'already registered in %s (client %s); nothing changed\n' "$ENVFILE" "$client_id"
        exit 0
    fi
    die "$ENVFILE has a different ${KEY}_CLIENTID ($existing); remove it by hand first"
fi

backup="$ENVFILE.bak.$(date +%Y%m%d%H%M%S)"
cp -a "$ENVFILE" "$backup"
printf '\n# Winnie Android app: OIDC authorization-code client (added %s by %s).\n# The app opens /authorize in a Custom Tab and POSTs the code to the Winnie\n# API, which redeems it here with this secret.\n%s_CLIENTID=%s\n%s_CLIENTSECRET=%s\n%s_NAME=Winnie\n%s_TRUSTEDREDIRECTURIS=%s\n' \
    "$(date +%F)" "$(basename "$0")" \
    "$KEY" "$client_id" "$KEY" "$secret" "$KEY" "$KEY" "$REDIRECT" >>"$ENVFILE"
chmod 0640 "$ENVFILE"
chown root:catroll "$ENVFILE"

restart_and_probe() {
    systemctl restart "$UNIT"
    local i
    for i in 1 2 3 4 5 6 7 8 9 10; do
        if systemctl is-active --quiet "$UNIT" &&
            curl -fsS -o /dev/null --max-time 2 http://127.0.0.1:3000/; then
            return 0
        fi
        sleep 0.5
    done
    return 1
}

if restart_and_probe; then
    printf 'registered %s; tinyauth restarted (backup: %s)\n' "$client_id" "$backup"
    exit 0
fi

printf 'error: tinyauth did not come back; restoring %s\n' "$backup" >&2
cp -a "$backup" "$ENVFILE"
systemctl restart "$UNIT" || true
exit 1
