"""Builds symbol trees (and finds identifier occurrences) from tree-sitter syntax trees."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

import tree_sitter

from navi_code.languages import LanguageSpec, Scope, SymbolRule
from navi_code.symbols.model import CALLABLE_KINDS, CONTAINER_KINDS, Symbol, SymbolKind

_SIGNATURE_MAX = 200


def extract_symbols(spec: LanguageSpec, tree: tree_sitter.Tree, data: bytes, relative_path: str) -> list[Symbol]:
    """All symbols of one file as a forest of top-level symbols, in source order.

    Uses an explicit stack (no recursion), so deeply nested code cannot hit Python's recursion limit.
    """
    roots: list[Symbol] = []
    stack: list[tuple[tree_sitter.Node, Symbol | None]] = [
        (child, None) for child in reversed(tree.root_node.named_children)
    ]
    while stack:
        node, parent = stack.pop()
        symbol = None
        rule = spec.rules.get(node.type)
        if rule is not None:
            symbol = _make_symbol(spec, rule, node, parent, data, relative_path)
            if symbol is not None:
                (parent.children if parent is not None else roots).append(symbol)
        next_parent = symbol if symbol is not None else parent
        stack.extend((child, next_parent) for child in reversed(node.named_children))
    return roots


def _make_symbol(
    spec: LanguageSpec,
    rule: SymbolRule,
    node: tree_sitter.Node,
    parent: Symbol | None,
    data: bytes,
    relative_path: str,
) -> Symbol | None:
    if rule.parent_types is not None and (node.parent is None or node.parent.type not in rule.parent_types):
        return None
    if rule.scope is Scope.OUTSIDE_FUNCTIONS and parent is not None and parent.kind in CALLABLE_KINDS:
        return None
    name_node = rule.name(node)
    if name_node is None or name_node.text is None:
        return None
    name = name_node.text.decode("utf-8", errors="replace").strip()
    if not name:
        return None
    kind = rule.kind_fn(node, parent, name) if rule.kind_fn is not None else rule.kind
    if kind is None:
        return None
    if kind is SymbolKind.FUNCTION and parent is not None and parent.kind in CONTAINER_KINDS:
        kind = SymbolKind.METHOD

    range_node = _range_node(spec, rule, node)
    return Symbol(
        name=name,
        kind=kind,
        relative_path=relative_path,
        start_line=range_node.start_point.row,
        end_line=range_node.end_point.row,
        start_byte=range_node.start_byte,
        end_byte=range_node.end_byte,
        name_line=name_node.start_point.row,
        name_byte_col=name_node.start_point.column,
        signature=_signature(node, data),
        parent=parent,
    )


def _range_node(spec: LanguageSpec, rule: SymbolRule, node: tree_sitter.Node) -> tree_sitter.Node:
    """The node whose range the symbol covers: the declaration plus its own wrappers."""
    range_node = node
    parent = node.parent
    if (
        parent is not None
        and parent.type in rule.range_parents
        and sum(1 for c in parent.named_children if c.type == node.type) == 1
    ):
        range_node = parent
        parent = parent.parent
    while parent is not None and parent.type in spec.wrapper_types:
        range_node = parent
        parent = parent.parent
    return range_node


def _signature(node: tree_sitter.Node, data: bytes) -> str:
    """The declaration head (everything before the body), on one line."""
    body = node.child_by_field_name("body")
    if body is None:
        value = node.child_by_field_name("value")
        if value is not None:
            body = value.child_by_field_name("body")
    if body is not None and body.start_byte > node.start_byte:
        text = data[node.start_byte : body.start_byte].decode("utf-8", errors="replace")
    else:
        text = data[node.start_byte : node.end_byte].decode("utf-8", errors="replace").split("\n", 1)[0]
    text = " ".join(text.split())
    text = text.rstrip(" :{;")
    if text.endswith("=>"):
        text = text[:-2].rstrip()
    if len(text) > _SIGNATURE_MAX:
        text = text[: _SIGNATURE_MAX - 1] + "…"
    return text


@dataclass(frozen=True)
class Occurrence:
    """A place where an identifier with a given name appears."""

    line: int
    byte_col: int
    start_byte: int
    end_byte: int


def find_identifier_occurrences(tree: tree_sitter.Tree, name: str) -> Iterator[Occurrence]:
    """Every identifier-like token whose text equals ``name`` (comments and strings never match)."""
    wanted = name.encode("utf-8")
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if node.child_count == 0:
            if node.type.endswith("identifier") and node.text == wanted:
                yield Occurrence(node.start_point.row, node.start_point.column, node.start_byte, node.end_byte)
            continue
        stack.extend(reversed(node.children))


def first_error_line(tree: tree_sitter.Tree) -> int | None:
    """0-based line of the first syntax error, or None if the file parses cleanly."""
    if not tree.root_node.has_error:
        return None
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if node.is_error or node.is_missing:
            return node.start_point.row
        stack.extend(reversed([c for c in node.children if c.has_error or c.is_error or c.is_missing]))
    return tree.root_node.start_point.row
