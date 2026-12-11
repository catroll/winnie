#!/usr/bin/env bash
# Register the Winnie Android apps as tinyauth OIDC clients (root).
#
# Both apps share one confidential client: the assistant returns to
# dev.winnie.app:/oauth, the monitor to dev.winnie.monitor:/oauth, and tinyauth
# accepts a comma-separated trusted list. The app only ever sees a one-time
# code; the API holds the secret. The KeePass entry 主机/eqr/winnie-oidc is
# authoritative and /etc/tinyauth/tinyauth.env is the runtime copy.
#
# Idempotent: a second run with the same client id and redirect list changes
# nothing; a changed redirect list is rewritten in place and the unit restarted.
#
# Usage (needs root for the root-owned env file and the unit restart):
#     sudo bash scripts/tinyauth-oidc-client.sh
#
# Exit codes: 0 configured or already current, 1 failure (env file restored).
set -euo pipefail

KP=${KP:-/home/catroll/.agents/skills/keepass/scripts/kp}
RUN_AS=${RUN_AS:-catroll}
ENTRY=${ENTRY:-主机/eqr/winnie-oidc}
ENVFILE=${ENVFILE:-/etc/tinyauth/tinyauth.env}
UNIT=${UNIT:-tinyauth}
REDIRECTS=${REDIRECTS:-dev.winnie.app:/oauth,dev.winnie.monitor:/oauth}
KEY=TINYAUTH_OIDC_CLIENTS_WINNIE

die() { printf 'error: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "run as root: sudo bash $0"
[ -f "$ENVFILE" ] || die "missing $ENVFILE"

# Read the credential as its owner so HOME and the key-file defaults are right.
client_id=$(runuser -u "$RUN_AS" -- "$KP" get "$ENTRY" username) || die "cannot read $ENTRY from the vault"
secret=$(runuser -u "$RUN_AS" -- "$KP" get "$ENTRY" password) || die "cannot read $ENTRY from the vault"
[ -n "$client_id" ] || die "$ENTRY has no username (client id)"
[ -n "$secret" ] || die "$ENTRY has no password (client secret)"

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

backup="$ENVFILE.bak.$(date +%Y%m%d%H%M%S)"
cp -a "$ENVFILE" "$backup"

if grep -q "^${KEY}_CLIENTID=" "$ENVFILE"; then
    existing=$(sed -n "s/^${KEY}_CLIENTID=//p" "$ENVFILE" | head -1)
    [ "$existing" = "$client_id" ] ||
        die "$ENVFILE holds a different ${KEY}_CLIENTID ($existing); remove it by hand first"
    current=$(sed -n "s/^${KEY}_TRUSTEDREDIRECTURIS=//p" "$ENVFILE" | head -1)
    if [ "$current" = "$REDIRECTS" ]; then
        rm -f "$backup"
        printf 'already registered in %s (client %s); nothing changed\n' "$ENVFILE" "$client_id"
        exit 0
    fi
    sed -i "s#^${KEY}_TRUSTEDREDIRECTURIS=.*#${KEY}_TRUSTEDREDIRECTURIS=${REDIRECTS}#" "$ENVFILE"
    chmod 0640 "$ENVFILE"
    chown root:catroll "$ENVFILE"
    if restart_and_probe; then
        printf 'updated redirect URIs to %s; tinyauth restarted (backup: %s)\n' "$REDIRECTS" "$backup"
        exit 0
    fi
    printf 'error: tinyauth did not come back; restoring %s\n' "$backup" >&2
    cp -a "$backup" "$ENVFILE"
    systemctl restart "$UNIT" || true
    exit 1
fi

printf '\n# Winnie Android apps: one OIDC client, two custom-scheme redirects\n# (added %s by %s). The apps post their one-time code to the Winnie API,\n# which redeems it here with this secret.\n%s_CLIENTID=%s\n%s_CLIENTSECRET=%s\n%s_NAME=Winnie\n%s_TRUSTEDREDIRECTURIS=%s\n' \
    "$(date +%F)" "$(basename "$0")" \
    "$KEY" "$client_id" "$KEY" "$secret" "$KEY" "$KEY" "$REDIRECTS" >>"$ENVFILE"
chmod 0640 "$ENVFILE"
chown root:catroll "$ENVFILE"

if restart_and_probe; then
    printf 'registered %s; tinyauth restarted (backup: %s)\n' "$client_id" "$backup"
    exit 0
fi

printf 'error: tinyauth did not come back; restoring %s\n' "$backup" >&2
cp -a "$backup" "$ENVFILE"
systemctl restart "$UNIT" || true
exit 1
