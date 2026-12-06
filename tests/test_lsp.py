"""Tests against real language servers. Skipped when the server is not installed.

To run them: ``npm install -g pyright typescript-language-server typescript`` (or put their
``node_modules/.bin`` folder on PATH), then run pytest as usual.
"""

import shutil
from pathlib import Path

import pytest

from navi_code.engine import NaviEngine

needs_pyright = pytest.mark.skipif(shutil.which("pyright-langserver") is None, reason="pyright not installed")
needs_tsserver = pytest.mark.skipif(
    shutil.which("typescript-language-server") is None, reason="typescript-language-server not installed"
)
pytestmark = pytest.mark.lsp


@pytest.fixture
def lsp_engine(sample_root: Path):
    (sample_root / "app" / "shapes.py").write_text(
        "class A:\n"
        "    def run(self) -> None: ...\n"
        "\n"
        "\n"
        "class B:\n"
        "    def run(self) -> None: ...\n"
        "\n"
        "\n"
        "def use(a: A, b: B) -> None:\n"
        "    a.run()\n"
        "    b.run()\n"
    )
    (sample_root / "tsconfig.json").write_text('{"compilerOptions": {"strict": true}, "include": ["web"]}\n')
    eng = NaviEngine(sample_root)
    yield eng
    eng.close()


def ref_lines(engine: NaviEngine, name_path: str, rel: str) -> tuple[str, list[tuple[str, int]]]:
    result = engine.references(name_path, rel)
    return result.backend, [(r.relative_path, r.line + 1) for r in result.references]


@needs_pyright
def test_python_references_via_pyright(lsp_engine: NaviEngine) -> None:
    backend, lines = ref_lines(lsp_engine, "User", "app/models.py")
    assert backend == "language server"
    assert lines == [
        ("app/models.py", 18),
        ("app/services.py", 1),
        ("app/services.py", 6),
        ("app/services.py", 8),
        ("app/services.py", 9),
    ]
    assert lsp_engine.lsp.status(["python"])["python"] == "running"


@needs_pyright
def test_language_server_tells_same_named_methods_apart(lsp_engine: NaviEngine) -> None:
    # tree-sitter would report both a.run() and b.run(); the language server knows the types.
    assert ref_lines(lsp_engine, "A/run", "app/shapes.py") == ("language server", [("app/shapes.py", 10)])
    assert ref_lines(lsp_engine, "B/run", "app/shapes.py") == ("language server", [("app/shapes.py", 11)])


@needs_pyright
def test_python_rename_via_pyright(lsp_engine: NaviEngine, sample_root: Path) -> None:
    result = lsp_engine.rename_symbol("A/run", "app/shapes.py", "execute")
    assert "(language server)" in result.message
    text = (sample_root / "app" / "shapes.py").read_text()
    assert "    def execute(self) -> None: ..." in text
    assert "    a.execute()\n    b.run()\n" in text  # B.run is untouched

    lsp_engine.rename_symbol("User", "app/models.py", "Person")
    assert "class Person:" in (sample_root / "app" / "models.py").read_text()
    assert "from app.models import Person" in (sample_root / "app" / "services.py").read_text()
    # The server sees navi-code's own edits: references to the new name are found.
    backend, lines = ref_lines(lsp_engine, "Person", "app/models.py")
    assert backend == "language server" and ("app/services.py", 9) in lines


@needs_tsserver
def test_typescript_references_and_rename(lsp_engine: NaviEngine, sample_root: Path) -> None:
    backend, lines = ref_lines(lsp_engine, "createClient", "web/client.ts")
    assert backend == "language server"
    assert lines == [("web/main.ts", 1), ("web/main.ts", 3)]

    lsp_engine.rename_symbol("ApiClient/fetchUser", "web/client.ts", "loadUser")
    assert "async loadUser(id: number)" in (sample_root / "web" / "client.ts").read_text()
    assert "client.loadUser(1);" in (sample_root / "web" / "main.ts").read_text()


def test_missing_server_falls_back_to_tree_sitter(sample_root: Path) -> None:
    (sample_root / ".navi-code").mkdir()
    (sample_root / ".navi-code" / "project.toml").write_text(
        '[lsp.servers]\npython = ["definitely-not-installed-langserver"]\n'
    )
    eng = NaviEngine(sample_root)
    try:
        backend, lines = ref_lines(eng, "UserService", "app/services.py")
        assert backend == "tree-sitter"
        assert lines == [("app/services.py", 18), ("app/services.py", 19)]
        assert "not installed" in eng.lsp.status(["python"])["python"]
    finally:
        eng.close()


def test_crashing_server_falls_back_to_tree_sitter(sample_root: Path) -> None:
    (sample_root / ".navi-code").mkdir()
    (sample_root / ".navi-code" / "project.toml").write_text('[lsp.servers]\npython = ["false"]\n')
    eng = NaviEngine(sample_root)
    try:
        backend, _ = ref_lines(eng, "UserService", "app/services.py")
        assert backend == "tree-sitter"
        assert eng.lsp.status(["python"])["python"].startswith("failed")
    finally:
        eng.close()
