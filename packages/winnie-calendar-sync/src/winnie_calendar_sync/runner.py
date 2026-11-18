"""Composition helpers shared by the standalone CLI and the host wrapper."""

from __future__ import annotations

from .caldav import CalDAVClient
from .config import RunReport, SyncConfig
from .engine import Engine
from .state import State


def client_for(config: SyncConfig) -> CalDAVClient:
    return CalDAVClient(
        config.base_url,
        config.collection,
        config.username,
        config.password,
        timeout=config.timeout_seconds,
    )


def run(config: SyncConfig) -> RunReport:
    with State(config.resolved_state_dir()) as state:
        return Engine(config, client_for(config), state).run()


def status(config: SyncConfig) -> dict[str, object]:
    client = client_for(config)
    reachable = client.health()
    with State(config.resolved_state_dir()) as state:
        last_run = state.get_meta("last_run")
        last_success = state.get_meta("last_success_at")
        linked = len(state.links())
    return {
        "collection": config.collection_url,
        "reachable": reachable,
        "linked_items": linked,
        "last_run": last_run,
        "last_success_at": last_success,
        "state_dir": str(config.resolved_state_dir()),
    }


__all__ = ["client_for", "run", "status"]
