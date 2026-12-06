"""The symbol index: parses files on demand and caches the results in memory and on disk.

A file is re-parsed only when its modification time or size changes, so repeated questions about
an unchanged codebase cost almost nothing. ``navi-code index`` fills the cache ahead of time.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass

import tree_sitter

from navi_code import __version__
from navi_code.errors import PathError
from navi_code.languages import LANGUAGES, LanguageSpec, grammar_for_path, language_for_path
from navi_code.project import Project
from navi_code.symbols.extractor import extract_symbols
from navi_code.symbols.model import Symbol, SymbolKind, iter_symbols
from navi_code.symbols.namepath import NamePathPattern

log = logging.getLogger(__name__)

CACHE_FORMAT = 1
CACHE_FILE_NAME = f"symbols-v{CACHE_FORMAT}.json"


@dataclass
class _Entry:
    mtime_ns: int
    size: int
    symbols: list[Symbol]


@dataclass(frozen=True)
class IndexStats:
    files: int
    symbols: int
    parsed: int
    skipped_large: int


class SymbolIndex:
    """Symbols of every supported source file in a project."""

    def __init__(self, project: Project) -> None:
        self.project = project
        wanted = set(project.config.languages)
        unknown = wanted - set(LANGUAGES)
        if unknown:
            log.warning("Unknown languages in config ignored: %s", ", ".join(sorted(unknown)))
        self._languages = {name for name in LANGUAGES if not wanted or name in wanted}
        self._entries: dict[str, _Entry] = {}
        self._parsers: dict[int, tree_sitter.Parser] = {}
        self._lock = threading.RLock()
        self._dirty = False
        self._max_bytes = project.config.max_file_size_kb * 1024
        self._load_cache()

    # --------------------------------------------------------------- files

    @property
    def languages(self) -> list[str]:
        return sorted(self._languages)

    def language_of(self, relative_path: str) -> LanguageSpec | None:
        spec = language_for_path(relative_path)
        return spec if spec is not None and spec.name in self._languages else None

    def iter_source_files(self, relative_path: str = "") -> Iterator[str]:
        """Supported, non-ignored source files under a folder (or the single given file)."""
        for rel in self.project.iter_files(relative_path):
            if self.language_of(rel) is not None:
                yield rel

    def parse(self, relative_path: str, data: bytes) -> tree_sitter.Tree:
        """Parse file contents with the right grammar."""
        grammar = grammar_for_path(relative_path)
        with self._lock:
            parser = self._parsers.get(id(grammar))
            if parser is None:
                parser = self._parsers[id(grammar)] = tree_sitter.Parser(grammar)
            return parser.parse(data)

    # ------------------------------------------------------------- symbols

    def file_symbols(self, relative_path: str) -> list[Symbol]:
        """Top-level symbols of one file (with children). Uses the cache when the file is unchanged."""
        rel = self.project.normalize(relative_path)
        if self.language_of(rel) is None:
            raise PathError(
                f"'{relative_path}' is not a supported source file. Supported languages: {', '.join(self.languages)}."
            )
        path = self.project.root / rel
        if not path.is_file():
            raise PathError(f"'{relative_path}' is not a file.")
        return self._symbols_for(rel)

    def _symbols_for(self, rel: str, must_contain: bytes | None = None) -> list[Symbol]:
        """Symbols of a (validated) file. If ``must_contain`` is given and the file is not cached,
        files that do not contain those bytes are skipped without parsing."""
        path = self.project.root / rel
        try:
            st = path.stat()
        except OSError:
            return []
        with self._lock:
            entry = self._entries.get(rel)
            if entry is not None and entry.mtime_ns == st.st_mtime_ns and entry.size == st.st_size:
                return entry.symbols
        if st.st_size > self._max_bytes:
            return []
        try:
            data = path.read_bytes()
        except OSError:
            return []
        if must_contain is not None and must_contain not in data:
            return []
        symbols = extract_symbols(self.language_of(rel), self.parse(rel, data), data, rel)  # type: ignore[arg-type]
        with self._lock:
            self._entries[rel] = _Entry(st.st_mtime_ns, st.st_size, symbols)
            self._dirty = True
        return symbols

    def find(
        self,
        pattern: NamePathPattern,
        relative_path: str = "",
        kinds: set[SymbolKind] | None = None,
        substring: bool = False,
    ) -> list[Symbol]:
        """All symbols matching a name path pattern under a folder or file."""
        needle = None if substring else pattern.last.encode("utf-8")
        results: list[Symbol] = []
        for rel in self.iter_source_files(relative_path):
            for symbol in iter_symbols(self._symbols_for(rel, must_contain=needle)):
                if (kinds is None or symbol.kind in kinds) and pattern.matches(symbol, substring):
                    results.append(symbol)
        return results

    def symbol_at(self, relative_path: str, line: int) -> Symbol | None:
        """The innermost symbol whose range contains a 0-based line (None at file level)."""
        if self.language_of(relative_path) is None:
            return None
        best: Symbol | None = None
        for symbol in iter_symbols(self._symbols_for(relative_path)):
            if symbol.contains_line(line) and (best is None or symbol.start_line >= best.start_line):
                best = symbol
        return best

    def invalidate(self, relative_path: str) -> None:
        with self._lock:
            if self._entries.pop(relative_path, None) is not None:
                self._dirty = True

    # ---------------------------------------------------- full build / cache

    def build(self, progress: Callable[[int, str], None] | None = None) -> IndexStats:
        """Parse every source file (cached files are only checked) and save the cache."""
        files = symbols = parsed = large = 0
        for rel in self.iter_source_files():
            files += 1
            path = self.project.root / rel
            with self._lock:
                before = self._entries.get(rel)
            try:
                if path.stat().st_size > self._max_bytes:
                    large += 1
                    continue
            except OSError:
                continue
            file_symbols = self._symbols_for(rel)
            with self._lock:
                if self._entries.get(rel) is not before:
                    parsed += 1
            symbols += sum(1 for _ in iter_symbols(file_symbols))
            if progress is not None:
                progress(files, rel)
        self.save()
        return IndexStats(files=files, symbols=symbols, parsed=parsed, skipped_large=large)

    @property
    def cache_path(self) -> str:
        return os.path.join(self.project.data_dir, "cache", CACHE_FILE_NAME)

    def _load_cache(self) -> None:
        try:
            with open(self.cache_path, encoding="utf-8") as f:
                raw = json.load(f)
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            log.warning("Ignoring unreadable symbol cache %s: %s", self.cache_path, e)
            return
        if not isinstance(raw, dict) or raw.get("version") != __version__ or raw.get("format") != CACHE_FORMAT:
            return
        try:
            for rel, (mtime_ns, size, symbols) in raw.get("files", {}).items():
                self._entries[rel] = _Entry(mtime_ns, size, [Symbol.from_cache(s, rel) for s in symbols])
        except (TypeError, ValueError) as e:
            log.warning("Ignoring corrupt symbol cache: %s", e)
            self._entries.clear()

    def save(self) -> None:
        """Write the cache to ``.navi-code/cache`` (only if something changed)."""
        with self._lock:
            if not self._dirty:
                return
            files = {
                rel: [e.mtime_ns, e.size, [s.to_cache() for s in e.symbols]]
                for rel, e in self._entries.items()
                if (self.project.root / rel).is_file()
            }
            self._dirty = False
        payload = {"format": CACHE_FORMAT, "version": __version__, "files": files}
        try:
            self.project.ensure_data_dir()
            os.makedirs(os.path.dirname(self.cache_path), exist_ok=True)
            tmp = self.cache_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, separators=(",", ":"))
            os.replace(tmp, self.cache_path)
        except OSError as e:
            log.warning("Could not save symbol cache: %s", e)
            with self._lock:
                self._dirty = True
