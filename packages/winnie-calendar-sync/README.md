# winnie-calendar-sync

**Reconcile the weekly Markdown schedule with a CalDAV calendar.**

The owner plans in `~/Projects/Mine/WLB/work/` and keeps the same appointments
on an Android phone and in GNOME Calendar. A self-hosted CalDAV collection
(`WLB 计划`, usually Radicale) is the shared store; this package is the only
component that understands Markdown.

## What is synced

Only a day item that carries the `[日程]` tag is mirrored. Every other checkbox
in the week file is ignored, including routine items (`[每天]`, `[周X]`) and
week-level items. A mirrored item carries a trailing, invisible UID:

```markdown
- [ ] `11/18` [09:30~10:30] [日程] 评审邮件模板 <!-- winnie:uid=0f3c1e5a-6b2d-4c9e-8a71-2d4f6b8c0a11 -->
```

Time syntax:

| Markdown | Meaning | Calendar |
|---|---|---|
| `[日程]` with no time | all-day item | `DTSTART;VALUE=DATE`, one day |
| `[09:30]` | a point in time | 09:30 plus the configured default duration |
| `[09:30~10:30]` | a time range | 09:30–10:30 (`-` is accepted on input) |

## How it reconciles

The state database remembers the last payload both sides agreed on. Each cycle
is a three-way comparison (base / Markdown / calendar) per field:

- only Markdown changed → push to the calendar;
- only the calendar changed → apply to Markdown;
- both changed in different fields → merge both;
- both changed the same field → the configured winner is applied and both
  values are written to `conflicts/<date>.jsonl`.

Text, tags and the note belong to Markdown; date and time belong to the
calendar. A deletion is propagated only when the whole cycle stays under the
deletion guard (default: 3 items or 20%); otherwise nothing is deleted and the
run reports what it would have removed.

## Commands

```bash
winnie-calendar-sync run            # one reconciliation cycle
winnie-calendar-sync run --dry-run  # print the plan, write nothing
winnie-calendar-sync run --approve-deletions
winnie-calendar-sync status --json
winnie-calendar-sync verify         # dry-run + field comparison report
```

The host wrapper in the Winnie checkout is `scripts/schedule-sync.py`; the
systemd timer is installed by `scripts/calendar-service.sh`.

## Security and cost

The client talks to the local Radicale over loopback HTTP; the public path is
TLS behind the markjour nginx relay. The bridge has no paid dependency, no LLM
call and no third-party API. See `docs/schedule-calendar-sync.md` in the Winnie
checkout for the full review.

## CardDAV is not handled here

The relay also exposes CardDAV for phone/Ubuntu contacts, but this package only
reads and writes the calendar collection. An address book has no week-file
representation and is deliberately left to the CardDAV clients.

## Boundaries

- Recurring (`RRULE`) and multi-day events are not imported; they stay
  calendar-only and are counted in the run report.
- A calendar event whose date has no week file yet is held until the WLB
  weekly generator creates it; this package never invents a week skeleton.
- It edits only the lines it means to edit, through `winnie-schedule`.
