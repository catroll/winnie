"""Turn the imported rich text into Markdown.

The source board stored descriptions as HTML produced from Markdown. The console
renders Markdown through a component that never inserts HTML, so the import has
to convert rather than store the tags: a stored ``<script>`` would otherwise be
either dropped by the renderer or, in a renderer that trusts HTML, executed.

Only the tags the source actually uses are handled — paragraph, list, strong,
emphasis, inline code and links — and anything else is unwrapped. Escaped
entities are decoded last, so ``&lt;dataDir&gt;`` becomes the literal text a
reader expects instead of markup.
"""

from __future__ import annotations

import html
import re

_BLOCK = re.compile(r"</(p|ul|ol)>\s*", re.IGNORECASE)
_P_BEFORE_ITEM_END = re.compile(r"</p>\s*</li>", re.IGNORECASE)
# No trailing \s*: it would swallow the blank line that closes a list.
_ITEM_END = re.compile(r"</li>\s*", re.IGNORECASE)
_ITEM_START = re.compile(r"<li[^>]*>\s*", re.IGNORECASE)
_LIST = re.compile(r"</?(ul|ol)[^>]*>\s*", re.IGNORECASE)
_BR = re.compile(r"<br\s*/?>", re.IGNORECASE)
_P_OPEN = re.compile(r"<p[^>]*>", re.IGNORECASE)
_STRONG = re.compile(r"<(strong|b)[^>]*>(.*?)</\1>", re.IGNORECASE | re.DOTALL)
_EM = re.compile(r"<(em|i)[^>]*>(.*?)</\1>", re.IGNORECASE | re.DOTALL)
_CODE = re.compile(r"<code[^>]*>(.*?)</code>", re.IGNORECASE | re.DOTALL)
_LINK = re.compile(r'<a\s[^>]*href="([^"]*)"[^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL)
_ANY_TAG = re.compile(r"<[^>]+>")


def _inline_code(content: str) -> str:
    """Use a longer fence when the content itself contains a backtick."""
    fence = "``" if "`" in content else "`"
    return f"{fence}{content}{fence}"


def html_to_markdown(text: str) -> str:
    if not text:
        return ""
    out = text.replace("\r\n", "\n")
    out = _BR.sub("\n", out)
    # A paragraph that is the whole content of a list item must not leave a
    # blank line between items: that would turn a tight list into loose ones.
    out = _P_BEFORE_ITEM_END.sub("</li>", out)
    # Item and list rules run before the block rule so their own ``\s*`` eats
    # the source's whitespace; otherwise that whitespace survives next to the
    # blank line inserted for a paragraph and splits one list into two.
    out = _ITEM_END.sub("\n", out)
    out = _ITEM_START.sub("- ", out)
    out = _LIST.sub("\n", out)
    out = _BLOCK.sub("\n\n", out)
    out = _P_OPEN.sub("", out)
    out = _STRONG.sub(r"**\2**", out)
    out = _EM.sub(r"*\2*", out)
    out = _CODE.sub(lambda match: _inline_code(match.group(1)), out)
    out = _LINK.sub(r"[\2](\1)", out)
    out = _ANY_TAG.sub("", out)
    # Decoding last keeps an escaped placeholder as visible text inside a code
    # span rather than turning it into markup the renderer would strip.
    out = html.unescape(out)
    out = re.sub(r"[ \t]+\n", "\n", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()
