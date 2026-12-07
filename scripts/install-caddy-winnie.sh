#!/usr/bin/env bash
# Install the Winnie console and API behind the host's Caddy TLS site.
#
# Caddy terminates TLS with the existing *.hosts.d3v.cn certificate, serves the
# built console from /usr/share/caddy/winnie, and proxies /api/* plus the health
# routes to the loopback API. /etc/caddy and /usr/share/caddy are root-owned, so
# this script runs as root:
#
#   sudo scripts/install-caddy-winnie.sh            install/refresh, validate, reload
#   sudo scripts/install-caddy-winnie.sh --check    diff the installed block vs git
#   sudo scripts/install-caddy-winnie.sh --remove   strip the block, reload
#
# The block is tracked in deploy/caddy/winnie-console.caddy. The script backs up
# /etc/caddy/Caddyfile, validates before reloading, and restores the backup if
# validation or the reload fails.

set -euo pipefail

ROOT="${ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
SNIPPET="$ROOT/deploy/caddy/winnie-console.caddy"
DIST="$ROOT/apps/admin/dist"
CONF="${CADDYFILE:-/etc/caddy/Caddyfile}"
WEBROOT="${WEBROOT:-/usr/share/caddy/winnie}"
BEGIN='# >>> winnie-console'
END='# <<< winnie-console'

die() {
    printf 'error: %s\n' "$*" >&2
    exit 1
}

[ -f "$SNIPPET" ] || die "missing snippet: $SNIPPET"
[ -f "$CONF" ] || die "missing Caddyfile: $CONF"
command -v caddy >/dev/null || die "caddy is not on PATH"

strip_block() {
    awk -v b="$BEGIN" -v e="$END" '
        $0 == b { skip = 1; next }
        $0 == e { skip = 0; next }
        !skip { print }
    ' "$1"
}

installed_block() {
    awk -v b="$BEGIN" -v e="$END" '
        $0 == b { print; inside = 1; next }
        $0 == e { print; exit }
        inside { print }
    ' "$1"
}

require_root() {
    [ "$(id -u)" -eq 0 ] || die "run as root: sudo $0 $*"
}

reload() {
    systemctl reload caddy
}

install_console() {
    [ -f "$DIST/index.html" ] || die "no build at $DIST; run: make admin-build"
    install -d "$WEBROOT"
    rm -rf "$WEBROOT"
    cp -a "$DIST" "$WEBROOT"
    chmod -R a+rX "$WEBROOT"
    printf 'copied %s -> %s\n' "$DIST" "$WEBROOT"
}

# Copy the build into the web root without replacing the directory itself.
#
# ``install`` above removes and recreates $WEBROOT, which needs write access to
# its parent (root-owned). This action only writes inside it, so a checkout that
# built the console can deploy it when the directory is writable, and no Caddy
# config is touched.
install_dist() {
    [ -f "$DIST/index.html" ] || die "no build at $DIST; run: make admin-build"
    [ -d "$WEBROOT" ] || die "$WEBROOT does not exist; run: sudo $0 install"
    [ -w "$WEBROOT" ] || die "$WEBROOT is not writable; run: sudo $0 install"
    cp -a "$DIST/." "$WEBROOT/"
    chmod -R a+rX "$WEBROOT"
    # Drop files this build no longer ships (old hashed bundles), so the root
    # cannot accumulate a copy of every console ever built.
    ( cd "$WEBROOT" && find . -type f -printf '%P\n' ) | while IFS= read -r rel; do
        [ -e "$DIST/$rel" ] || rm -f -- "$WEBROOT/$rel"
    done
    printf 'copied %s -> %s\n' "$DIST" "$WEBROOT"
}

action="${1:-install}"
action="${action#--}"

case "$action" in
    dist)
        install_dist
        exit 0
        ;;
    check)
        [ -f "$CONF" ] || die "missing Caddyfile: $CONF"
        # awk 1 guarantees a trailing newline on both sides, so a file that
        # merely lacks one at EOF is not reported as drift.
        if diff -u <(awk 1 "$SNIPPET") <(installed_block "$CONF" | awk 1); then
            printf 'in sync: %s\n' "$CONF"
        else
            printf 'drift: the installed block differs from %s\n' "$SNIPPET" >&2
            exit 1
        fi
        ;;
    remove)
        require_root "$@"
        backup="$CONF.bak.$(date +%Y%m%d%H%M%S)"
        cp -p "$CONF" "$backup"
        strip_block "$CONF" >"$CONF.tmp"
        mv "$CONF.tmp" "$CONF"
        caddy validate --config "$CONF" --adapter caddyfile
        reload
        printf 'removed the winnie block from %s (backup %s)\n' "$CONF" "$backup"
        ;;
    install)
        require_root "$@"
        install_console
        backup="$CONF.bak.$(date +%Y%m%d%H%M%S)"
        cp -p "$CONF" "$backup"
        trap 'printf "restoring %s\n" "$backup" >&2; cp -p "$backup" "$CONF"; reload || true' ERR
        strip_block "$CONF" >"$CONF.tmp"
        cat "$SNIPPET" >>"$CONF.tmp"
        printf '\n' >>"$CONF.tmp"
        mv "$CONF.tmp" "$CONF"
        caddy validate --config "$CONF" --adapter caddyfile
        reload
        trap - ERR
        printf 'installed %s (backup %s)\n' "$CONF" "$backup"
        ;;
    *)
        printf 'usage: %s [install|--check|--remove]\n' "$0" >&2
        exit 2
        ;;
esac