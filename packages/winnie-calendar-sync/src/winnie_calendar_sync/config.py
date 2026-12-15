"""Configuration for one schedule/calendar pair."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

SCOPES = ("tagged",)
DONE_POLICIES = ("keep", "transparent", "cancel")


class ConfigError(ValueError):
    """The configuration cannot describe a usable sync."""


@dataclass(frozen=True)
class SyncConfig:
    """Everything one cycle needs, with host-specific paths already resolved."""

    root: Path
    url: str
    collection: str
    username: str
    password: str
    state_dir: Path
    scope_tag: str = "日程"
    timezone: str = "Asia/Shanghai"
    window_back_weeks: int = 8
    window_forward_weeks: int = 52
    default_duration_minutes: int = 30
    done_policy: str = "keep"
    max_deletions_per_cycle: int = 3
    max_deletion_fraction: float = 0.2
    timeout_seconds: float = 20.0
    # Tag routing: the main collection excludes `exclude_tag`, a mirror
    # collection includes only `include_tag` and stamps `import_tag` on a
    # calendar-only event it imports, so the same item cannot appear twice.
    include_tag: str = ""
    exclude_tag: str = ""
    import_tag: str = ""
    # A one-way collection is a projection: WLB changes are pushed, remote
    # edits and remote-only events are ignored, and a deleted remote resource
    # is recreated from the line instead of deleting it.
    one_way: bool = False
    dry_run: bool = False
    approve_deletions: bool = False

    def __post_init__(self) -> None:
        if not self.collection.startswith("/") or not self.collection.endswith("/"):
            raise ConfigError("collection must start and end with '/', for example /winnie/wlb/")
        if not self.password:
            raise ConfigError("a CalDAV password is required")
        if self.done_policy not in DONE_POLICIES:
            raise ConfigError(f"done_policy must be one of {DONE_POLICIES}")
        if self.default_duration_minutes <= 0:
            raise ConfigError("default_duration_minutes must be positive")
        if self.max_deletions_per_cycle < 0 or not 0 <= self.max_deletion_fraction <= 1:
            raise ConfigError("deletion thresholds must be non-negative and a fraction at most 1")
        if not self.scope_tag:
            raise ConfigError("scope_tag is required")

    @property
    def base_url(self) -> str:
        return self.url.rstrip("/")

    @property
    def collection_url(self) -> str:
        return f"{self.base_url}{self.collection}"

    def resolved_state_dir(self) -> Path:
        return Path(self.state_dir).expanduser().resolve()


@dataclass
class RunReport:
    """What one cycle did, for the log line and the status command."""

    started_at: str
    finished_at: str = ""
    pushed: int = 0
    pulled: int = 0
    merged: int = 0
    conflicts: int = 0
    deleted: int = 0
    held: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)
    actions: list[dict[str, object]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict[str, object]:
        return {
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "pushed": self.pushed,
            "pulled": self.pulled,
            "merged": self.merged,
            "conflicts": self.conflicts,
            "deleted": self.deleted,
            "held": self.held,
            "skipped": self.skipped,
            "ok": self.ok,
            "errors": list(self.errors),
        }
