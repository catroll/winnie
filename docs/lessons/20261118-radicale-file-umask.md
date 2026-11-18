# Radicale rejects `file_umask`; use the systemd unit's `UMask`

Symptom: `winnie-radicale.service` enters a restart loop and the journal says:

    [CRITICAL] Invalid configuration: Invalid option 'file_umask' in section 'storage' in config file '.../config'

Cause: Radicale 3.9.2 has `folder_umask` under `[storage]` but no `file_umask`
option. Setting both makes the whole config invalid, and `Restart=always`
turns that into a restart loop rather than a single failed start.

Check/fix:

    systemctl --user status --no-pager --lines=15 winnie-radicale.service
    "$RADICALE_VENV/bin/radicale" --config ~/.config/radicale/config --version

Keep `folder_umask = 0077`, remove `file_umask`, and put `UMask=0077` on the
unit so files created by the process (items, `.Radicale.props`, caches) are
owner-only too. The installer also runs `chmod -R go-rwx` on the existing
collection because files created before the unit change keep their old mode.

Verified: the unit is `active`, `collections/` and the collection directory are
`700`, `state.sqlite3` is `600`, and the public endpoint still answers `401`
unauthenticated.
