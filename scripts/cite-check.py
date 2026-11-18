#!/usr/bin/env python3
"""Check the path:line citations in an answer file (or stdin).

For every citation it verifies that the file exists under a configured root, the
line range is inside the file, and a quoted line attached to the citation
actually appears in that range. It cannot judge whether the quote supports the
claim; it only catches citations that point nowhere.

Roots come from --root, else from the running index (/status), else from the
three known directories.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

from winnie_index.cite import check_citations

DEFAULT_URL = "http://127.0.0.1:8790"
DEFAULT_ROOTS = [
    Path.home() / "Documents/Mine",
    Path.home() / "Projects/Mine/WLB",
    Path.home() / "Projects/Mine/staticize/media/articles",
]


def roots_from_index(url: str) -> list[Path] | None:
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/status", timeout=5) as response:
            data = json.load(response)
    except OSError:
        return None
    roots = [Path(item["path"]) for item in data.get("roots", []) if item.get("path")]
    return roots or None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", nargs="?", default="-", help="answer file, or - for stdin")
    parser.add_argument("--root", action="append", type=Path, default=[], help="extra root")
    parser.add_argument("--url", default=DEFAULT_URL, help="index URL used to discover roots")
    parser.add_argument("--json", action="store_true", help="machine-readable report")
    parser.add_argument("--strict", action="store_true", help="exit 1 when a citation is bad")
    args = parser.parse_args()

    text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
    roots = list(args.root) or roots_from_index(args.url) or DEFAULT_ROOTS
    report = check_citations(text, roots)

    if args.json:
        print(json.dumps(
            {
                "total": report.total,
                "ok": report.ok,
                "bad": len(report.bad),
                "citations": [citation.__dict__ for citation in report.citations],
            },
            ensure_ascii=False,
            indent=2,
        ))
    else:
        for citation in report.citations:
            mark = "ok  " if citation.status in ("ok", "unquoted") else "BAD "
            note = "" if citation.status == "ok" else f"  [{citation.status}] {citation.reason}"
            print(f"{mark}{citation.raw}{note}")
        print(f"\ncitations: {report.total}, ok: {report.ok}, bad: {len(report.bad)}")

    if args.strict and report.bad:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
