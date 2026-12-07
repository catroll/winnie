# The console builds into `dist/`, but Caddy serves a copy of it

## Signal

`make admin-build` succeeded, `apps/admin/dist/assets/index-D0W4QLaa.js` was on
disk with the new pages in it, and the browser still showed the previous
console: task descriptions opened as a textarea, and the "All tasks" navigation
entry did not exist.

```
$ grep -o 'assets/index-[A-Za-z0-9_-]*\.js' /usr/share/caddy/winnie/index.html
assets/index-DcrIiwTu.js          # built Nov 19
$ grep -o 'assets/index-[A-Za-z0-9_-]*\.js' apps/admin/dist/index.html
assets/index-D0W4QLaa.js          # built today
```

## Cause

The Caddy site block has `root * /usr/share/caddy/winnie`, and that directory is
a **copy** made by `scripts/install-caddy-winnie.sh`. Rebuilding writes
`apps/admin/dist`; nothing copies it. The old `make web-service` target did both
(copy + install the Caddyfile), but it needs root, so a code change was routinely
built and never deployed.

## The check

Before concluding a UI change is broken, compare what the server reads with what
was built:

```bash
grep -n 'root \*' /etc/caddy/Caddyfile      # which directory does it serve?
make web-dist-check                          # diff -rq dist vs that directory
```

`make web-dist` copies the build into the web root and prunes files the new build
no longer ships. The directory is owned by the service account, so this needs no
privilege; only creating it or changing the Caddyfile does.

## Why it looked like a bug

Every signal in the repository was green: the build succeeded, the bundle
contained the new strings, `tsc` and the i18n check passed, and the API endpoints
answered. The only stale thing was the directory the browser actually reads, and
nothing in the build output mentions it.

## Rule

A build artifact is not a deployment. Find the path the server serves in its own
configuration and diff the two; if they differ, deploy before debugging.
