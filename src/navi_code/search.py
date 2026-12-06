"""Regex search across project files (for text that is not a symbol: strings, comments, config)."""

from __future__ import annotations

import fnmatch
import re
from bisect import bisect_right
from dataclasses import dataclass

from navi_code.errors import NaviError
from navi_code.project import Project

_BINARY_SNIFF = 8000


@dataclass(frozen=True)
class SearchMatch:
    """One match. ``line``/``end_line`` are 0-based; ``lines`` include the requested context."""

    relative_path: str
    line: int
    end_line: int
    first_context_line: int
    lines: tuple[str, ...]


def _glob_match(rel: str, pattern: str) -> bool:
    return fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(rel.rsplit("/", 1)[-1], pattern)


def search_project(
    project: Project,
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
    """Search files for a regex. Returns (matches, truncated).

    Without ``multiline`` the pattern is matched line by line; with it, against the whole file
    (``.`` then also matches line breaks).
    """
    flags = re.IGNORECASE if ignore_case else 0
    if multiline:
        flags |= re.MULTILINE | re.DOTALL
    try:
        regex = re.compile(pattern, flags)
    except re.error as e:
        raise NaviError(f"Invalid regular expression '{pattern}': {e}") from e
    max_bytes = project.config.max_file_size_kb * 1024 * 4
    matches: list[SearchMatch] = []
    for rel in project.iter_files(relative_path):
        if include_glob and not _glob_match(rel, include_glob):
            continue
        if exclude_glob and _glob_match(rel, exclude_glob):
            continue
        path = project.root / rel
        try:
            if path.stat().st_size > max_bytes:
                continue
            data = path.read_bytes()
        except OSError:
            continue
        if b"\0" in data[:_BINARY_SNIFF]:
            continue
        text = data.decode(project.config.encoding, errors="replace")
        lines = text.splitlines()
        for start, end in _match_spans(regex, text, lines, multiline):
            first = max(0, start - context_before)
            last = min(len(lines) - 1, end + context_after)
            matches.append(SearchMatch(rel, start, end, first, tuple(lines[first : last + 1])))
            if len(matches) >= max_matches:
                return matches, True
    return matches, False


def _match_spans(regex: re.Pattern[str], text: str, lines: list[str], multiline: bool) -> list[tuple[int, int]]:
    if not multiline:
        return [(i, i) for i, line in enumerate(lines) if regex.search(line)]
    # Map offsets to line numbers using the same line splitting as `lines`.
    starts: list[int] = []
    offset = 0
    for line in text.splitlines(keepends=True):
        starts.append(offset)
        offset += len(line)
    spans: list[tuple[int, int]] = []
    if not starts:
        return spans
    for m in regex.finditer(text):
        if m.start() == m.end() and m.start() >= len(text):
            break
        start = bisect_right(starts, m.start()) - 1
        end = bisect_right(starts, max(m.start(), m.end() - 1)) - 1
        spans.append((start, min(end, len(lines) - 1)))
    return spans
