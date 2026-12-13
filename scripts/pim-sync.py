#!/usr/bin/env python3
"""Compare the WLB schedule with GitPIM, read-only.

This is the observation half of the GitPIM bridge. It never writes: it lists
the day items the bridge would own, fetches the same window from GitPIM, and
prints what a later write cycle would create, update or import. Run it for a
few days and compare before enabling writes.

    python scripts/pim-sync.py
    python scripts/pim-sync.py --json
    python scripts/pim-sync.py --days-back 14 --days-forward 30
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API_ROOT = ROOT / "apps" / "api"
sys.path.insert(0, str(API_ROOT))

from winnie_calendar_sync.gitpim import (  # noqa: E402
    GitPimClient,
    GitPimError,
    observe,
    select_items,
)

DEFAULT_ROOT = Path.home() / "Projects" / "Mine" / "WLB"
ENV_FILE = Path.home() / ".config" / "winnie" / "pim-sync.env"


def load_env(path: Path) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument(
        "--url",
        default=os.environ.get("GITPIM_URL", "http://127.0.0.1:8795"),
    )
    parser.add_argument("--days-back", type=int, default=56)
    parser.add_argument("--days-forward", type=int, default=112)
    parser.add_argument("--json", action="store_true")
    return parser.parse_args()


def main() -> int:
    load_env(ENV_FILE)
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
        remote = GitPimClient(args.url, token).events(since=since, until=until)
    except GitPimError as exc:
        print(f"gitpim: {exc}", file=sys.stderr)
        return 1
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
