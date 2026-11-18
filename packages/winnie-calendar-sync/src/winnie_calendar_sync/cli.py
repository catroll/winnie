"""Command line for one reconciliation cycle and its status."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import yaml

from .config import ConfigError, RunReport, SyncConfig
from .engine import SyncError
from .runner import run as run_cycle, status as run_status

DEFAULT_CONFIG = Path("~/.config/winnie/schedule-sync.yaml")
CONFIG_ENV = "WINNIE_SCHEDULE_SYNC_CONFIG"


def load_config(path: Path, *, dry_run: bool = False, approve_deletions: bool = False) -> SyncConfig:
    path = Path(path).expanduser()
    if not path.exists():
        raise ConfigError(f"no configuration at {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: expected a YAML mapping")
    password_env = str(raw.get("password_env", "WINNIE_CALDAV_PASSWORD"))
    password = os.environ.get(password_env, "")
    if not password:
        raise ConfigError(f"{password_env} is empty; export the CalDAV password before running")
    root = Path(str(raw["root"])).expanduser()
    state_dir = Path(str(raw.get("state_dir", path.with_name("state")))).expanduser()
    return SyncConfig(
        root=root,
        url=str(raw["url"]),
        collection=str(raw["collection"]),
        username=str(raw["username"]),
        password=password,
        state_dir=state_dir,
        scope_tag=str(raw.get("scope_tag", "日程")),
        timezone=str(raw.get("timezone", "Asia/Shanghai")),
        window_back_weeks=int(raw.get("window_back_weeks", 8)),
        window_forward_weeks=int(raw.get("window_forward_weeks", 16)),
        default_duration_minutes=int(raw.get("default_duration_minutes", 30)),
        done_policy=str(raw.get("done_policy", "keep")),
        max_deletions_per_cycle=int(raw.get("max_deletions_per_cycle", 3)),
        max_deletion_fraction=float(raw.get("max_deletion_fraction", 0.2)),
        timeout_seconds=float(raw.get("timeout_seconds", 20.0)),
        dry_run=dry_run,
        approve_deletions=approve_deletions,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="winnie-calendar-sync", description=__doc__)
    parser.add_argument("--config", default=os.environ.get(CONFIG_ENV, str(DEFAULT_CONFIG)))
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="run one reconciliation cycle")
    run.add_argument("--dry-run", action="store_true", help="print the plan; write nothing")
    run.add_argument("--approve-deletions", action="store_true", help="allow deletions above the guard")
    run.add_argument("--json", action="store_true")

    status = sub.add_parser("status", help="show the last run and whether the collection is reachable")
    status.add_argument("--json", action="store_true")

    verify = sub.add_parser("verify", help="dry-run plus a summary of every planned change")
    verify.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = load_config(
            Path(args.config),
            dry_run=getattr(args, "dry_run", False) or args.command == "verify",
            approve_deletions=getattr(args, "approve_deletions", False),
        )
    except (ConfigError, KeyError, TypeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.command == "status":
        return _status(config, json_output=args.json)
    return _run(config, json_output=args.json, command=args.command)


def _run(config: SyncConfig, *, json_output: bool, command: str) -> int:
    try:
        report = run_cycle(config)
    except (SyncError, ConfigError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # a crash must not look like a clean run
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if json_output:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        _print_report(report, config, command=command)
    return 0 if report.ok else 1


def _print_report(report: RunReport, config: SyncConfig, *, command: str) -> None:
    prefix = "would" if config.dry_run else "did"
    print(
        f"{command}: {prefix} push {report.pushed}, pull {report.pulled}, merge {report.merged}, "
        f"delete {report.deleted}, conflicts {report.conflicts}, held {report.held}, skipped {report.skipped}"
    )
    for action in report.actions:
        print("  " + json.dumps(action, ensure_ascii=False))
    for error in report.errors:
        print(f"  error: {error}", file=sys.stderr)


def _status(config: SyncConfig, *, json_output: bool) -> int:
    try:
        payload = run_status(config)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    reachable = bool(payload["reachable"])
    last_run = payload["last_run"]
    last_success = payload["last_success_at"]
    rows = payload["linked_items"]
    if json_output:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"collection: {payload['collection']}")
        print(f"reachable:  {'yes' if reachable else 'NO'}")
        print(f"linked:     {rows}")
        print(f"last ok:    {last_success or '(never)'}")
        if isinstance(last_run, dict):
            counts = ", ".join(
                f"{name}={last_run.get(name, 0)}"
                for name in ("pushed", "pulled", "merged", "deleted", "conflicts", "held", "skipped")
            )
            print(f"last run:   {last_run.get('finished_at') or last_run.get('started_at')}  {counts}")
            for error in last_run.get("errors", []):
                print(f"  error: {error}")
    return 0 if reachable else 1


if __name__ == "__main__":
    raise SystemExit(main())
