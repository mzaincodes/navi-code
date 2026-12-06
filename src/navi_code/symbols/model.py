"""The symbol model: a tree of named code elements (classes, functions, methods, fields, ...)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class SymbolKind(StrEnum):
    """What kind of code element a symbol is."""

    MODULE = "Module"
    NAMESPACE = "Namespace"
    CLASS = "Class"
    INTERFACE = "Interface"
    STRUCT = "Struct"
    ENUM = "Enum"
    ENUM_MEMBER = "EnumMember"
    IMPL = "Impl"
    FUNCTION = "Function"
    METHOD = "Method"
    CONSTRUCTOR = "Constructor"
    FIELD = "Field"
    VARIABLE = "Variable"
    CONSTANT = "Constant"
    TYPE_ALIAS = "TypeAlias"
    MACRO = "Macro"

    @classmethod
    def parse(cls, value: str) -> SymbolKind:
        """Case-insensitive lookup (``"method"`` -> ``SymbolKind.METHOD``)."""
        wanted = value.strip().lower().replace("_", "").replace(" ", "")
        for kind in cls:
            if kind.value.lower() == wanted:
                return kind
        valid = ", ".join(k.value for k in cls)
        raise ValueError(f"Unknown symbol kind '{value}'. Valid kinds: {valid}")


#: Kinds whose members are methods/fields.
CONTAINER_KINDS = frozenset(
    {SymbolKind.CLASS, SymbolKind.INTERFACE, SymbolKind.STRUCT, SymbolKind.ENUM, SymbolKind.IMPL}
)
#: Kinds that contain executable code (their local variables are not symbols).
CALLABLE_KINDS = frozenset({SymbolKind.FUNCTION, SymbolKind.METHOD, SymbolKind.CONSTRUCTOR})
#: Kinds for which the signature is worth showing in outlines.
SIGNATURE_KINDS = CALLABLE_KINDS | {SymbolKind.CLASS, SymbolKind.INTERFACE, SymbolKind.STRUCT}


@dataclass(eq=False)
class Symbol:
    """One named code element.

    Lines and columns are 0-based and refer to the UTF-8 bytes of the file (as tree-sitter reports them).
    ``start_byte``/``end_byte`` cover the whole element including decorators and ``export`` keywords.
    """

    name: str
    kind: SymbolKind
    relative_path: str
    start_line: int
    end_line: int
    start_byte: int
    end_byte: int
    name_line: int
    name_byte_col: int
    signature: str = ""
    children: list[Symbol] = field(default_factory=list)
    parent: Symbol | None = field(default=None, repr=False)

    @property
    def name_path_parts(self) -> tuple[str, ...]:
        parts: list[str] = []
        node: Symbol | None = self
        while node is not None:
            parts.append(node.name)
            node = node.parent
        return tuple(reversed(parts))

    @property
    def name_path(self) -> str:
        """Path of names from the top of the file, e.g. ``UserService/authenticate``."""
        return "/".join(self.name_path_parts)

    @property
    def line_range(self) -> str:
        """1-based line range for display, e.g. ``L10-58`` (or ``L5`` for one line)."""
        start, end = self.start_line + 1, self.end_line + 1
        return f"L{start}" if start == end else f"L{start}-{end}"

    @property
    def signature_suffix(self) -> str:
        """The part of the signature after the name, e.g. ``(self, x) -> int`` (empty if not useful)."""
        if self.kind not in SIGNATURE_KINDS or not self.signature:
            return ""
        match = re.search(rf"(?<![\w$]){re.escape(self.name)}(?![\w$])", self.signature)
        if match is None:
            return ""
        rest = self.signature[match.end() :].strip()
        if rest.startswith("="):  # `const fn = (a, b) =>`
            rest = rest[1:].strip()
            for prefix in ("async ", "function*", "function"):
                if rest.startswith(prefix):
                    rest = rest[len(prefix) :].strip()
        if not rest or rest[0] in "(<[:":
            return rest
        return " " + rest

    def __repr__(self) -> str:
        return f"<{self.kind.value} {self.name_path} {self.relative_path}:{self.line_range}>"

    def iter_tree(self) -> Iterator[Symbol]:
        """This symbol and all its descendants (depth-first, in source order)."""
        stack = [self]
        while stack:
            node = stack.pop()
            yield node
            stack.extend(reversed(node.children))

    def contains_line(self, line: int) -> bool:
        return self.start_line <= line <= self.end_line

    # ---------------------------------------------------------------- cache

    def to_cache(self) -> list[Any]:
        """Compact JSON-friendly form (used by the on-disk index cache)."""
        return [
            self.name,
            self.kind.value,
            self.start_line,
            self.end_line,
            self.start_byte,
            self.end_byte,
            self.name_line,
            self.name_byte_col,
            self.signature,
            [c.to_cache() for c in self.children],
        ]

    @classmethod
    def from_cache(cls, data: list[Any], relative_path: str, parent: Symbol | None = None) -> Symbol:
        name, kind, sl, el, sb, eb, nl, nc, sig, children = data
        symbol = cls(
            name=name,
            kind=SymbolKind(kind),
            relative_path=relative_path,
            start_line=sl,
            end_line=el,
            start_byte=sb,
            end_byte=eb,
            name_line=nl,
            name_byte_col=nc,
            signature=sig,
            parent=parent,
        )
        symbol.children = [cls.from_cache(c, relative_path, symbol) for c in children]
        return symbol


def iter_symbols(roots: list[Symbol]) -> Iterator[Symbol]:
    """All symbols of a forest, depth-first in source order."""
    for root in roots:
        yield from root.iter_tree()
