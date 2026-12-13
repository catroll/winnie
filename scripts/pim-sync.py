#!/usr/bin/env python3
"""Compare the WLB schedule with GitPIM, or export it with ``--apply``.

Without ``--apply`` this is read-only: it lists the day items the bridge would
own, fetches the same window from GitPIM, and prints what a write cycle would
create, update or delete. With ``--apply`` it exports WLB -> GitPIM only;
importing GitPIM edits back into Markdown is the next slice.

    python scripts/pim-sync.py
    python scripts/pim-sync.py --json
    python scripts/pim-sync.py --apply --dry-run
    python scripts/pim-sync.py --apply
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API_ROOT = ROOT / "apps" / "api"
sys.path.insert(0, str(API_ROOT))

from winnie_calendar_sync.caldav import CalDAVClient  # noqa: E402
from winnie_calendar_sync.gitpim import (  # noqa: E402
    GitPimClient,
    GitPimError,
    observe,
    select_items,
)
from winnie_calendar_sync.phone_sync import sync_phone  # noqa: E402
from winnie_calendar_sync.pim_sync import export, import_from_gitpim  # noqa: E402

DEFAULT_ROOT = Path.home() / "Projects" / "Mine" / "WLB"
ENV_FILE = Path.home() / ".config" / "winnie" / "pim-sync.env"
STATE_FILE = ROOT / "data" / "pim-sync" / "state.sqlite3"
PHONE_STATE = ROOT / "data" / "phone-sync" / "state.sqlite3"
PHONE_DB = ROOT / "data" / "winnie.db"


def load_env(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def latest_device(db_path: Path) -> str:
    if not db_path.is_file():
        return ""
    connection = sqlite3.connect(db_path)
    try:
        row = connection.execute(
            "SELECT id FROM phone_devices ORDER BY last_seen_at DESC LIMIT 1"
        ).fetchone()
    finally:
        connection.close()
    return str(row[0]) if row else ""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument(
        "--url",
        default=os.environ.get("GITPIM_URL", "http://127.0.0.1:8795"),
    )
    parser.add_argument("--days-back", type=int, default=56)
    parser.add_argument("--days-forward", type=int, default=364)
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="write to GitPIM; without it nothing is changed",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="with --apply, plan but do not write",
    )
    parser.add_argument("--calendar", default="work")
    parser.add_argument("--state", type=Path, default=STATE_FILE)
    parser.add_argument("--approve-deletions", action="store_true")
    parser.add_argument(
        "--no-phone",
        dest="phone",
        action="store_false",
        help="do not import the phone-local calendar snapshot",
    )
    parser.add_argument("--phone-db", type=Path, default=PHONE_DB)
    parser.add_argument("--phone-calendar", default="Phone")
    parser.add_argument(
        "--phone-device",
        default="",
        help="device id; empty uses WINNIE_PHONE_DEVICE, then the most recently seen phone",
    )
    parser.add_argument(
        "--import",
        dest="do_import",
        action="store_true",
        help="also import GitPIM events and edits back into the week files",
    )
    return parser.parse_args()


def main() -> int:
    load_env(ENV_FILE)
    load_env(API_ROOT / ".env")
    args = parse_args()
    token = os.environ.get("GITPIM_API_KEY", "").strip()
    if not token:
        print(
            "GITPIM_API_KEY is not set; put it in ~/.config/winnie/pim-sync.env",
            file=sys.stderr,
        )
        return 2
    today = date.today()
    since = today - timedelta(days=args.days_back)
    until = today + timedelta(days=args.days_forward)
    selection = select_items(args.root, since=since, until=until)
    try:
        client = GitPimClient(args.url, token)
        remote = client.events(since=since, until=until)
    except GitPimError as exc:
        print(f"gitpim: {exc}", file=sys.stderr)
        return 1
    if args.apply:
        phone_payload = None
        if args.phone:
            from winnie_api.settings import load_settings

            settings = load_settings()
            caldav_password = os.environ.get(
                settings.schedule_sync.password_env, ""
            ).strip()
            mirror_client = (
                CalDAVClient(
                    settings.schedule_sync.url,
                    settings.schedule_sync.mirror_collection,
                    settings.schedule_sync.username,
                    caldav_password,
                )
                if caldav_password
                else None
            )
            device_id = (
                args.phone_device
                or os.environ.get("WINNIE_PHONE_DEVICE", "").strip()
                or latest_device(args.phone_db)
            )
            phone = sync_phone(
                args.phone_db,
                args.root,
                names=(args.phone_calendar,),
                since=since,
                until=until,
                state_path=PHONE_STATE,
                device_id=device_id,
                approve_deletions=args.approve_deletions,
                apply=not args.dry_run,
                mirror_client=mirror_client,
                mirror_collection=settings.schedule_sync.mirror_collection,
                gitpim_client=client,
                gitpim_calendar="work",
            )
            phone_payload = phone.as_dict()
        try:
            report = export(
                args.root,
                client,
                since=since,
                until=until,
                state_path=args.state,
                calendar=args.calendar,
                apply=not args.dry_run,
                approve_deletions=args.approve_deletions,
            )
        except GitPimError as exc:
            print(f"gitpim: {exc}", file=sys.stderr)
            return 1
        payload = report.as_dict()
        payload["window"] = {"from": since.isoformat(), "to": until.isoformat()}
        if phone_payload is not None:
            payload["phone"] = phone_payload
        if args.do_import:
            imported = import_from_gitpim(
                args.root,
                client,
                since=since,
                until=until,
                state_path=args.state,
                calendar=args.calendar,
                apply=not args.dry_run,
            )
            payload["import"] = imported.as_dict()
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(
                f"window {since} .. {until}: created {len(report.created)}, "
                f"updated {len(report.updated)}, deleted {len(report.deleted)}, "
                f"held {len(report.held)}, skipped {report.skipped}"
            )
            if phone_payload is not None:
                print(
                    f"  phone: created {len(phone_payload['created'])}, "
                    f"updated {len(phone_payload['updated'])}, "
                    f"deleted {len(phone_payload['deleted'])}, "
                    f"held {len(phone_payload['held'])}"
                )
            if args.do_import:
                print(
                    f"  import: adopted {len(imported.adopted)}, "
                    f"updated {len(imported.updated)}, "
                    f"held {len(imported.held)}, skipped {imported.skipped}"
                )
            for error in report.errors:
                print(f"  error {error}")
        ok = report.ok and (not args.do_import or imported.ok)
        return 0 if ok else 1
    report = observe(selection.items, remote)
    report["window"] = {"from": since.isoformat(), "to": until.isoformat()}
    report["unpaired"] = list(selection.unpaired)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    print(
        f"window {since} .. {until}: {len(selection.items)} local, "
        f"{len(remote)} remote"
    )
    for row in report["would_create"]:
        print(f"  create   {row['date']} {row['summary']}")
    for row in report["would_import"]:
        print(f"  import   {row['date']} {row['title']}")
    for row in report["would_update"]:
        print(f"  update   {row['uid']} {row['fields']}")
    for row in report["untagged_remote"]:
        print(f"  untagged {row['id']} {row['title']}")
    for line in selection.unpaired:
        print(f"  unpaired {line}")
    if not any(
        report[key]
        for key in ("would_create", "would_import", "would_update", "untagged_remote")
    ) and not selection.unpaired:
        print("  in sync")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
