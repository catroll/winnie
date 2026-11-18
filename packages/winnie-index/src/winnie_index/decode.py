"""Turn bytes into text, or refuse them.

There is no parser to choose here, but an extension is not proof of content: a
`.ts` file can be a video segment and a `.md` can be a binary blob. The gate is
deliberately conservative, and everything it rejects is recorded as sealed
rather than silently indexed as mojibake.
"""

from __future__ import annotations

import re

# utf-8-sig also accepts plain UTF-8, so a UTF-8 BOM never reaches the index.
_ENCODINGS = ("utf-8-sig", "gb18030")
_NUL_WINDOW = 8192
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
# A UTF-16 BOM fixes the byte order, so decoding is unambiguous. Without one,
# the two byte orders are indistinguishable and guessing produces mojibake that
# would still be indexed and cited - so only the BOM form is accepted.
_UTF16_BOMS = {b"\xff\xfe": "utf-16-le", b"\xfe\xff": "utf-16-be"}


class BinaryFile(ValueError):
    """The bytes do not look like text."""


class DecodeError(ValueError):
    """The bytes look like text but no supported encoding decodes them."""


def decode_bytes(data: bytes) -> tuple[str, str]:
    """Return ``(text, encoding)``; raise for binary or undecodable input."""
    utf16 = _UTF16_BOMS.get(data[:2])
    if utf16 is not None:
        return _decode_utf16(data, utf16)
    if b"\x00" in data[:_NUL_WINDOW]:
        raise BinaryFile("NUL byte in the first 8 KB")

    for encoding in _ENCODINGS:
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        # A short binary payload can survive a codec; count control characters.
        controls = len(_CONTROL.findall(text[:8192]))
        if controls > max(8, len(text[:8192]) // 20):
            raise BinaryFile("too many control characters for text")
        return text.replace("\r\n", "\n").replace("\r", "\n"), encoding

    raise DecodeError("not decodable as " + "/".join(_ENCODINGS))


def _decode_utf16(data: bytes, encoding: str) -> tuple[str, str]:
    """Decode BOM-marked UTF-16 and report which byte order was used.

    ``utf-16`` consumes the BOM itself, so the first character is not U+FEFF.
    The control-character ratio still applies: a file that decodes to mostly
    control bytes is binary even when it carries a BOM.
    """
    try:
        text = data.decode("utf-16")
    except UnicodeDecodeError as exc:
        raise DecodeError(f"not decodable as {encoding}") from exc
    controls = len(_CONTROL.findall(text[:8192]))
    if controls > max(8, len(text[:8192]) // 20):
        raise BinaryFile("too many control characters for text")
    return text.replace("\r\n", "\n").replace("\r", "\n"), encoding
