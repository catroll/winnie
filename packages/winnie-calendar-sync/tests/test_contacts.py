"""Tests for the one-way phone contact export into the Radicale address book."""

from __future__ import annotations

import hashlib
from pathlib import Path

from winnie_calendar_sync.caldav import CalDAVClient, CalDAVError
from winnie_calendar_sync.contacts import (
    VCARD_CONTENT_TYPE,
    ContactRow,
    sync_contacts,
)

from .conftest import PASSWORD, USER, FakeCalDAV

COLLECTION = "/winnie/contacts/"
DEVICE = "dev1"


def client(calendar: FakeCalDAV) -> CalDAVClient:
    return CalDAVClient(calendar.url, COLLECTION, USER, PASSWORD)


def contact(external_id: str = "c1", **overrides: object) -> ContactRow:
    values: dict[str, object] = {
        "external_id": external_id,
        "display_name": "Ada Lovelace",
        "numbers": ["138 0013 8000"],
        "emails": ["ada@example.com"],
        "organization": "Analytical Engines",
        "starred": False,
        "birthdays": [],
    }
    values.update(overrides)
    return ContactRow(**values)  # type: ignore[arg-type]


def run(
    rows: list[ContactRow],
    calendar: FakeCalDAV,
    tmp_path: Path,
    **overrides: object,
) -> dict[str, object]:
    return sync_contacts(
        rows=rows,
        client=client(calendar),
        state_dir=tmp_path / "contacts-state",
        device_id=DEVICE,
        **overrides,
    )


def uid_for(external_id: str, device_id: str = DEVICE) -> str:
    digest = hashlib.sha1(f"{device_id}:{external_id}".encode("utf-8")).hexdigest()
    return f"winnie-phone-{digest[:16]}"


def href_for(external_id: str, device_id: str = DEVICE) -> str:
    return f"{COLLECTION}{uid_for(external_id, device_id)}.vcf"


def resource_for(external_id: str, device_id: str = DEVICE) -> str:
    """The href as the client sees it, relative to the collection."""
    return f"{uid_for(external_id, device_id)}.vcf"


def vcard(calendar: FakeCalDAV, external_id: str) -> bytes:
    return calendar.items[href_for(external_id)][0]


def test_creates_a_vcard_per_contact(calendar: FakeCalDAV, tmp_path: Path) -> None:
    report = run(
        [
            contact("c1"),
            contact(
                "c2",
                display_name="王小明",
                numbers=["+86 138 0000 0000"],
                emails=[],
                organization="",
                starred=True,
                birthdays=[{"month": 3, "day": 4, "year": 1990, "type": "birthday"}],
            ),
        ],
        calendar,
        tmp_path,
    )

    assert report["created"] == 2, report["errors"]
    assert report["updated"] == 0 and report["deleted"] == 0
    assert report["errors"] == []
    assert len(calendar.items) == 2
    assert href_for("c1") in calendar.items

    body = vcard(calendar, "c1")
    assert body.startswith(b"BEGIN:VCARD\r\nVERSION:3.0\r\n")
    assert body.endswith(b"END:VCARD\r\n")
    assert b"\n" not in body.replace(b"\r\n", b"")
    assert f"UID:{uid_for('c1')}".encode() in body
    assert b"FN:Ada Lovelace" in body
    assert b"N:Lovelace;Ada;;;" in body
    assert b"TEL;TYPE=CELL:138 0013 8000" in body
    assert b"EMAIL;TYPE=INTERNET:ada@example.com" in body
    assert b"ORG:Analytical Engines" in body
    assert b"REV:" in body
    assert b"X-WINNIE-STARRED:TRUE" not in body

    starred = vcard(calendar, "c2")
    assert b"N:\xe7\x8e\x8b\xe5\xb0\x8f\xe6\x98\x8e;;;;" in starred
    assert b"X-WINNIE-STARRED:TRUE" in starred
    assert b"BDAY:19900304" in starred
    assert b"EMAIL" not in starred

    assert calendar.put_headers
    assert all(
        header.get("Content-Type") == VCARD_CONTENT_TYPE
        for header in calendar.put_headers
    )

    directory = tmp_path / "contacts-state"
    assert directory.stat().st_mode & 0o777 == 0o700
    assert (directory / "state.sqlite3").stat().st_mode & 0o777 == 0o600


def test_unchanged_run_makes_no_request(calendar: FakeCalDAV, tmp_path: Path) -> None:
    run([contact()], calendar, tmp_path)
    before = len(calendar.requests)

    report = run([contact()], calendar, tmp_path)

    assert report["created"] == 0 and report["updated"] == 0
    assert report["deleted"] == 0 and report["errors"] == []
    assert [method for method, _ in calendar.requests[before:]] == []


def test_changed_contact_is_put_with_its_etag(
    calendar: FakeCalDAV, tmp_path: Path
) -> None:
    run([contact()], calendar, tmp_path)
    path = href_for("c1")
    old_etag = calendar.items[path][1]

    report = run([contact(display_name="Ada Byron")], calendar, tmp_path)

    assert report["updated"] == 1, report["errors"]
    assert report["created"] == 0
    assert b"FN:Ada Byron" in calendar.items[path][0]
    assert calendar.items[path][1] != old_etag
    assert calendar.put_headers[-1]["If-Match"] == f'"{old_etag}"'


def test_vanished_contact_is_deleted(calendar: FakeCalDAV, tmp_path: Path) -> None:
    run([contact("c1"), contact("c2", display_name="Grace Hopper")], calendar, tmp_path)

    report = run([contact("c1")], calendar, tmp_path)

    assert report["deleted"] == 1, report["errors"]
    assert href_for("c2") not in calendar.items
    assert href_for("c1") in calendar.items
    assert ("DELETE", href_for("c2")) in calendar.requests

    again = run([contact("c1")], calendar, tmp_path)
    assert again["deleted"] == 0


def test_empty_snapshot_guard_skips_deletions(
    calendar: FakeCalDAV, tmp_path: Path
) -> None:
    run([contact()], calendar, tmp_path)
    before = dict(calendar.items)

    report = run([], calendar, tmp_path)

    assert report["deleted"] == 0
    assert report["guards"]["blocked"] is True
    assert report["guards"]["reasons"] == ["empty_snapshot"]
    assert report["guards"]["skipped_deletions"] == ["c1"]
    assert calendar.items == before


def test_deletion_cap_skips_deletions_but_applies_creates(
    calendar: FakeCalDAV, tmp_path: Path
) -> None:
    rows = [
        contact("c1", display_name="One"),
        contact("c2", display_name="Two"),
        contact("c3", display_name="Three"),
    ]
    run(rows, calendar, tmp_path)

    report = run(
        [contact("c3", display_name="Three"), contact("c4", display_name="Four")],
        calendar,
        tmp_path,
        max_deletions=1,
    )

    assert report["created"] == 1, report["errors"]
    assert report["deleted"] == 0
    assert report["guards"]["reasons"] == ["max_deletions"]
    assert report["guards"]["skipped_deletions"] == ["c1", "c2"]
    assert href_for("c4") in calendar.items
    assert href_for("c1") in calendar.items and href_for("c2") in calendar.items


def test_deletion_fraction_guard_needs_ten_linked_rows(
    calendar: FakeCalDAV, tmp_path: Path
) -> None:
    rows = [contact(f"c{index}", display_name=f"Person {index}") for index in range(10)]
    run(rows, calendar, tmp_path)

    report = run(rows[:5], calendar, tmp_path)

    assert report["deleted"] == 0
    assert report["guards"]["blocked"] is True
    assert report["guards"]["reasons"] == ["max_deletion_fraction"]
    assert report["guards"]["skipped_deletions"] == [
        "c5",
        "c6",
        "c7",
        "c8",
        "c9",
    ]
    assert len(calendar.items) == 10


def test_dry_run_plans_without_writing(calendar: FakeCalDAV, tmp_path: Path) -> None:
    report = run([contact()], calendar, tmp_path, dry_run=True)

    assert report["created"] == 1
    assert calendar.items == {}
    assert calendar.requests == []
    assert not (tmp_path / "contacts-state").exists()


def test_dry_run_reads_existing_state_without_writing(
    calendar: FakeCalDAV, tmp_path: Path
) -> None:
    run([contact("c1"), contact("c2", display_name="Grace Hopper")], calendar, tmp_path)
    before = dict(calendar.items)
    state_before = (tmp_path / "contacts-state" / "state.sqlite3").stat().st_mtime_ns

    report = run(
        [contact("c1", display_name="Ada Byron")], calendar, tmp_path, dry_run=True
    )

    assert report["updated"] == 1
    assert report["deleted"] == 1
    assert calendar.items == before
    assert (
        tmp_path / "contacts-state" / "state.sqlite3"
    ).stat().st_mtime_ns == state_before


def test_contacts_without_name_number_or_email_are_skipped(
    calendar: FakeCalDAV, tmp_path: Path
) -> None:
    report = run(
        [
            contact("c1", display_name="", numbers=[], emails=[], organization=""),
            contact("c2", display_name="  ", numbers=["  "], emails=[""], organization=""),
            contact("c3", display_name="", numbers=["10086"], emails=[]),
        ],
        calendar,
        tmp_path,
    )

    assert report["skipped"] == 2
    assert report["created"] == 1
    assert href_for("c1") not in calendar.items
    assert href_for("c2") not in calendar.items
    assert b"FN:10086" in vcard(calendar, "c3")


def test_text_values_are_escaped_and_lines_use_crlf(
    calendar: FakeCalDAV, tmp_path: Path
) -> None:
    raw = "Doe, John; Back\\slash\nSecond"
    organization = "ACME, Inc.; Labs"

    run([contact(display_name=raw, organization=organization)], calendar, tmp_path)

    body = vcard(calendar, "c1")
    assert b"FN:Doe\\, John\\; Back\\\\slash\\nSecond\r\n" in body
    assert b"N:Doe\\, John\\; Back\\\\slash\\nSecond;;;;\r\n" in body
    assert b"ORG:ACME\\, Inc.\\; Labs\r\n" in body
    assert b"\n" not in body.replace(b"\r\n", b"")
    assert body.endswith(b"END:VCARD\r\n")


def test_n_splits_only_on_a_single_space(calendar: FakeCalDAV, tmp_path: Path) -> None:
    run(
        [
            contact("c1", display_name="Ada Lovelace"),
            contact("c2", display_name="王小明"),
            contact("c3", display_name="Ada  Lovelace"),
        ],
        calendar,
        tmp_path,
    )

    assert b"N:Lovelace;Ada;;;" in vcard(calendar, "c1")
    assert b"N:\xe7\x8e\x8b\xe5\xb0\x8f\xe6\x98\x8e;;;;" in vcard(calendar, "c2")
    assert b"N:Ada  Lovelace;;;;" in vcard(calendar, "c3")


def test_bday_with_and_without_year(calendar: FakeCalDAV, tmp_path: Path) -> None:
    run(
        [
            contact(
                "c1",
                birthdays=[{"month": 3, "day": 4, "year": 1990, "type": "birthday"}],
            ),
            contact(
                "c2",
                birthdays=[{"month": 12, "day": 25, "type": "Birthday"}],
            ),
            contact(
                "c3",
                birthdays=[{"month": 1, "day": 1, "year": 2000, "type": "anniversary"}],
            ),
        ],
        calendar,
        tmp_path,
    )

    assert b"BDAY:19900304\r\n" in vcard(calendar, "c1")
    assert b"BDAY:--12-25\r\n" in vcard(calendar, "c2")
    assert b"BDAY:" not in vcard(calendar, "c3")


def test_a_reappearing_contact_is_created_again(
    calendar: FakeCalDAV, tmp_path: Path
) -> None:
    run([contact("c1"), contact("c2", display_name="Grace Hopper")], calendar, tmp_path)
    run([contact("c2", display_name="Grace Hopper")], calendar, tmp_path)
    assert href_for("c1") not in calendar.items

    report = run(
        [contact("c1"), contact("c2", display_name="Grace Hopper")], calendar, tmp_path
    )

    assert report["created"] == 1, report["errors"]
    assert href_for("c1") in calendar.items


class FlakyClient:
    """Delegate to a real client but fail the selected hrefs."""

    def __init__(self, inner: CalDAVClient, fail: set[str]) -> None:
        self.inner = inner
        self.fail = fail

    def put(
        self,
        href: str,
        data: bytes,
        *,
        etag: str | None = None,
        create: bool = False,
        content_type: str = "text/calendar; charset=utf-8",
    ) -> tuple[int, str]:
        if href in self.fail:
            raise CalDAVError(f"PUT {href}: simulated failure")
        return self.inner.put(
            href, data, etag=etag, create=create, content_type=content_type
        )

    def delete(self, href: str, *, etag: str | None = None) -> None:
        if href in self.fail:
            raise CalDAVError(f"DELETE {href}: simulated failure")
        self.inner.delete(href, etag=etag)


def test_a_failed_put_is_reported_and_retried(
    calendar: FakeCalDAV, tmp_path: Path
) -> None:
    rows = [
        contact("c1"),
        contact("c2", display_name="Grace Hopper"),
        contact("c3", display_name="Alan Turing"),
    ]
    flaky = FlakyClient(client(calendar), {resource_for("c2")})

    report = sync_contacts(
        rows=rows,
        client=flaky,
        state_dir=tmp_path / "contacts-state",
        device_id=DEVICE,
    )

    assert report["created"] == 2, report["errors"]
    assert len(report["errors"]) == 1
    assert href_for("c2") not in calendar.items

    retry = run(rows, calendar, tmp_path)
    assert retry["created"] == 1, retry["errors"]
    assert href_for("c2") in calendar.items


def test_a_failed_delete_is_reported_and_retried(
    calendar: FakeCalDAV, tmp_path: Path
) -> None:
    run([contact("c1"), contact("c2", display_name="Grace Hopper")], calendar, tmp_path)
    flaky = FlakyClient(client(calendar), {resource_for("c2")})

    report = sync_contacts(
        rows=[contact("c1")],
        client=flaky,
        state_dir=tmp_path / "contacts-state",
        device_id=DEVICE,
    )

    assert report["deleted"] == 0
    assert len(report["errors"]) == 1
    assert href_for("c2") in calendar.items

    retry = run([contact("c1")], calendar, tmp_path)
    assert retry["deleted"] == 1, retry["errors"]
    assert href_for("c2") not in calendar.items
