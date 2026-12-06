"""Supported languages: file extensions, tree-sitter grammars, symbol rules and language servers.

Adding a language means adding one :class:`LanguageSpec` to :data:`LANGUAGES`.

A :class:`SymbolRule` says "a tree-sitter node of this type is a symbol of this kind, and here is
how to find its name". The extractor (``symbols/extractor.py``) applies the rules generically.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import TYPE_CHECKING

import tree_sitter

from navi_code.symbols.model import CONTAINER_KINDS, SymbolKind

if TYPE_CHECKING:
    from navi_code.symbols.model import Symbol

Node = tree_sitter.Node
NameFn = Callable[[Node], "Node | None"]
KindFn = Callable[[Node, "Symbol | None", str], "SymbolKind | None"]


class Scope(Enum):
    """Where a rule may produce symbols."""

    ANY = "any"
    #: Not inside functions/methods (used for variables, so locals are not reported as symbols).
    OUTSIDE_FUNCTIONS = "outside_functions"


@dataclass(frozen=True)
class SymbolRule:
    """Turns one tree-sitter node type into a symbol."""

    kind: SymbolKind
    name: NameFn = field(default_factory=lambda: by_field("name"))
    kind_fn: KindFn | None = None
    scope: Scope = Scope.ANY
    #: Only match when the node's parent node has one of these types.
    parent_types: frozenset[str] | None = None
    #: If the parent node has one of these types and holds only this one declaration,
    #: the symbol's range is extended to the parent (e.g. ``const x = 1`` instead of ``x = 1``).
    range_parents: frozenset[str] = frozenset()


@dataclass(frozen=True)
class LanguageSpec:
    """Everything navi-code knows about one language."""

    name: str
    #: extension -> (grammar loader, LSP language id)
    extensions: MappingProxyType[str, tuple[Callable[[], object], str]]
    rules: MappingProxyType[str, SymbolRule]
    #: Node types that wrap a declaration and belong to it (decorators, ``export``).
    wrapper_types: frozenset[str]
    #: Key shared by languages served by the same language server (e.g. JS + TS).
    lsp_group: str
    #: Candidate language server commands, tried in order (first one installed wins).
    lsp_commands: tuple[tuple[str, ...], ...]

    def lsp_language_id(self, extension: str) -> str:
        return self.extensions[extension][1]


# ---------------------------------------------------------------- name helpers


def by_field(*names: str) -> NameFn:
    """Name = the first child found under one of the given field names."""

    def get(node: Node) -> Node | None:
        for name in names:
            child = node.child_by_field_name(name)
            if child is not None:
                return child
        return None

    return get


def _identifier_field(field_name: str, types: frozenset[str] = frozenset({"identifier"})) -> NameFn:
    """Name = a field, but only if it is a plain identifier (skips destructuring patterns etc.)."""

    def get(node: Node) -> Node | None:
        child = node.child_by_field_name(field_name)
        return child if child is not None and child.type in types else None

    return get


def _self_name(node: Node) -> Node | None:
    return node


def _java_declarator_name(node: Node) -> Node | None:
    declarator = node.child_by_field_name("declarator")
    return declarator.child_by_field_name("name") if declarator is not None else None


def _rust_impl_name(node: Node) -> Node | None:
    type_node = node.child_by_field_name("type")
    if type_node is not None and type_node.type == "generic_type":
        type_node = type_node.child_by_field_name("type") or type_node
    return type_node


# ---------------------------------------------------------------- kind helpers


def _is_upper_constant(name: str) -> bool:
    letters = [c for c in name if c.isalpha()]
    return bool(letters) and all(c.isupper() for c in letters)


def _python_assignment_kind(node: Node, parent: Symbol | None, name: str) -> SymbolKind | None:
    if parent is not None and parent.kind in CONTAINER_KINDS:
        return SymbolKind.FIELD
    return SymbolKind.CONSTANT if _is_upper_constant(name) else SymbolKind.VARIABLE


_JS_FUNCTION_VALUES = frozenset(
    {"arrow_function", "function_expression", "function", "generator_function", "generator_function_expression"}
)


def _js_declarator_kind(node: Node, parent: Symbol | None, name: str) -> SymbolKind | None:
    value = node.child_by_field_name("value")
    if value is not None and value.type in _JS_FUNCTION_VALUES:
        return SymbolKind.FUNCTION
    if value is not None and value.type in ("class", "class_expression"):
        return SymbolKind.CLASS
    declaration = node.parent
    if declaration is not None and declaration.child_count and declaration.children[0].type == "const":
        return SymbolKind.CONSTANT
    return SymbolKind.VARIABLE


def _js_method_kind(node: Node, parent: Symbol | None, name: str) -> SymbolKind | None:
    return SymbolKind.CONSTRUCTOR if name == "constructor" else SymbolKind.METHOD


def _js_field_kind(node: Node, parent: Symbol | None, name: str) -> SymbolKind | None:
    value = node.child_by_field_name("value")
    if value is not None and value.type in _JS_FUNCTION_VALUES:
        return SymbolKind.METHOD
    return SymbolKind.FIELD


def _go_type_kind(node: Node, parent: Symbol | None, name: str) -> SymbolKind | None:
    type_node = node.child_by_field_name("type")
    if type_node is not None and type_node.type == "struct_type":
        return SymbolKind.STRUCT
    if type_node is not None and type_node.type == "interface_type":
        return SymbolKind.INTERFACE
    return SymbolKind.TYPE_ALIAS


# ---------------------------------------------------------------- grammars


def _python_grammar() -> object:
    import tree_sitter_python

    return tree_sitter_python.language()


def _javascript_grammar() -> object:
    import tree_sitter_javascript

    return tree_sitter_javascript.language()


def _typescript_grammar() -> object:
    import tree_sitter_typescript

    return tree_sitter_typescript.language_typescript()


def _tsx_grammar() -> object:
    import tree_sitter_typescript

    return tree_sitter_typescript.language_tsx()


def _go_grammar() -> object:
    import tree_sitter_go

    return tree_sitter_go.language()


def _rust_grammar() -> object:
    import tree_sitter_rust

    return tree_sitter_rust.language()


def _java_grammar() -> object:
    import tree_sitter_java

    return tree_sitter_java.language()


# ---------------------------------------------------------------- rule tables

_K = SymbolKind

_PYTHON_RULES = {
    "class_definition": SymbolRule(_K.CLASS),
    "function_definition": SymbolRule(_K.FUNCTION),
    "assignment": SymbolRule(
        _K.VARIABLE,
        name=_identifier_field("left"),
        kind_fn=_python_assignment_kind,
        scope=Scope.OUTSIDE_FUNCTIONS,
        parent_types=frozenset({"expression_statement"}),
        range_parents=frozenset({"expression_statement"}),
    ),
}

_JS_RULES = {
    "class_declaration": SymbolRule(_K.CLASS),
    "function_declaration": SymbolRule(_K.FUNCTION),
    "generator_function_declaration": SymbolRule(_K.FUNCTION),
    "method_definition": SymbolRule(_K.METHOD, kind_fn=_js_method_kind),
    "field_definition": SymbolRule(_K.FIELD, name=by_field("property", "name"), kind_fn=_js_field_kind),
    "variable_declarator": SymbolRule(
        _K.VARIABLE,
        name=_identifier_field("name"),
        kind_fn=_js_declarator_kind,
        scope=Scope.OUTSIDE_FUNCTIONS,
        range_parents=frozenset({"lexical_declaration", "variable_declaration"}),
    ),
}

_TS_RULES = {
    **_JS_RULES,
    "abstract_class_declaration": SymbolRule(_K.CLASS),
    "interface_declaration": SymbolRule(_K.INTERFACE),
    "type_alias_declaration": SymbolRule(_K.TYPE_ALIAS),
    "enum_declaration": SymbolRule(_K.ENUM),
    "enum_assignment": SymbolRule(_K.ENUM_MEMBER, parent_types=frozenset({"enum_body"})),
    "property_identifier": SymbolRule(_K.ENUM_MEMBER, name=_self_name, parent_types=frozenset({"enum_body"})),
    "public_field_definition": SymbolRule(_K.FIELD, kind_fn=_js_field_kind),
    "method_signature": SymbolRule(_K.METHOD),
    "abstract_method_signature": SymbolRule(_K.METHOD),
    "property_signature": SymbolRule(_K.FIELD),
    "function_signature": SymbolRule(_K.FUNCTION),
    "internal_module": SymbolRule(_K.NAMESPACE),
}

_GO_RULES = {
    "function_declaration": SymbolRule(_K.FUNCTION),
    "method_declaration": SymbolRule(_K.METHOD),
    "type_spec": SymbolRule(_K.TYPE_ALIAS, kind_fn=_go_type_kind, range_parents=frozenset({"type_declaration"})),
    "type_alias": SymbolRule(_K.TYPE_ALIAS, range_parents=frozenset({"type_declaration"})),
    "field_declaration": SymbolRule(_K.FIELD, parent_types=frozenset({"field_declaration_list"})),
    "method_elem": SymbolRule(_K.METHOD),
    "method_spec": SymbolRule(_K.METHOD),
    "const_spec": SymbolRule(
        _K.CONSTANT, scope=Scope.OUTSIDE_FUNCTIONS, range_parents=frozenset({"const_declaration"})
    ),
    "var_spec": SymbolRule(_K.VARIABLE, scope=Scope.OUTSIDE_FUNCTIONS, range_parents=frozenset({"var_declaration"})),
}

_RUST_RULES = {
    "function_item": SymbolRule(_K.FUNCTION),
    "function_signature_item": SymbolRule(_K.FUNCTION),
    "struct_item": SymbolRule(_K.STRUCT),
    "union_item": SymbolRule(_K.STRUCT),
    "enum_item": SymbolRule(_K.ENUM),
    "enum_variant": SymbolRule(_K.ENUM_MEMBER),
    "trait_item": SymbolRule(_K.INTERFACE),
    "impl_item": SymbolRule(_K.IMPL, name=_rust_impl_name),
    "mod_item": SymbolRule(_K.MODULE),
    "const_item": SymbolRule(_K.CONSTANT, scope=Scope.OUTSIDE_FUNCTIONS),
    "static_item": SymbolRule(_K.VARIABLE, scope=Scope.OUTSIDE_FUNCTIONS),
    "type_item": SymbolRule(_K.TYPE_ALIAS),
    "macro_definition": SymbolRule(_K.MACRO),
    "field_declaration": SymbolRule(_K.FIELD, parent_types=frozenset({"field_declaration_list"})),
}

_JAVA_RULES = {
    "class_declaration": SymbolRule(_K.CLASS),
    "record_declaration": SymbolRule(_K.CLASS),
    "interface_declaration": SymbolRule(_K.INTERFACE),
    "annotation_type_declaration": SymbolRule(_K.INTERFACE),
    "enum_declaration": SymbolRule(_K.ENUM),
    "enum_constant": SymbolRule(_K.ENUM_MEMBER),
    "method_declaration": SymbolRule(_K.METHOD),
    "constructor_declaration": SymbolRule(_K.CONSTRUCTOR),
    "compact_constructor_declaration": SymbolRule(_K.CONSTRUCTOR),
    "field_declaration": SymbolRule(_K.FIELD, name=_java_declarator_name),
    "constant_declaration": SymbolRule(_K.CONSTANT, name=_java_declarator_name),
}


def _spec(
    name: str,
    extensions: dict[str, tuple[Callable[[], object], str]],
    rules: dict[str, SymbolRule],
    wrapper_types: set[str],
    lsp_group: str,
    lsp_commands: list[list[str]],
) -> LanguageSpec:
    return LanguageSpec(
        name=name,
        extensions=MappingProxyType(extensions),
        rules=MappingProxyType(rules),
        wrapper_types=frozenset(wrapper_types),
        lsp_group=lsp_group,
        lsp_commands=tuple(tuple(c) for c in lsp_commands),
    )


# typescript-language-server needs TypeScript <= 6 (it drives tsserver); TypeScript 7+ has its own server.
_TS_LSP = [["typescript-language-server", "--stdio"], ["tsc", "--lsp", "--stdio"]]

LANGUAGES: dict[str, LanguageSpec] = {
    spec.name: spec
    for spec in (
        _spec(
            "python",
            {".py": (_python_grammar, "python"), ".pyi": (_python_grammar, "python")},
            _PYTHON_RULES,
            {"decorated_definition"},
            "python",
            [["pyright-langserver", "--stdio"], ["basedpyright-langserver", "--stdio"], ["pylsp"]],
        ),
        _spec(
            "javascript",
            {
                ".js": (_javascript_grammar, "javascript"),
                ".mjs": (_javascript_grammar, "javascript"),
                ".cjs": (_javascript_grammar, "javascript"),
                ".jsx": (_javascript_grammar, "javascriptreact"),
            },
            _JS_RULES,
            {"export_statement"},
            "typescript",
            _TS_LSP,
        ),
        _spec(
            "typescript",
            {
                ".ts": (_typescript_grammar, "typescript"),
                ".mts": (_typescript_grammar, "typescript"),
                ".cts": (_typescript_grammar, "typescript"),
                ".tsx": (_tsx_grammar, "typescriptreact"),
            },
            _TS_RULES,
            {"export_statement", "ambient_declaration"},
            "typescript",
            _TS_LSP,
        ),
        _spec("go", {".go": (_go_grammar, "go")}, _GO_RULES, set(), "go", [["gopls"]]),
        _spec("rust", {".rs": (_rust_grammar, "rust")}, _RUST_RULES, set(), "rust", [["rust-analyzer"]]),
        _spec("java", {".java": (_java_grammar, "java")}, _JAVA_RULES, set(), "java", [["jdtls"]]),
    )
}

_BY_EXTENSION: dict[str, LanguageSpec] = {ext: spec for spec in LANGUAGES.values() for ext in spec.extensions}

_grammar_cache: dict[str, tree_sitter.Language] = {}
_grammar_lock = threading.Lock()


def extension_of(relative_path: str) -> str:
    name = relative_path.rsplit("/", 1)[-1]
    dot = name.rfind(".")
    return name[dot:].lower() if dot > 0 else ""


def language_for_path(relative_path: str) -> LanguageSpec | None:
    """The language of a file, by extension (None if unsupported)."""
    return _BY_EXTENSION.get(extension_of(relative_path))


def grammar_for_path(relative_path: str) -> tree_sitter.Language:
    """The tree-sitter grammar for a supported file (loaded once and cached)."""
    ext = extension_of(relative_path)
    spec = _BY_EXTENSION[ext]
    with _grammar_lock:
        if ext not in _grammar_cache:
            loader = spec.extensions[ext][0]
            _grammar_cache[ext] = tree_sitter.Language(loader())
        return _grammar_cache[ext]
