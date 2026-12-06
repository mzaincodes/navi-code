"""Small helpers for line/column math.

Three coordinate systems meet in navi-code:

* tree-sitter: 0-based rows and **byte** columns in the UTF-8 encoded file,
* the Language Server Protocol: 0-based lines and **UTF-16 code unit** columns,
* Python strings: character indexes.

These helpers convert between them. Line breaks are ``\\n``, ``\\r\\n`` or ``\\r`` (as in LSP).
"""

from __future__ import annotations

import re
from bisect import bisect_right

_LINE_BREAK = re.compile(r"\r\n|\r|\n")


def detect_newline(text: str) -> str:
    """The line ending used by a text (``\\r\\n`` or ``\\n``)."""
    return "\r\n" if "\r\n" in text else "\n"


def normalize_newlines(text: str, newline: str) -> str:
    """Convert every line break in ``text`` to ``newline``."""
    return _LINE_BREAK.sub(newline, text)


def utf16_len(text: str) -> int:
    """Length of a string in UTF-16 code units."""
    return len(text) + sum(1 for ch in text if ord(ch) > 0xFFFF)


def utf16_to_char_index(line: str, utf16_col: int) -> int:
    """Python character index for a UTF-16 column within one line (clamped to the line length)."""
    units = 0
    for i, ch in enumerate(line):
        if units >= utf16_col:
            return i
        units += 2 if ord(ch) > 0xFFFF else 1
    return len(line)


def byte_col_to_utf16(line_bytes: bytes, byte_col: int, encoding: str = "utf-8") -> int:
    """UTF-16 column for a byte column within one line."""
    return utf16_len(line_bytes[:byte_col].decode(encoding, errors="replace"))


class LineIndex:
    """Maps (line, UTF-16 column) positions to offsets in a Python string."""

    def __init__(self, text: str) -> None:
        self.text = text
        self._starts = [0] + [m.end() for m in _LINE_BREAK.finditer(text)]

    @property
    def line_count(self) -> int:
        return len(self._starts)

    def line_text(self, line: int) -> str:
        """Text of a 0-based line without its line break."""
        if not 0 <= line < len(self._starts):
            return ""
        start = self._starts[line]
        end = self._starts[line + 1] if line + 1 < len(self._starts) else len(self.text)
        return self.text[start:end].rstrip("\r\n")

    def offset(self, line: int, utf16_col: int) -> int:
        """String offset of an LSP position (clamped to the text)."""
        if line >= len(self._starts):
            return len(self.text)
        if line < 0:
            return 0
        return self._starts[line] + utf16_to_char_index(self.line_text(line), utf16_col)

    def line_of(self, offset: int) -> int:
        """0-based line containing a string offset."""
        return bisect_right(self._starts, offset) - 1


def line_start(data: bytes, pos: int) -> int:
    """Byte offset of the start of the line containing ``pos``."""
    return data.rfind(b"\n", 0, pos) + 1


def next_line_start(data: bytes, pos: int) -> int:
    """Byte offset just after the line break that ends the line containing ``pos`` (or EOF)."""
    nl = data.find(b"\n", pos)
    return len(data) if nl == -1 else nl + 1


def line_bytes(data: bytes, row: int) -> bytes:
    """Bytes of a 0-based row (``\\n``-separated, as tree-sitter counts rows), without the line break."""
    lines = data.split(b"\n")
    if not 0 <= row < len(lines):
        return b""
    return lines[row].rstrip(b"\r")
