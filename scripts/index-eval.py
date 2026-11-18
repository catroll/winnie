#!/usr/bin/env python3
"""Measure single-shot retrieval recall against a fixture of owner-style queries.

For each query the script asks the running index for the top ``--limit`` hits,
with ``loose`` enabled exactly as the assistant's ``IndexClient`` does, and
records whether any returned path contains the expectation. It prints one line
per query and a ``recall@k`` summary.

An expectation is a **substring** of a path, not an exact path: notes get
renamed and moved, and an exact path would turn every rename into a false
failure. A miss is a real finding — it says the wording did not lead to that
document in one call, which is what the assistant's retry rule exists to cover.

Standard library only, so it runs on the system python.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

DEFAULT_URL = "http://127.0.0.1:8790"
DEFAULT_FIXTURE = Path(__file__).with_name("index-eval.json")


def search(url: str, query: str, limit: int, *, loose: bool = True) -> list[dict]:
    payload = json.dumps({"query": query, "limit": limit, "loose": loose}).encode()
    request = urllib.request.Request(
        url.rstrip("/") + "/search",
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        body = json.load(response)
    results = body.get("results")
    if not isinstance(results, list):
        raise SystemExit("the index returned no results list")
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument(
        "--min",
        type=float,
        default=None,
        help="exit non-zero when recall@k falls below this fraction, e.g. 0.75",
    )
    parser.add_argument(
        "--min-empty",
        type=float,
        default=None,
        help="exit non-zero when empty-result accuracy falls below this fraction",
    )
    parser.add_argument("--json", action="store_true", help="print a JSON report")
    args = parser.parse_args()

    cases = json.loads(args.fixture.read_text(encoding="utf-8"))
    if not isinstance(cases, list) or not cases:
        raise SystemExit(f"{args.fixture} must be a non-empty list")

    rows = []
    hits = 0
    answerable = 0
    empty_ok = 0
    no_answer = 0
    for case in cases:
        query = str(case["query"])
        expect = case.get("expect")
        try:
            if expect is None:
                strict = search(args.url, query, args.limit, loose=False)
                widened = search(args.url, query, args.limit, loose=True)
                no_answer += 1
                passed = not strict
                if passed:
                    empty_ok += 1
                rows.append(
                    {
                        "query": query,
                        "expect": None,
                        "empty": passed,
                        "strict": len(strict),
                        "widened": len(widened),
                    }
                )
                continue
            results = search(args.url, query, args.limit)
        except OSError as exc:
            raise SystemExit(f"cannot reach the index at {args.url}: {exc}") from exc
        answerable += 1
        expect = str(expect)
        rank = next(
            (index + 1 for index, item in enumerate(results) if expect in str(item.get("path", ""))),
            None,
        )
        if rank:
            hits += 1
        rows.append(
            {
                "query": query,
                "expect": expect,
                "rank": rank,
                "top": [str(item.get("path", "")) for item in results[:3]],
            }
        )

    recall = hits / answerable if answerable else 0.0
    empty_accuracy = empty_ok / no_answer if no_answer else 1.0
    if args.json:
        print(json.dumps({"recall_at_k": recall, "hits": hits, "answerable": answerable, "limit": args.limit, "empty_accuracy": empty_accuracy, "empty_ok": empty_ok, "no_answer": no_answer, "rows": rows}, ensure_ascii=False, indent=2))
    else:
        for row in rows:
            if row.get("expect") is None:
                mark = "OK  " if row["empty"] else "FAIL"
                detail = "" if row["empty"] else f"  (strict returned {row['strict']})"
                print(f"{mark} empty  loose={row['widened']}  {row['query']}{detail}")
            elif row["rank"]:
                print(f"OK   rank={row['rank']}  {row['query']}")
            else:
                print(f"MISS           {row['query']}  ->  expected {row['expect']}")
                for path in row["top"]:
                    print(f"                 got {path}")
        print(f"\nrecall@{args.limit}: {hits}/{answerable} ({recall:.0%})")
        print(f"empty-result accuracy: {empty_ok}/{no_answer} ({empty_accuracy:.0%})")

    if args.min is not None and recall < args.min:
        return 1
    if args.min_empty is not None and empty_accuracy < args.min_empty:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())