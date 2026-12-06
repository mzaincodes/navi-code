"""The navi-code engine: one object that offers every operation on one project.

The MCP tools (``server.py``) and the Python REPL (``repl.py``) both use this API, so the two
interfaces always behave the same. In the REPL it is available as ``navi``.
"""

from __future__ import annotations

import difflib
import inspect
import logging
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from navi_code.editing import CodeEditor, EditResult
from navi_code.errors import AmbiguousSymbolError, EditError, LspError, NaviError, PathError, SymbolNotFoundError
from navi_code.instructions import ONBOARDING_GUIDE
from navi_code.languages import language_for_path
from navi_code.lsp.manager import LspManager
from navi_code.memory import MemoryStore
from navi_code.project import Project
from navi_code.search import SearchMatch, search_project
from navi_code.symbols.extractor import find_identifier_occurrences
from navi_code.symbols.index import IndexStats, SymbolIndex
from navi_code.symbols.model import Symbol, SymbolKind, iter_symbols
from navi_code.symbols.namepath import NamePathPattern

log = logging.getLogger(__name__)

_IDENTIFIER = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")


@dataclass(frozen=True)
class Reference:
    """A place that uses a symbol. ``line`` is 0-based; ``container`` is the enclosing symbol."""

    relative_path: str
    line: int
    text: str
    container: Symbol | None


@dataclass
class ReferenceResult:
    """References to one symbol, and how they were found."""

    symbol: Symbol
    backend: str  # "language server" or "tree-sitter"
    references: list[Reference] = field(default_factory=list)
    note: str = ""


@dataclass(frozen=True)
class ShellResult:
    command: str
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool = False

    def render(self) -> str:
        status = "timed out" if self.timed_out else f"exit code {self.exit_code}"
        parts = [f"$ {self.command}  ({status})"]
        if self.stdout:
            parts.append(f"--- stdout ---\n{self.stdout.rstrip()}")
        if self.stderr:
            parts.append(f"--- stderr ---\n{self.stderr.rstrip()}")
        return "\n".join(parts)


@dataclass(frozen=True)
class _Occurrence:
    relative_path: str
    line: int
    start_byte: int
    end_byte: int


class NaviEngine:
    """All navi-code operations for one project."""

    def __init__(self, root: str | Path) -> None:
        self.project = Project(root)
        self.index = SymbolIndex(self.project)
        self.lsp = LspManager(self.project, self.project.config.lsp)
        self.editor = CodeEditor(self.project, self.index, self._on_file_changed)
        self.memory = MemoryStore(self.project)

    # ----------------------------------------------------------------- info

    @property
    def root(self) -> Path:
        return self.project.root

    @property
    def name(self) -> str:
        return self.project.config.name

    def help(self) -> str:
        """List all operations with a one-line description (use help(navi.<name>) for details)."""
        lines = ["navi operations:"]
        for name, member in inspect.getmembers(type(self), predicate=inspect.isfunction):
            if name.startswith("_") or name == "help":
                continue
            doc = (inspect.getdoc(member) or "").split("\n", 1)[0]
            lines.append(f"  navi.{name}{inspect.signature(member)}".replace("(self, ", "(").replace("(self)", "()"))
            if doc:
                lines.append(f"      {doc}")
        lines.append("  navi.memory.list(topic='') / .read(name) / .write(name, content) / .delete(name)")
        return "\n".join(lines)

    def detected_languages(self) -> dict[str, int]:
        """Number of source files per supported language in the project."""
        counts: dict[str, int] = {}
        for rel in self.index.iter_source_files():
            spec = language_for_path(rel)
            if spec is not None:
                counts[spec.name] = counts.get(spec.name, 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: -kv[1]))

    def onboarding(self) -> str:
        """Onboarding status: the list of memories if done, otherwise the onboarding guide."""
        memories = self.memory.list()
        if memories:
            return (
                "Onboarding was already done. Available memories: "
                + ", ".join(memories)
                + ".\nRead the memories relevant to your task."
            )
        return ONBOARDING_GUIDE

    def index_project(self) -> IndexStats:
        """Parse every source file now and save the symbol cache (makes later queries instant)."""
        return self.index.build()

    # ------------------------------------------------------------ retrieval

    def overview(self, relative_path: str = "") -> dict[str, list[Symbol]]:
        """Top-level symbols (with nested children) of a file, or of every source file in a folder."""
        path = self.project.resolve(relative_path)
        if path.is_file():
            rel = self.project.relative(path)
            return {rel: self.index.file_symbols(rel)}
        return {rel: self.index.file_symbols(rel) for rel in self.index.iter_source_files(relative_path)}

    def find_symbol(
        self,
        name_path: str,
        relative_path: str = "",
        *,
        kinds: list[str] | None = None,
        exclude_kinds: list[str] | None = None,
        substring: bool = False,
    ) -> list[Symbol]:
        """Find symbols by name path ('login', 'UserService/login', '/TopLevel', 'Cls/f[1]')."""
        pattern = self._pattern(name_path)
        include = {SymbolKind.parse(k) for k in kinds} if kinds else None
        exclude = {SymbolKind.parse(k) for k in exclude_kinds} if exclude_kinds else set()
        matches = self.index.find(pattern, relative_path, kinds=include, substring=substring)
        if exclude:
            matches = [m for m in matches if m.kind not in exclude]
        return pattern.select(matches)

    def get_symbol(self, name_path: str, relative_path: str) -> Symbol:
        """Exactly one symbol (raises a helpful error if there are none or several)."""
        pattern = self._pattern(name_path)
        rel = self.project.normalize(relative_path)
        all_matches = self.index.find(NamePathPattern(pattern.parts, pattern.absolute), rel)
        matches = pattern.select(all_matches)
        if len(matches) == 1:
            return matches[0]
        if not matches:
            if pattern.index is not None and all_matches:
                raise SymbolNotFoundError(
                    f"'{name_path}': index {pattern.index} is out of range ({len(all_matches)} matches)."
                )
            similar = self._similar_symbols(pattern.last, rel)
            hint = (
                " Similar symbols: "
                + ", ".join(f"{s.name_path} ({s.relative_path}:{s.start_line + 1})" for s in similar)
                if similar
                else " Use get_symbols_overview or find_symbol with substring matching to find the right name."
            )
            raise SymbolNotFoundError(f"No symbol '{name_path}' in '{rel or '.'}'.{hint}")
        listing = "; ".join(
            f"{s.name_path}[{i}] = {s.kind.value} at {s.relative_path}:{s.start_line + 1}"
            for i, s in enumerate(matches)
        )
        raise AmbiguousSymbolError(
            f"'{name_path}' matches {len(matches)} symbols: {listing}. Use a longer name path, a specific file, "
            "or add the index shown, e.g. 'Name[1]'."
        )

    def body(self, symbol: Symbol) -> str:
        """Source code of a symbol."""
        return self.editor.symbol_body(symbol)

    def references(self, name_path: str, relative_path: str) -> ReferenceResult:
        """Where a symbol is used (via a language server when available, otherwise via tree-sitter)."""
        symbol = self.get_symbol(name_path, relative_path)
        note = ""
        locations = None
        try:
            locations = self.lsp.references(symbol.relative_path, symbol.name_line, symbol.name_byte_col)
        except LspError as e:
            note = f"Language server failed ({e}); fell back to tree-sitter."
        file_lines: dict[str, list[str]] = {}
        refs: dict[tuple[str, int], Reference] = {}
        if locations is not None:
            backend = "language server"
            for loc in locations:
                if loc.relative_path == symbol.relative_path and loc.line == symbol.name_line:
                    continue
                refs.setdefault((loc.relative_path, loc.line), self._reference(loc.relative_path, loc.line, file_lines))
        else:
            backend = "tree-sitter"
            if not note:
                note = "Name-based match (approximate): unrelated symbols with the same name may be included."
            for occ in self._syntactic_occurrences(symbol):
                refs.setdefault((occ.relative_path, occ.line), self._reference(occ.relative_path, occ.line, file_lines))
        ordered = [refs[k] for k in sorted(refs)]
        return ReferenceResult(symbol=symbol, backend=backend, references=ordered, note=note)

    def search(
        self,
        pattern: str,
        relative_path: str = "",
        *,
        include_glob: str = "",
        exclude_glob: str = "",
        context_before: int = 0,
        context_after: int = 0,
        multiline: bool = False,
        ignore_case: bool = False,
        max_matches: int = 200,
    ) -> tuple[list[SearchMatch], bool]:
        """Regex search over project files. Returns (matches, truncated)."""
        return search_project(
            self.project,
            pattern,
            relative_path,
            include_glob=include_glob,
            exclude_glob=exclude_glob,
            context_before=context_before,
            context_after=context_after,
            multiline=multiline,
            ignore_case=ignore_case,
            max_matches=max_matches,
        )

    def read(self, relative_path: str, start_line: int | None = None, end_line: int | None = None) -> str:
        """Text of a file, or of lines start_line..end_line (1-based, inclusive)."""
        text = self.project.read_text(relative_path)
        if start_line is None and end_line is None:
            return text
        lines = text.splitlines(keepends=True)
        start = 1 if start_line is None else start_line
        end = len(lines) if end_line is None else end_line
        if start < 1 or end < start:
            raise PathError(f"Invalid line range {start_line}-{end_line} (lines are 1-based).")
        if start > len(lines):
            raise PathError(f"'{relative_path}' has only {len(lines)} lines.")
        return "".join(lines[start - 1 : end])

    def list_dir(self, relative_path: str = "", recursive: bool = False) -> tuple[list[str], list[str]]:
        """(folders, files) in a folder, skipping ignored entries."""
        return self.project.list_dir(relative_path, recursive)

    def find_files(self, pattern: str, relative_path: str = "") -> list[str]:
        """Files matching a glob pattern such as '*.py' or 'src/**/test_*.ts'."""
        return self.project.find_files(pattern, relative_path)

    # -------------------------------------------------------------- editing

    def replace_symbol_body(self, name_path: str, relative_path: str, new_body: str) -> EditResult:
        """Replace a symbol's full definition (signature + body, as body() returns it)."""
        return self.editor.replace_symbol_body(self.get_symbol(name_path, relative_path), new_body)

    def insert_after_symbol(self, name_path: str, relative_path: str, content: str) -> EditResult:
        """Insert code on the lines after a symbol."""
        return self.editor.insert_after_symbol(self.get_symbol(name_path, relative_path), content)

    def insert_before_symbol(self, name_path: str, relative_path: str, content: str) -> EditResult:
        """Insert code on the lines before a symbol (before its decorators)."""
        return self.editor.insert_before_symbol(self.get_symbol(name_path, relative_path), content)

    def rename_symbol(
        self, name_path: str, relative_path: str, new_name: str, allow_syntactic: bool = False
    ) -> EditResult:
        """Rename a symbol everywhere. Uses a language server; tree-sitter only if allow_syntactic=True."""
        symbol = self.get_symbol(name_path, relative_path)
        new_name = new_name.strip()
        if not _IDENTIFIER.match(new_name):
            raise EditError(f"'{new_name}' is not a valid identifier.")
        if new_name == symbol.name:
            raise EditError("The new name is the same as the old one.")
        if self.project.config.read_only:
            raise EditError("The project is read-only (read_only = true in .navi-code/project.toml).")
        lsp_problem = "no language server is installed for this language"
        try:
            edit = self.lsp.rename(symbol.relative_path, symbol.name_line, symbol.name_byte_col, new_name)
        except LspError as e:
            edit, lsp_problem = None, str(e)
        if edit is not None:
            result = self.editor.apply_workspace_edit(edit, self.lsp.uri_to_relative)
            result.message = f"Renamed '{symbol.name_path}' to '{new_name}' (language server). {result.message}"
            return result
        if not allow_syntactic:
            raise EditError(
                f"Cannot rename safely: {lsp_problem}. Install the language server (see get_current_config), "
                "or call again with allow_syntactic=true to rename every identifier with this exact name in "
                "files of the same language (this can also rename unrelated symbols with the same name)."
            )
        edits: dict[str, list[tuple[int, int, bytes]]] = {}
        replacement = new_name.encode(self.project.config.encoding)
        for occ in [*self._syntactic_occurrences(symbol), self._definition_occurrence(symbol)]:
            edits.setdefault(occ.relative_path, []).append((occ.start_byte, occ.end_byte, replacement))
        result = self.editor.apply_byte_edits(edits)
        result.message = f"Renamed '{symbol.name_path}' to '{new_name}' (tree-sitter, name-based). {result.message}"
        result.warnings.append("Name-based rename: review the changes (e.g. with git diff).")
        return result

    def replace_content(
        self, relative_path: str, needle: str, replacement: str, *, regex: bool = False, allow_multiple: bool = False
    ) -> EditResult:
        """Replace text (or a regex) in a file; must match once unless allow_multiple=True."""
        return self.editor.replace_content(
            relative_path, needle, replacement, regex=regex, allow_multiple=allow_multiple
        )

    def create_text_file(self, relative_path: str, content: str) -> EditResult:
        """Create or overwrite a file."""
        return self.editor.create_text_file(relative_path, content)

    # ---------------------------------------------------------------- shell

    def run_shell(self, command: str, cwd: str = "", timeout_seconds: float = 120) -> ShellResult:
        """Run a shell command in the project (or a sub-folder)."""
        if self.project.config.read_only:
            raise NaviError("Shell commands are disabled because the project is read-only.")
        workdir = self.project.resolve(cwd)
        if not workdir.is_dir():
            raise PathError(f"'{cwd}' is not a folder.")
        try:
            proc = subprocess.run(
                command,
                shell=True,
                cwd=workdir,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=timeout_seconds,
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired as e:
            out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
            err = e.stderr.decode(errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
            return ShellResult(command, None, out, err, timed_out=True)
        return ShellResult(command, proc.returncode, proc.stdout, proc.stderr)

    # ------------------------------------------------------------- lifecycle

    def close(self) -> None:
        """Stop language servers and save the symbol cache."""
        try:
            self.index.save()
        finally:
            self.lsp.shutdown()

    # ------------------------------------------------------------- internals

    @staticmethod
    def _pattern(name_path: str) -> NamePathPattern:
        try:
            return NamePathPattern.parse(name_path)
        except ValueError as e:
            raise SymbolNotFoundError(str(e)) from e

    def _similar_symbols(self, name: str, relative_path: str, limit: int = 8) -> list[Symbol]:
        """Symbols whose name contains, or closely resembles, ``name`` (for "did you mean" hints)."""
        wanted = name.lower()
        scored: list[tuple[float, Symbol]] = []
        for rel in self.index.iter_source_files(relative_path):
            for symbol in iter_symbols(self.index.file_symbols(rel)):
                candidate = symbol.name.lower()
                if wanted in candidate or candidate in wanted:
                    score = 1.0
                else:
                    score = difflib.SequenceMatcher(None, wanted, candidate).ratio()
                if score >= 0.5:
                    scored.append((score, symbol))
        scored.sort(key=lambda item: -item[0])
        return [symbol for _, symbol in scored[:limit]]

    def _on_file_changed(self, relative_path: str, created: bool) -> None:
        self.index.invalidate(relative_path)
        self.lsp.file_changed(relative_path, created)

    def _reference(self, rel: str, line: int, cache: dict[str, list[str]]) -> Reference:
        if rel not in cache:
            try:
                cache[rel] = self.project.read_text(rel).splitlines()
            except NaviError:
                cache[rel] = []
        lines = cache[rel]
        text = lines[line].strip() if 0 <= line < len(lines) else ""
        return Reference(rel, line, text, self.index.symbol_at(rel, line))

    def _definition_occurrence(self, symbol: Symbol) -> _Occurrence:
        data = self.project.read_bytes(symbol.relative_path)
        lines = data.split(b"\n")
        start = sum(len(line) + 1 for line in lines[: symbol.name_line]) + symbol.name_byte_col
        name = symbol.name.encode(self.project.config.encoding)
        end = start + len(name)
        if data[start:end] != name:
            raise EditError(f"The definition of '{symbol.name_path}' changed on disk; please retry.")
        return _Occurrence(symbol.relative_path, symbol.name_line, start, end)

    def _syntactic_occurrences(self, symbol: Symbol) -> list[_Occurrence]:
        """Identifiers named like the symbol in files of the same language family, excluding the
        symbol's own definition and other definitions that merely share the name."""
        spec = language_for_path(symbol.relative_path)
        if spec is None:
            return []
        wanted = symbol.name.encode(self.project.config.encoding)
        found: list[_Occurrence] = []
        for rel in self.index.iter_source_files():
            other = language_for_path(rel)
            if other is None or other.lsp_group != spec.lsp_group:
                continue
            try:
                data = self.project.read_bytes(rel)
            except (NaviError, OSError):
                continue
            if wanted not in data:
                continue
            definitions = {
                (s.name_line, s.name_byte_col)
                for s in iter_symbols(self.index.file_symbols(rel))
                if s.name == symbol.name
            }
            for occ in find_identifier_occurrences(self.index.parse(rel, data), symbol.name):
                if (occ.line, occ.byte_col) in definitions:
                    continue
                found.append(_Occurrence(rel, occ.line, occ.start_byte, occ.end_byte))
        return found
