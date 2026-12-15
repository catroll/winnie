"""One-way export of the phone contact snapshot into a Radicale address book.

The Android app uploads its address book to ``phone_contacts``; this module
turns that snapshot into vCard 3.0 resources under ``/winnie/contacts/``. The
phone is authoritative: a changed row overwrites the resource, a new row is
created with ``If-None-Match: *`` and a vanished row is DELETEd under the same
deletion guards the calendar path uses.

The state database keys a resource by ``(device_id, external_id)`` and stores
the href, ETag and a hash of the rendered vCard. That hash is what makes a
repeated sync a no-op: an unchanged contact is not re-rendered with a fresh
``REV`` and not PUT at all. Deleted rows stay behind as tombstones
(``deleted_at``) so a contact that comes back is created again instead of
leaving an orphaned resource behind.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .caldav import CalDAVClient, CalDAVError

VCARD_CONTENT_TYPE = "text/vcard; charset=utf-8"

SCHEMA = """
CREATE TABLE IF NOT EXISTS contacts (
    device_id TEXT NOT NULL,
    external_id TEXT NOT NULL,
    uid TEXT NOT NULL,
    href TEXT NOT NULL,
    etag TEXT NOT NULL DEFAULT '',
    content_hash TEXT NOT NULL,
    deleted_at TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (device_id, external_id)
);
"""


@dataclass(frozen=True)
class ContactRow:
    """One row of the phone's contact snapshot."""

    external_id: str
    display_name: str
    numbers: list[str]
    emails: list[str]
    organization: str
    starred: bool
    birthdays: list[dict[str, object]]


class _ContactsState:
    """The per-device link table; read-only mode is used by a dry run."""

    def __init__(self, directory: Path, *, read_only: bool = False) -> None:
        self.directory = Path(directory).expanduser()
        self.path = self.directory / "state.sqlite3"
        self.read_only = read_only
        self._db: sqlite3.Connection | None = None
        if read_only:
            if not self.path.is_file():
                return
            try:
                self._db = sqlite3.connect(
                    f"{self.path.resolve().as_uri()}?mode=ro", uri=True
                )
            except sqlite3.Error:
                # An unreadable database is an empty link table for planning;
                # the dry run must not repair or create anything.
                self._db = None
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        os.chmod(self.directory, 0o700)
        self._db = sqlite3.connect(self.path)
        self._db.executescript(SCHEMA)
        self._db.commit()
        self._owner_only()

    def close(self) -> None:
        if self._db is not None:
            self._db.close()
            self._db = None
        if not self.read_only:
            self._owner_only()

    def _owner_only(self) -> None:
        for suffix in ("", "-wal", "-shm"):
            path = Path(f"{self.path}{suffix}")
            if path.exists():
                os.chmod(path, 0o600)

    def links(self, device_id: str) -> dict[str, dict[str, str]]:
        """Return live links for one device, keyed by external id."""
        if self._db is None:
            return {}
        try:
            rows = self._db.execute(
                "SELECT external_id, uid, href, etag, content_hash"
                " FROM contacts WHERE device_id = ? AND deleted_at IS NULL",
                (device_id,),
            ).fetchall()
        except sqlite3.OperationalError as exc:
            # A dry run may point at an older database without the table; plan
            # from an empty link table then. A real run must fail loudly.
            if self.read_only or "no such table" in str(exc):
                return {}
            raise
        return {
            str(external_id): {
                "uid": str(uid),
                "href": str(href),
                "etag": str(etag),
                "content_hash": str(content_hash),
            }
            for external_id, uid, href, etag, content_hash in rows
        }

    def save(
        self,
        device_id: str,
        external_id: str,
        *,
        uid: str,
        href: str,
        etag: str,
        content_hash: str,
    ) -> None:
        assert self._db is not None
        self._db.execute(
            "INSERT INTO contacts"
            " (device_id, external_id, uid, href, etag, content_hash, deleted_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, NULL, ?)"
            " ON CONFLICT(device_id, external_id) DO UPDATE SET uid=excluded.uid,"
            " href=excluded.href, etag=excluded.etag,"
            " content_hash=excluded.content_hash, deleted_at=NULL,"
            " updated_at=excluded.updated_at",
            (device_id, external_id, uid, href, etag, content_hash, _now()),
        )
        self._db.commit()

    def mark_deleted(self, device_id: str, external_id: str) -> None:
        assert self._db is not None
        now = _now()
        self._db.execute(
            "UPDATE contacts SET deleted_at = ?, etag = '', updated_at = ?"
            " WHERE device_id = ? AND external_id = ?",
            (now, now, device_id, external_id),
        )
        self._db.commit()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _rev() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _escape(value: str) -> str:
    """Escape an RFC 2426/6350 text value (FN, N components, ORG)."""
    escaped = value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return escaped.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n")


def _clean(values: list[str]) -> list[str]:
    """Trim property values and drop the ones that are blank after trimming."""
    return [text for value in values if (text := value.strip())]


def _identity(device_id: str, external_id: str) -> tuple[str, str]:
    digest = hashlib.sha1(f"{device_id}:{external_id}".encode("utf-8")).hexdigest()
    uid = f"winnie-phone-{digest[:16]}"
    return uid, f"{uid}.vcf"


def _birthday(row: ContactRow) -> str:
    """Render the first birthday entry; anniversaries are not BDAY values."""
    for entry in row.birthdays:
        if str(entry.get("type") or "").strip().casefold() != "birthday":
            continue
        try:
            month = int(entry["month"])  # type: ignore[arg-type]
            day = int(entry["day"])  # type: ignore[arg-type]
        except (KeyError, TypeError, ValueError):
            continue
        if not (1 <= month <= 12 and 1 <= day <= 31):
            continue
        year_value = entry.get("year")
        if year_value is None or str(year_value).strip() == "":
            return f"--{month:02d}-{day:02d}"
        try:
            year = int(year_value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return f"--{month:02d}-{day:02d}"
        if year <= 0:
            return f"--{month:02d}-{day:02d}"
        return f"{year:04d}{month:02d}{day:02d}"
    return ""


def _render_vcard(row: ContactRow, uid: str, *, rev: str | None = None) -> bytes:
    """Render a vCard 3.0 body with CRLF line endings.

    ``rev`` is omitted when the body is only used to compute the content hash:
    a fresh timestamp on every run would otherwise make every contact look
    changed. The actual PUT always carries one.
    """
    numbers = _clean(row.numbers)
    emails = _clean(row.emails)
    display = row.display_name.strip()
    organization = row.organization.strip()
    # FN is mandatory. A snapshot row may have a number but no name; fall back
    # to the first number, then the first email, then the organisation.
    fallback = (numbers[0] if numbers else "") or (emails[0] if emails else "")
    name = display or fallback or organization

    lines = ["BEGIN:VCARD", "VERSION:3.0", f"UID:{uid}", f"FN:{_escape(name)}"]
    parts = display.split(" ")
    if len(parts) == 2 and all(parts):
        # Western order: the first word is the given name, the second the family.
        lines.append(f"N:{_escape(parts[1])};{_escape(parts[0])};;;")
    elif display:
        lines.append(f"N:{_escape(display)};;;;")
    else:
        lines.append("N:;;;;")
    if rev:
        lines.append(f"REV:{rev}")
    lines.extend(f"TEL;TYPE=CELL:{number}" for number in numbers)
    lines.extend(f"EMAIL;TYPE=INTERNET:{email}" for email in emails)
    if organization:
        lines.append(f"ORG:{_escape(organization)}")
    bday = _birthday(row)
    if bday:
        lines.append(f"BDAY:{bday}")
    if row.starred:
        lines.append("X-WINNIE-STARRED:TRUE")
    lines.append("END:VCARD")
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


def _content_hash(row: ContactRow, uid: str) -> str:
    return hashlib.sha256(_render_vcard(row, uid)).hexdigest()


def sync_contacts(
    *,
    rows: list[ContactRow],
    client: CalDAVClient,
    state_dir: Path,
    device_id: str,
    max_deletions: int = 10,
    max_deletion_fraction: float = 0.2,
    dry_run: bool = False,
) -> dict[str, object]:
    """Export one device's contact snapshot to the Radicale address book.

    The report is JSON-serialisable: ``created``/``updated``/``deleted`` are
    counts of writes that succeeded (of writes that would succeed in a dry
    run), ``skipped`` counts snapshot rows with no name, number or email, and
    ``errors`` holds one message per failed request. A failed request never
    aborts the run and its row is retried on the next sync.

    Deletions are withheld when the snapshot has no usable contact, when more
    than ``max_deletions`` rows vanished, or when more than
    ``max_deletion_fraction`` of the linked rows vanished once at least ten
    rows are linked. Creates and updates still run; the withheld external ids
    are listed under ``guards``.
    """
    desired: dict[str, tuple[ContactRow, str, str]] = {}
    skipped = 0
    for row in rows:
        numbers = _clean(row.numbers)
        emails = _clean(row.emails)
        if not row.display_name.strip() and not numbers and not emails:
            skipped += 1
            continue
        uid, href = _identity(device_id, row.external_id)
        desired[row.external_id] = (row, uid, href)

    errors: list[str] = []
    guards: dict[str, object] = {
        "blocked": False,
        "reasons": [],
        "skipped_deletions": [],
    }
    report: dict[str, object] = {
        "created": 0,
        "updated": 0,
        "deleted": 0,
        "skipped": skipped,
        "guards": guards,
        "errors": errors,
    }

    state = _ContactsState(state_dir, read_only=dry_run)
    try:
        linked = state.links(device_id)

        vanished = sorted(
            external_id for external_id in linked if external_id not in desired
        )
        reasons: list[str] = []
        if vanished:
            if not desired:
                reasons.append("empty_snapshot")
            if len(vanished) > max_deletions:
                reasons.append("max_deletions")
            if (
                len(linked) >= 10
                and len(vanished) / len(linked) > max_deletion_fraction
            ):
                reasons.append("max_deletion_fraction")
        blocked = bool(vanished and reasons)
        guards["blocked"] = blocked
        if blocked:
            guards["reasons"] = reasons
            guards["skipped_deletions"] = vanished

        for external_id in sorted(desired):
            row, uid, href = desired[external_id]
            digest = _content_hash(row, uid)
            previous = linked.get(external_id)
            if previous is not None and previous["content_hash"] == digest:
                continue
            if previous is None:
                if not dry_run:
                    try:
                        _, etag = client.put(
                            href,
                            _render_vcard(row, uid, rev=_rev()),
                            create=True,
                            content_type=VCARD_CONTENT_TYPE,
                        )
                    except CalDAVError as exc:
                        errors.append(f"{external_id}: {exc}")
                        continue
                    state.save(
                        device_id,
                        external_id,
                        uid=uid,
                        href=href,
                        etag=etag,
                        content_hash=digest,
                    )
                report["created"] = int(report["created"]) + 1
                continue

            if not dry_run:
                etag_value = previous["etag"] or None
                try:
                    _, etag = client.put(
                        href,
                        _render_vcard(row, uid, rev=_rev()),
                        etag=etag_value,
                        content_type=VCARD_CONTENT_TYPE,
                    )
                except CalDAVError as exc:
                    errors.append(f"{external_id}: {exc}")
                    continue
                state.save(
                    device_id,
                    external_id,
                    uid=uid,
                    href=href,
                    etag=etag or previous["etag"],
                    content_hash=digest,
                )
            report["updated"] = int(report["updated"]) + 1

        if not blocked:
            for external_id in vanished:
                previous = linked[external_id]
                href = previous["href"]
                if not dry_run:
                    try:
                        client.delete(href, etag=previous["etag"] or None)
                    except CalDAVError as exc:
                        errors.append(f"{external_id}: {exc}")
                        continue
                    state.mark_deleted(device_id, external_id)
                report["deleted"] = int(report["deleted"]) + 1
    finally:
        state.close()

    return report


__all__ = ["ContactRow", "VCARD_CONTENT_TYPE", "sync_contacts"]
