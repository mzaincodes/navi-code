from pathlib import Path

import pytest

from navi_code.engine import NaviEngine
from navi_code.errors import MemoryStoreError, NaviError
from navi_code.repl import NaviRepl

# ------------------------------------------------------------------ memory


def test_memory_roundtrip_and_topics(engine: NaviEngine, sample_root: Path) -> None:
    assert engine.memory.list() == []
    engine.memory.write("project_overview", "Overview")
    engine.memory.write("modules/auth.md", "Auth notes")
    assert engine.memory.list() == ["modules/auth", "project_overview"]
    assert engine.memory.list("modules") == ["modules/auth"]
    assert engine.memory.read("modules/auth") == "Auth notes\n"
    assert (sample_root / ".navi-code" / "memories" / "modules" / "auth.md").is_file()
    assert (sample_root / ".navi-code" / ".gitignore").read_text() == "cache/\n"
    engine.memory.delete("modules/auth")
    assert engine.memory.list() == ["project_overview"]
    assert not (sample_root / ".navi-code" / "memories" / "modules").exists()


@pytest.mark.parametrize("name", ["../escape", "a/../../b", "", "/", "bad|name", ".hidden"])
def test_memory_rejects_bad_names(engine: NaviEngine, name: str) -> None:
    with pytest.raises(MemoryStoreError, match="Invalid memory name"):
        engine.memory.write(name, "x")


def test_memory_missing_and_empty(engine: NaviEngine) -> None:
    with pytest.raises(MemoryStoreError, match="does not exist"):
        engine.memory.read("nope")
    with pytest.raises(MemoryStoreError, match="empty"):
        engine.memory.write("x", "  ")


# ------------------------------------------------------------------ search


def test_search_line_mode_with_context(engine: NaviEngine) -> None:
    matches, truncated = engine.search(r"def greet", context_before=1)
    assert not truncated
    assert [(m.relative_path, m.line + 1) for m in matches] == [("app/models.py", 14), ("app/services.py", 13)]
    assert matches[0].lines == ("", '    def greet(self, greeting: str = "Hello") -> str:')


def test_search_globs_and_case(engine: NaviEngine) -> None:
    matches, _ = engine.search("api_url", ignore_case=True, include_glob="*.ts")
    assert {m.relative_path for m in matches} == {"web/client.ts"}
    matches, _ = engine.search(r"\bUser\b", exclude_glob="app/*")
    assert matches == []


def test_search_multiline_and_limit(engine: NaviEngine) -> None:
    matches, _ = engine.search(r"class User:.*?role", multiline=True)
    assert [(m.line + 1, m.end_line + 1) for m in matches] == [(6, 9)]
    matches, truncated = engine.search("e", max_matches=3)
    assert len(matches) == 3 and truncated


def test_search_skips_binary_and_ignored(engine: NaviEngine, sample_root: Path) -> None:
    (sample_root / "blob.bin").write_bytes(b"\0\0needle\0")
    matches, _ = engine.search("needle|ignoredLibrary")
    assert matches == []


def test_search_bad_regex(engine: NaviEngine) -> None:
    with pytest.raises(NaviError, match="Invalid regular expression"):
        engine.search("(")


# -------------------------------------------------------------------- REPL


def test_repl_returns_last_expression_and_prints(engine: NaviEngine) -> None:
    repl = NaviRepl(lambda: engine)
    out = repl.run('svc = navi.find_symbol("UserService")[0]\nprint("hi")\n[c.name for c in svc.children]')
    assert out == "hi\n['__init__', 'add', 'greet_all']"


def test_repl_keeps_variables_and_shows_symbols_compactly(engine: NaviEngine) -> None:
    repl = NaviRepl(lambda: engine)
    assert repl.run("x = 41") == "(no output)"
    assert repl.run("x + 1") == "42"
    assert repl.run('navi.find_symbol("greet")') == "<Method User/greet app/models.py:L14-15>"
    assert repl.run('navi.body(navi.get_symbol("Admin/is_admin", "app"))').startswith("    @property")


def test_repl_errors_show_user_code_only(engine: NaviEngine) -> None:
    repl = NaviRepl(lambda: engine)
    out = repl.run('a = 1\nnavi.get_symbol("missing", "app")')
    assert "line 2" in out and 'navi.get_symbol("missing", "app")' in out
    assert "SymbolNotFoundError: No symbol 'missing'" in out
    assert "engine.py" not in out
    assert "SyntaxError" in repl.run("def (")
    assert "not allowed" in repl.run("raise SystemExit(1)")


def test_repl_reset(engine: NaviEngine) -> None:
    repl = NaviRepl(lambda: engine)
    repl.run("x = 1")
    repl.reset()
    assert "NameError" in repl.run("x")
