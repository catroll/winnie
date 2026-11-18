"""Check the ``path:line`` citations in an answer against the files they name.

Retrieval can only be trusted if a citation is verifiable, so this module keeps
the check mechanical: the file exists under a configured root, the range is
inside the file, and — when the answer quotes the citation — the quoted text
actually appears in that range. It cannot judge whether the quote supports the
claim; that stays a human or model decision.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

_CITATION = re.compile(r"(?P<path>[^\s\"'()\[\]<>]+?\.(?:md|txt)):(?P<start>\d+)(?:-(?P<end>\d+))?")
_QUOTE = re.compile(r"^\s*>\s?(?P<text>.*)$")


@dataclass
class Citation:
    raw: str
    path: str
    start: int
    end: int
    status: str = "ok"  # ok | unquoted | bad-range | missing | quote-mismatch
    reason: str = ""
    quoted: str = ""


@dataclass
class Report:
    citations: list[Citation] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.citations)

    @property
    def bad(self) -> list[Citation]:
        return [c for c in self.citations if c.status not in ("ok", "unquoted")]

    @property
    def ok(self) -> int:
        return sum(1 for c in self.citations if c.status in ("ok", "unquoted"))


def _normalise(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _resolve(path: str, roots: list[Path]) -> Path | None:
    candidate = Path(path)
    tries = [candidate] if candidate.is_absolute() else [root / path for root in roots]
    for item in tries:
        if item.is_file():
            return item
    return None


def _quote_after(lines: list[str], index: int) -> str:
    """The blockquote attached to a citation line, if any."""
    parts: list[str] = []
    for line in lines[index + 1 :]:
        match = _QUOTE.match(line)
        if not match:
            if parts or line.strip():
                break
            continue
        parts.append(match.group("text"))
    return "\n".join(parts).strip()


def check_citations(text: str, roots: list[Path]) -> Report:
    lines = text.split("\n")
    report = Report()
    seen: set[tuple[str, int, int]] = set()
    for index, line in enumerate(lines):
        for match in _CITATION.finditer(line):
            path = match.group("path")
            start = int(match.group("start"))
            end = int(match.group("end") or start)
            key = (path, start, end)
            if key in seen:
                continue
            seen.add(key)
            citation = Citation(
                raw=match.group(0), path=path, start=start, end=end,
                quoted=_quote_after(lines, index),
            )
            report.citations.append(citation)

            file = _resolve(path, roots)
            if file is None:
                citation.status = "missing"
                citation.reason = "no file under the configured roots"
                continue
            body = file.read_text(encoding="utf-8", errors="replace").split("\n")
            if start < 1 or start > len(body):
                citation.status = "bad-range"
                citation.reason = f"line {start} outside 1..{len(body)}"
                continue
            if end < start or end > len(body):
                citation.status = "bad-range"
                citation.reason = f"range {start}-{end} outside 1..{len(body)}"
                continue
            if citation.quoted:
                window = _normalise("".join(body[start - 1 : end]))
                if _normalise(citation.quoted) and _normalise(citation.quoted) not in window:
                    citation.status = "quote-mismatch"
                    citation.reason = "quoted text not found in the cited range"
            else:
                citation.status = "unquoted"
    return report
