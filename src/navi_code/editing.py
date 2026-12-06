"""Code editing: by symbol, by text/regex, and by language-server workspace edits.

Rules followed by every edit:

* the file's line endings (``\\n`` or ``\\r\\n``) are kept,
* files are written atomically (see :meth:`Project.write_bytes`),
* after the edit the file is re-parsed; if the edit *introduced* a syntax error, the result
  carries a warning so the agent can fix it immediately.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from navi_code.errors import EditError
from navi_code.project import Project
from navi_code.symbols.extractor import first_error_line
from navi_code.symbols.index import SymbolIndex
from navi_code.symbols.model import Symbol
from navi_code.text_utils import LineIndex, line_start, next_line_start, normalize_newlines

#: Called after a file was written: (relative_path, created).
ChangeListener = Callable[[str, bool], None]
#: Maps a ``file://`` URI to a project-relative path (None if outside the project).
UriResolver = Callable[[str], "str | None"]


@dataclass
class EditResult:
    """What an edit did."""

    message: str
    files: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def render(self) -> str:
        return "\n".join([self.message, *(f"WARNING: {w}" for w in self.warnings)])


class CodeEditor:
    """Applies edits to project files."""

    def __init__(self, project: Project, index: SymbolIndex, on_change: ChangeListener) -> None:
        self.project = project
        self.index = index
        self._on_change = on_change

    # ------------------------------------------------------------ symbol body

    @staticmethod
    def body_start(data: bytes, symbol: Symbol) -> int:
        """Where a symbol's displayed body starts: the start of its line if only indentation precedes it."""
        start_of_line = line_start(data, symbol.start_byte)
        return start_of_line if not data[start_of_line : symbol.start_byte].strip() else symbol.start_byte

    def symbol_body(self, symbol: Symbol) -> str:
        """The source text of a symbol (including decorators/``export`` and the first line's indentation)."""
        data = self.project.read_bytes(symbol.relative_path)
        return data[self.body_start(data, symbol) : symbol.end_byte].decode(self.project.config.encoding, "replace")

    def replace_symbol_body(self, symbol: Symbol, new_body: str) -> EditResult:
        """Replace a symbol's whole definition (as shown by ``symbol_body``) with ``new_body``."""
        rel = symbol.relative_path
        data = self.project.read_bytes(rel)
        start = self.body_start(data, symbol)
        indent = data[start : symbol.start_byte] if start != symbol.start_byte else b""

        text = new_body.replace("\r\n", "\n").replace("\r", "\n")
        text = text.lstrip("\n").rstrip()
        if not text:
            raise EditError("The new body is empty. To delete code use replace_content instead.")
        indent_text = indent.decode(self.project.config.encoding, "replace")
        if indent_text and not text[0].isspace():
            text = indent_text + text  # the agent left out the first line's indentation
        encoded = self._encode(text, data)
        new_data = data[:start] + encoded + data[symbol.end_byte :]
        return self._write(rel, data, new_data, f"Replaced {symbol.kind.value} '{symbol.name_path}' in {rel}.")

    def insert_after_symbol(self, symbol: Symbol, content: str) -> EditResult:
        """Insert content on the lines right after the end of a symbol."""
        rel = symbol.relative_path
        data = self.project.read_bytes(rel)
        pos = next_line_start(data, symbol.end_byte)
        prefix = b""
        if pos == len(data) and data and not data.endswith(b"\n"):
            prefix = self._encode("\n", data)
        insertion = prefix + self._encode(self._as_lines(content), data)
        new_data = data[:pos] + insertion + data[pos:]
        return self._write(rel, data, new_data, f"Inserted content after '{symbol.name_path}' in {rel}.")

    def insert_before_symbol(self, symbol: Symbol, content: str) -> EditResult:
        """Insert content on the lines right before a symbol (before its decorators, if any)."""
        rel = symbol.relative_path
        data = self.project.read_bytes(rel)
        pos = line_start(data, symbol.start_byte)
        new_data = data[:pos] + self._encode(self._as_lines(content), data) + data[pos:]
        return self._write(rel, data, new_data, f"Inserted content before '{symbol.name_path}' in {rel}.")

    # --------------------------------------------------------------- text

    def replace_content(
        self, relative_path: str, needle: str, replacement: str, *, regex: bool = False, allow_multiple: bool = False
    ) -> EditResult:
        """Replace text in a file. ``needle`` must match exactly once unless ``allow_multiple``."""
        rel = self.project.normalize(relative_path)
        if not needle:
            raise EditError("The text to find is empty.")
        data = self.project.read_bytes(rel)
        text = self._decode(data, rel)
        if regex:
            try:
                pattern = re.compile(needle, re.MULTILINE | re.DOTALL)
            except re.error as e:
                raise EditError(f"Invalid regular expression: {e}") from e
        else:
            newline = "\r\n" if "\r\n" in text else "\n"
            needle = normalize_newlines(needle, newline)
            replacement = normalize_newlines(replacement, newline)
            pattern = re.compile(re.escape(needle))
        count = len(pattern.findall(text))
        if count == 0:
            raise EditError(
                f"The {'pattern' if regex else 'text'} was not found in {rel}. Check whitespace and indentation, "
                "or read the exact text first."
            )
        if count > 1 and not allow_multiple:
            raise EditError(
                f"The {'pattern' if regex else 'text'} matches {count} times in {rel}. Include more surrounding "
                "text to make it unique, or set allow_multiple=true to replace all."
            )
        try:
            new_text = pattern.sub(replacement if regex else lambda _m: replacement, text)
        except (re.error, IndexError) as e:
            raise EditError(f"Invalid replacement: {e}") from e
        new_data = new_text.encode(self.project.config.encoding)
        return self._write(rel, data, new_data, f"Replaced {count} occurrence(s) in {rel}.")

    def create_text_file(self, relative_path: str, content: str) -> EditResult:
        """Create (or overwrite) a file."""
        path = self.project.resolve(relative_path, must_exist=False)
        rel = self.project.relative(path)
        if not rel:
            raise EditError("A file path is required.")
        self._ensure_writable()
        existed = path.exists()
        if existed and path.is_dir():
            raise EditError(f"'{rel}' is a folder.")
        self.project.write_text(rel, content)
        self._on_change(rel, not existed)
        return EditResult(f"{'Overwrote' if existed else 'Created'} {rel}.", files=[rel])

    # ------------------------------------------------------ multi-file edits

    def apply_byte_edits(self, edits: dict[str, list[tuple[int, int, bytes]]]) -> EditResult:
        """Apply (start, end, new_bytes) replacements to several files."""
        prepared: list[tuple[str, bytes, bytes]] = []
        for rel, file_edits in edits.items():
            data = self.project.read_bytes(rel)
            new_data = data
            last_start = len(data) + 1
            for start, end, replacement in sorted(file_edits, key=lambda e: e[0], reverse=True):
                if end > last_start:
                    raise EditError(f"Overlapping edits in {rel}.")
                new_data = new_data[:start] + replacement + new_data[end:]
                last_start = start
            prepared.append((rel, data, new_data))
        return self._write_many(prepared)

    def apply_workspace_edit(self, edit: dict[str, Any], resolve_uri: UriResolver) -> EditResult:
        """Apply an LSP ``WorkspaceEdit`` (text changes only). Nothing is written if any part is invalid."""
        per_file: dict[str, list[dict[str, Any]]] = {}

        def add(uri: str, text_edits: list[dict[str, Any]]) -> None:
            rel = resolve_uri(uri)
            if rel is None:
                raise EditError(f"The language server wants to edit a file outside the project: {uri}")
            per_file.setdefault(rel, []).extend(text_edits)

        for change in edit.get("documentChanges") or []:
            if "kind" in change:
                raise EditError(f"Unsupported file operation in rename ({change['kind']}); nothing was changed.")
            add(change["textDocument"]["uri"], change.get("edits") or [])
        for uri, text_edits in (edit.get("changes") or {}).items():
            add(uri, text_edits or [])
        if not per_file:
            raise EditError("The language server returned no changes.")

        prepared: list[tuple[str, bytes, bytes]] = []
        for rel, text_edits in per_file.items():
            data = self.project.read_bytes(rel)
            text = self._decode(data, rel)
            lines = LineIndex(text)
            spans = []
            for te in text_edits:
                rng = te["range"]
                start = lines.offset(rng["start"]["line"], rng["start"]["character"])
                end = lines.offset(rng["end"]["line"], rng["end"]["character"])
                spans.append((start, end, te.get("newText", "")))
            new_text = text
            last_start = len(text) + 1
            for start, end, new in sorted(spans, key=lambda s: s[0], reverse=True):
                if end > last_start:
                    raise EditError(f"Overlapping edits in {rel}; nothing was changed.")
                new_text = new_text[:start] + new + new_text[end:]
                last_start = start
            prepared.append((rel, data, new_text.encode(self.project.config.encoding)))
        return self._write_many(prepared)

    # -------------------------------------------------------------- helpers

    def _write_many(self, prepared: list[tuple[str, bytes, bytes]]) -> EditResult:
        result = EditResult("", files=[])
        for rel, old, new in prepared:
            if old == new:
                continue
            single = self._write(rel, old, new, "")
            result.files.append(rel)
            result.warnings.extend(single.warnings)
        result.message = f"Changed {len(result.files)} file(s): {', '.join(result.files) or '-'}."
        return result

    def _write(self, rel: str, old: bytes, new: bytes, message: str) -> EditResult:
        """Write a file, notify listeners and report syntax errors the edit introduced."""
        self._ensure_writable()
        warnings: list[str] = []
        if self.index.language_of(rel) is not None:
            old_error = first_error_line(self.index.parse(rel, old))
            new_error = first_error_line(self.index.parse(rel, new))
            if new_error is not None and old_error is None:
                warnings.append(f"{rel} now has a syntax error near line {new_error + 1}. Check the edit and fix it.")
        self.project.write_bytes(rel, new)
        self._on_change(rel, False)
        return EditResult(message, files=[rel], warnings=warnings)

    def _ensure_writable(self) -> None:
        if self.project.config.read_only:
            raise EditError("The project is read-only (read_only = true in .navi-code/project.toml).")

    def _encode(self, text: str, like: bytes) -> bytes:
        """Encode text with the project encoding and the line endings used in ``like``."""
        newline = "\r\n" if b"\r\n" in like else "\n"
        return normalize_newlines(text, newline).encode(self.project.config.encoding)

    def _decode(self, data: bytes, rel: str) -> str:
        try:
            return data.decode(self.project.config.encoding)
        except UnicodeDecodeError as e:
            raise EditError(f"{rel} is not valid {self.project.config.encoding} text: {e}") from e

    @staticmethod
    def _as_lines(content: str) -> str:
        """Content as whole lines (ends with exactly the line breaks given, at least one)."""
        text = content.replace("\r\n", "\n").replace("\r", "\n")
        if not text.strip():
            raise EditError("The content to insert is empty.")
        return text if text.endswith("\n") else text + "\n"
