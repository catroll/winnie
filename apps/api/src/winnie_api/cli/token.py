"""Manage long-lived machine credentials from the host.

A machine token is what a shell client uses instead of a browser session::

    uv run python -m winnie_api.cli.token create --name eqr-task
    uv run python -m winnie_api.cli.token list
    uv run python -m winnie_api.cli.token revoke <id>

The plaintext is printed once, on create. Only its SHA-256 is stored, so a lost
token is replaced, never recovered. ``--scope read`` mints a credential that
cannot mutate anything.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid

from winnie_api.runtime import build_runtime
from winnie_api.settings import get_settings


async def _create(name: str, scope: str, expires_days: int | None, username: str | None) -> int:
    runtime = build_runtime(get_settings())
    if runtime is None or runtime.auth_service is None:
        raise RuntimeError("auth.enabled must be true to create a token")
    await runtime.startup()
    try:
        account = username or await _default_username(runtime)
        plaintext, row = await runtime.auth_service.create_api_token(
            username=account,
            name=name,
            scope=scope,
            expires_days=expires_days,
        )
    finally:
        await runtime.shutdown()
    print(plaintext)
    print(
        f"created token {row.id} for {account} "
        f"(scope={row.scope}, name={row.name!r})",
        file=sys.stderr,
    )
    return 0


async def _default_username(runtime) -> str:
    """Single-user deployments do not want to name the account every time."""
    async with runtime.session_factory() as session:
        from sqlalchemy import select

        from winnie_core.auth.models import User

        rows = list(await session.scalars(select(User).order_by(User.created_at)))
    if len(rows) != 1:
        raise RuntimeError(
            f"{len(rows)} accounts exist; pass --username to choose one"
        )
    return rows[0].username


async def _list(username: str | None) -> int:
    runtime = build_runtime(get_settings())
    if runtime is None or runtime.auth_service is None:
        raise RuntimeError("auth.enabled must be true to list tokens")
    await runtime.startup()
    try:
        account = username or await _default_username(runtime)
        rows = await runtime.auth_service.list_api_tokens(account)
    finally:
        await runtime.shutdown()
    if not rows:
        print("no tokens")
        return 0
    for row in rows:
        used = row.last_used_at.isoformat(timespec="seconds") if row.last_used_at else "-"
        expires = row.expires_at.isoformat(timespec="seconds") if row.expires_at else "never"
        print(f"{row.id}  {row.scope:<5}  {row.name:<24}  last_used={used}  expires={expires}")
    return 0


async def _revoke(username: str | None, token_id: str) -> int:
    runtime = build_runtime(get_settings())
    if runtime is None or runtime.auth_service is None:
        raise RuntimeError("auth.enabled must be true to revoke a token")
    await runtime.startup()
    try:
        account = username or await _default_username(runtime)
        await runtime.auth_service.revoke_api_token(
            username=account, token_id=uuid.UUID(token_id)
        )
    finally:
        await runtime.shutdown()
    print(f"revoked {token_id}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--username", help="account to act on (default: the only one)")
    sub = parser.add_subparsers(dest="command", required=True)

    create = sub.add_parser("create", help="mint a token and print it once")
    create.add_argument("--name", required=True, help="what the token is for")
    create.add_argument(
        "--scope", default="write", choices=["read", "write"], help="read cannot mutate"
    )
    create.add_argument(
        "--expires-days", type=int, default=None, help="omit for no expiry"
    )

    sub.add_parser("list", help="show tokens without their secrets")

    revoke = sub.add_parser("revoke", help="delete a token")
    revoke.add_argument("id")

    args = parser.parse_args(argv)
    try:
        if args.command == "create":
            return asyncio.run(
                _create(args.name, args.scope, args.expires_days, args.username)
            )
        if args.command == "list":
            return asyncio.run(_list(args.username))
        return asyncio.run(_revoke(args.username, args.id))
    except Exception as exc:  # noqa: BLE001 - a CLI reports, it does not traceback
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
