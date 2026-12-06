"""Turns engine results into compact text for the agent.

Plain indented text is used instead of JSON: it is easy for a model to read and costs far fewer
tokens. Every line number shown to the agent is 1-based (like an editor).
"""

from __future__ import annotations

from collections.abc import Callable

from navi_code.engine import ReferenceResult
from navi_code.search import SearchMatch
from navi_code.symbols.model import Symbol


def limit(text: str, max_chars: int) -> str:
    """Return ``text``, or an explanation if it is longer than ``max_chars``.

    A clear message is better than silently cut output: the agent learns to ask a narrower question.
    """
    if len(text) <= max_chars:
        return text
    return (
        f"The answer is too long ({len(text):,} characters; limit {max_chars:,}). Ask a narrower question: "
        "use a more specific relative_path, a smaller depth, include_body=false or a more precise pattern. "
        "If you really need everything, call again with a larger max_answer_chars."
    )


def symbol_line(symbol: Symbol, full_path: bool = False) -> str:
    name = symbol.name_path if full_path else symbol.name
    return f"{symbol.kind.value} {name}{symbol.signature_suffix}  {symbol.line_range}"


def _outline(symbols: list[Symbol], depth: int, level: int, out: list[str]) -> None:
    for symbol in symbols:
        out.append("  " * level + symbol_line(symbol))
        if depth > 0 and symbol.children:
            _outline(symbol.children, depth - 1, level + 1, out)


def format_overview(files: dict[str, list[Symbol]], depth: int) -> str:
    if not files:
        return "No supported source files found here."
    out: list[str] = []
    for rel, symbols in files.items():
        if not symbols and len(files) > 1:
            continue
        out.append(rel)
        if symbols:
            _outline(symbols, depth, 1, out)
        else:
            out.append("  (no symbols)")
    return "\n".join(out) if out else "No symbols found in these files."


def format_symbols(symbols: list[Symbol], depth: int, body_of: Callable[[Symbol], str] | None) -> str:
    if not symbols:
        return "No matching symbols. Try substring_matching=true, a shorter name path, or get_symbols_overview."
    out = [f"Found {len(symbols)} symbol(s):"]
    for symbol in symbols:
        out.append(f"{symbol.relative_path}  {symbol_line(symbol, full_path=True)}")
        if depth > 0 and symbol.children:
            _outline(symbol.children, depth - 1, 1, out)
        if body_of is not None:
            out.append("```")
            out.append(body_of(symbol))
            out.append("```")
    return "\n".join(out)


def format_references(result: ReferenceResult) -> str:
    symbol = result.symbol
    head = (
        f"{len(result.references)} reference(s) to {symbol.kind.value} {symbol.name_path} "
        f"({symbol.relative_path}:{symbol.start_line + 1}), found by {result.backend}."
    )
    out = [head]
    if result.note:
        out.append(f"Note: {result.note}")
    current = None
    for ref in result.references:
        if ref.relative_path != current:
            current = ref.relative_path
            out.append(current)
        where = ref.container.name_path if ref.container is not None else "(file level)"
        out.append(f"  L{ref.line + 1} in {where}: {ref.text}")
    return "\n".join(out)


def format_search(matches: list[SearchMatch], truncated: bool) -> str:
    if not matches:
        return "No matches."
    out: list[str] = []
    current = None
    for m in matches:
        if m.relative_path != current:
            current = m.relative_path
            out.append(current)
        elif len(m.lines) > 1:
            out.append("  --")
        for offset, text in enumerate(m.lines):
            number = m.first_context_line + offset
            sep = ":" if m.line <= number <= m.end_line else "-"
            out.append(f"  {number + 1}{sep} {text}")
    if truncated:
        out.append(f"(stopped after {len(matches)} matches; narrow the search to see more)")
    return "\n".join(out)
