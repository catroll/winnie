"""Create the minimal week skeleton a bridge needs for a distant date.

The WLB weekly generator owns the full template (routines, badges, meeting
notes). The bridge only needs a parsable file so an imported calendar event
17+ weeks out has a home; the generator can fill the rest later without the
line moving.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from winnie_schedule import layout

BADGE_BLOCK = """\

<!-- ############################################################ -->

[重点]: https://img.shields.io/badge/-⏺-red "重点"
"""


def ensure_week(root: Path, day: date) -> Path:
    """Return the week file for ``day``, creating a minimal skeleton if absent."""
    path = layout.week_path(root, day)
    if path.is_file():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    week = layout.week_of(day)
    lines = [
        f"# 周安排 {week.monday:%d} - {week.sunday:%d}",
        "",
        "## 工作事项",
        "",
    ]
    for current in week.days:
        lines.extend(
            [f"### {current:%m/%d} {layout.WEEKDAY_LABELS[current.weekday()]}", ""]
        )
    path.write_text("\n".join(lines).rstrip("\n") + "\n" + BADGE_BLOCK, encoding="utf-8")
    return path


__all__ = ["ensure_week"]
