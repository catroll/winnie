from __future__ import annotations

from pathlib import Path

from winnie_index.cite import check_citations


def _root(tmp_path: Path) -> Path:
    root = tmp_path / "root"
    root.mkdir()
    (root / "doc.md").write_text("\n".join(f"line {i}" for i in range(1, 11)), encoding="utf-8")
    return root


def test_valid_quote_and_structural_checks(tmp_path: Path):
    root = _root(tmp_path)
    answer = "\n".join(
        [
            "有据可查 doc.md:2",
            "引用一段 doc.md:3",
            "> line 3",
            "越界 doc.md:9-12",
            "不存在 nope.md:1",
            "引用对不上 doc.md:4",
            "> line 99",
        ]
    )
    report = check_citations(answer, [root])
    statuses = [citation.status for citation in report.citations]
    assert statuses == ["unquoted", "ok", "bad-range", "missing", "quote-mismatch"]
    assert report.total == 5
    assert len(report.bad) == 3


def test_no_citations_is_not_an_error(tmp_path: Path):
    report = check_citations("没有引用的一句话。", [_root(tmp_path)])
    assert report.total == 0
    assert report.bad == []
