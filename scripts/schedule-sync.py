#!/usr/bin/env python3
"""Run one schedule/calendar reconciliation cycle with the host's settings.

This is the composition root for the bridge: ``apps/api`` owns the YAML and the
resolved paths, the package owns the protocol and the merge. The systemd timer
runs this script; a human can run the same command with ``--dry-run`` first.

    python scripts/schedule-sync.py --dry-run
    python scripts/schedule-sync.py --status
    python scripts/schedule-sync.py --approve-deletions
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API_ROOT = ROOT / "apps" / "api"
sys.path.insert(0, str(API_ROOT))


def load_env(path: Path) -> None:
    """Load simple KEY=VALUE lines, without overriding the environment."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


load_env(API_ROOT / ".env")

from winnie_api.settings import load_settings  # noqa: E402

from winnie_calendar_sync.config import ConfigError, SyncConfig  # noqa: E402
from winnie_calendar_sync.runner import run as run_cycle  # noqa: E402
from winnie_calendar_sync.runner import status as run_status  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--status", action="store_true", help="show reachability and the last run")
    parser.add_argument("--dry-run", action="store_true", help="print the plan, write nothing")
    parser.add_argument("--approve-deletions", action="store_true", help="allow deletions above the guard")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    settings = load_settings()
    section = settings.schedule_sync
    if not section.enabled:
        print("error: schedule_sync.enabled is false", file=sys.stderr)
        return 2
    password = os.environ.get(section.password_env, "")
    if not password:
        print(f"error: {section.password_env} is empty", file=sys.stderr)
        return 2
    try:
        base = SyncConfig(
            root=settings.resolve_schedule_root(),
            url=section.url,
            collection=section.collection,
            username=section.username,
            password=password,
            state_dir=settings.resolve_schedule_sync_state_dir(),
            scope_tag=section.scope_tag,
            timezone=section.timezone,
            window_back_weeks=section.window_back_weeks,
            window_forward_weeks=section.window_forward_weeks,
            default_duration_minutes=section.default_duration_minutes,
            done_policy=section.done_policy,
            max_deletions_per_cycle=section.max_deletions_per_cycle,
            max_deletion_fraction=section.max_deletion_fraction,
            timeout_seconds=section.timeout_seconds,
            dry_run=args.dry_run,
            approve_deletions=args.approve_deletions,
        )
    except (ConfigError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    configs = [("main", replace(base, exclude_tag=section.mirror_scope_tag))]
    if section.mirror_enabled:
        configs.append(
            (
                "mirror",
                replace(
                    base,
                    collection=section.mirror_collection,
                    state_dir=settings.resolve_schedule_mirror_state_dir(),
                    include_tag=section.mirror_scope_tag,
                    import_tag=section.mirror_scope_tag,
                    # Expanded phone-series occurrences are WLB-only; the
                    # mirror carries one RRULE event for the series.
                    exclude_tag="系列实例",
                    # The mirror is a read-only projection: a client writing
                    # into it must never create a second WLB line.
                    one_way=True,
                ),
            )
        )

    if args.status:
        payloads: dict[str, object] = {}
        ok = True
        for name, config in configs:
            try:
                payloads[name] = run_status(config)
                ok = ok and bool(payloads[name]["reachable"])
            except Exception as exc:
                payloads[name] = {"error": f"{type(exc).__name__}: {exc}"}
                ok = False
        if args.json:
            print(json.dumps(payloads, ensure_ascii=False))
        else:
            for name, payload in payloads.items():
                if "error" in payload:
                    print(f"{name}: error: {payload['error']}")
                    continue
                print(f"{name} collection: {payload['collection']}")
                print(f"  reachable: {'yes' if payload['reachable'] else 'NO'}")
                print(f"  linked:    {payload['linked_items']}")
                print(f"  last ok:   {payload['last_success_at'] or '(never)'}")
        return 0 if ok else 1

    reports: dict[str, object] = {}
    ok = True
    for name, config in configs:
        try:
            report = run_cycle(config)
        except Exception as exc:
            print(f"error: {name}: {type(exc).__name__}: {exc}", file=sys.stderr)
            ok = False
            continue
        reports[name] = report
        ok = ok and report.ok
        if not args.json:
            print(
                f"{name}: push {report.pushed}, pull {report.pulled}, "
                f"merge {report.merged}, delete {report.deleted}, "
                f"conflicts {report.conflicts}, held {report.held}, "
                f"skipped {report.skipped}"
            )
            for action in report.actions:
                print("  " + json.dumps(action, ensure_ascii=False))
            for error in report.errors:
                print(f"  error: {error}", file=sys.stderr)
    if args.json:
        print(
            json.dumps(
                {name: report.to_dict() for name, report in reports.items()},
                ensure_ascii=False,
            )
        )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
