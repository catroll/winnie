"""Rich-text conversion and the import script's small helpers.

The conversion is the part that could silently corrupt 287 descriptions, so it
is tested directly. The script itself is exercised by a dry run against the real
source database, which is recorded in the migration document.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from winnie_projects.richtext import html_to_markdown

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "import-vikunja.py"


def load_script():
    spec = importlib.util.spec_from_file_location("import_vikunja", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_paragraphs_lists_and_inline_marks() -> None:
    source = (
        "<p><strong>Batch:</strong> B-backlog</p>"
        "<ul><li><p>one</p></li><li><p>two</p></li></ul>"
        "<p>An <em>aside</em> with <code>make test</code>.</p>"
    )
    assert html_to_markdown(source) == (
        "**Batch:** B-backlog\n\n- one\n- two\n\nAn *aside* with `make test`."
    )


def test_an_escaped_placeholder_stays_visible_text() -> None:
    converted = html_to_markdown("<p>path <code>&lt;dataDir&gt;/x.lock</code></p>")
    assert converted == "path `<dataDir>/x.lock`"


def test_a_script_tag_is_unwrapped_not_executed() -> None:
    converted = html_to_markdown("<p>before <script>alert(1)</script> after</p>")
    assert "<script>" not in converted
    assert "alert(1)" in converted


def test_links_become_markdown_and_other_tags_are_dropped() -> None:
    converted = html_to_markdown('<p>see <a href="https://x.test/a">the doc</a></p>')
    assert converted == "see [the doc](https://x.test/a)"


def test_a_backtick_inside_code_gets_a_longer_fence() -> None:
    converted = html_to_markdown("<p><code>a`b</code></p>")
    assert converted == "``a`b``"


def test_empty_input_is_empty() -> None:
    assert html_to_markdown("") == ""


def test_the_zero_instant_means_no_date_or_time() -> None:
    script = load_script()
    assert script.real_date("0001-01-01T00:00:00Z") == ""
    assert script.real_date("2026-12-03T00:00:00Z") == "2026-12-03"
    assert script.real_moment("0001-01-01T00:00:00Z") is None
    assert script.real_moment("2026-12-03 10:11:12+00:00") == "2026-12-03T10:11:12Z"


def test_an_old_id_is_read_from_the_title_prefix() -> None:
    script = load_script()
    assert script._old_id("H-038 · something") == "H-038"
    assert script._old_id("ST-005 · another") == "ST-005"
    assert script._old_id("no prefix here") is None
