import textwrap

import pytest
import tree_sitter

from navi_code.languages import grammar_for_path, language_for_path
from navi_code.symbols.extractor import extract_symbols, find_identifier_occurrences, first_error_line
from navi_code.symbols.model import Symbol, iter_symbols


def parse(rel: str, source: str) -> tuple[list[Symbol], tree_sitter.Tree, bytes]:
    data = textwrap.dedent(source).encode()
    tree = tree_sitter.Parser(grammar_for_path(rel)).parse(data)
    spec = language_for_path(rel)
    assert spec is not None
    return extract_symbols(spec, tree, data, rel), tree, data


def outline(rel: str, source: str) -> list[tuple[str, str]]:
    symbols, _, _ = parse(rel, source)
    return [(s.kind.value, s.name_path) for s in iter_symbols(symbols)]


def test_python() -> None:
    result = outline(
        "a.py",
        """\
        MAX = 3
        name: str = "x"
        class Svc(Base):
            level = 1
            @staticmethod
            def make(a, b) -> int:
                local = 2
                def inner(): pass
                return a
        """,
    )
    assert result == [
        ("Constant", "MAX"),
        ("Variable", "name"),
        ("Class", "Svc"),
        ("Field", "Svc/level"),
        ("Method", "Svc/make"),
        ("Function", "Svc/make/inner"),
    ]


def test_python_decorated_range_and_signature() -> None:
    symbols, _, data = parse(
        "a.py",
        """\
        class A:
            @property
            def value(self) -> int:
                return 1
        """,
    )
    method = symbols[0].children[0]
    assert data[method.start_byte : method.end_byte].decode().startswith("@property")
    assert method.start_line == 1 and method.end_line == 3
    assert method.signature == "def value(self) -> int"
    assert method.signature_suffix == "(self) -> int"
    assert (method.name_line, method.name_byte_col) == (2, 8)


def test_typescript() -> None:
    result = outline(
        "a.ts",
        """\
        export const API = "x";
        let counter = 0;
        export const add = (a: number, b: number): number => a + b;
        export default class User extends Base {
          private name: string;
          handler = () => 1;
          constructor(n: string) { this.name = n; }
          async greet(x: number): Promise<string> { const y = 1; return ""; }
        }
        export interface I { id: number; run(x: string): void; }
        type T = string;
        enum Color { Red, Green = 2 }
        namespace NS { export function f() {} }
        function* gen() {}
        """,
    )
    assert result == [
        ("Constant", "API"),
        ("Variable", "counter"),
        ("Function", "add"),
        ("Class", "User"),
        ("Field", "User/name"),
        ("Method", "User/handler"),
        ("Constructor", "User/constructor"),
        ("Method", "User/greet"),
        ("Interface", "I"),
        ("Field", "I/id"),
        ("Method", "I/run"),
        ("TypeAlias", "T"),
        ("Enum", "Color"),
        ("EnumMember", "Color/Red"),
        ("EnumMember", "Color/Green"),
        ("Namespace", "NS"),
        ("Function", "NS/f"),
        ("Function", "gen"),
    ]


def test_typescript_export_is_part_of_the_symbol() -> None:
    symbols, _, data = parse("a.ts", "export function f(a: number): void {}\n")
    assert data[symbols[0].start_byte : symbols[0].end_byte].decode().startswith("export function f")
    assert symbols[0].signature_suffix == "(a: number): void"


def test_tsx_and_jsx() -> None:
    assert outline("a.tsx", "export const App = () => <div>hi</div>;\n") == [("Function", "App")]
    assert outline("a.jsx", "function App() { return <div/>; }\n") == [("Function", "App")]


def test_javascript_class_fields() -> None:
    result = outline("a.js", "class A { count = 0; static make() {} }\nconst B = class {};\n")
    assert result == [("Class", "A"), ("Field", "A/count"), ("Method", "A/make"), ("Class", "B")]


def test_go() -> None:
    result = outline(
        "a.go",
        """\
        package main
        const Pi = 3.14
        var x int
        type Server struct {
        \tName string
        }
        type Handler interface { Serve(w int) error }
        type ID = string
        func (s *Server) Start(port int) error { y := 1; return nil }
        func main() {}
        """,
    )
    assert result == [
        ("Constant", "Pi"),
        ("Variable", "x"),
        ("Struct", "Server"),
        ("Field", "Server/Name"),
        ("Interface", "Handler"),
        ("Method", "Handler/Serve"),
        ("TypeAlias", "ID"),
        ("Method", "Start"),
        ("Function", "main"),
    ]


def test_rust() -> None:
    result = outline(
        "a.rs",
        """\
        const MAX: u32 = 1;
        struct Point<T> { x: T }
        enum E { A, B(i32) }
        trait Shape { fn area(&self) -> f64; }
        impl<T> Point<T> { pub fn new(x: T) -> Self { Point { x } } }
        mod m { pub fn inner() {} }
        macro_rules! sq { ($x:expr) => { $x * $x }; }
        fn main() { const LOCAL: u8 = 1; }
        """,
    )
    assert result == [
        ("Constant", "MAX"),
        ("Struct", "Point"),
        ("Field", "Point/x"),
        ("Enum", "E"),
        ("EnumMember", "E/A"),
        ("EnumMember", "E/B"),
        ("Interface", "Shape"),
        ("Method", "Shape/area"),
        ("Impl", "Point"),
        ("Method", "Point/new"),
        ("Module", "m"),
        ("Function", "m/inner"),
        ("Macro", "sq"),
        ("Function", "main"),
    ]


def test_java() -> None:
    result = outline(
        "A.java",
        """\
        public class A {
          private static final int MAX = 1;
          public A(int x) {}
          public int add(int a, int b) { int z = 1; return a + b; }
          enum Kind { ONE }
          interface I { int X = 1; void run(); }
          record R(int a) {}
        }
        """,
    )
    assert result == [
        ("Class", "A"),
        ("Field", "A/MAX"),
        ("Constructor", "A/A"),
        ("Method", "A/add"),
        ("Enum", "A/Kind"),
        ("EnumMember", "A/Kind/ONE"),
        ("Interface", "A/I"),
        ("Constant", "A/I/X"),
        ("Method", "A/I/run"),
        ("Class", "A/R"),
    ]


def test_signature_suffix_uses_whole_words() -> None:
    symbols, _, _ = parse("a.ts", "namespace NS { export function f(x: number) {} }\n")
    f = symbols[0].children[0]
    assert f.signature_suffix == "(x: number)"


def test_identifier_occurrences_skip_strings_and_comments() -> None:
    _, tree, _ = parse("a.py", 'def f(): pass\n# f in a comment\ns = "f"\nf()\nobj.f()\n')
    lines = [o.line for o in find_identifier_occurrences(tree, "f")]
    assert lines == [0, 3, 4]


def test_first_error_line() -> None:
    _, good, _ = parse("a.py", "def f():\n    return 1\n")
    _, bad, _ = parse("a.py", "def f():\n    return 1\n\ndef g(:\n")
    assert first_error_line(good) is None
    assert first_error_line(bad) == 3


@pytest.mark.parametrize("rel", ["a.txt", "Makefile", "a.c"])
def test_unsupported_files(rel: str) -> None:
    assert language_for_path(rel) is None


def test_deep_nesting_does_not_hit_recursion_limit() -> None:
    source = "x = " + "(" * 3000 + "1" + ")" * 3000 + "\n"
    assert outline("a.py", source) == [("Variable", "x")]
