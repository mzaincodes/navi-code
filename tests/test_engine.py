from pathlib import Path

import pytest

from navi_code.engine import NaviEngine
from navi_code.errors import AmbiguousSymbolError, EditError, PathError, SymbolNotFoundError


def refs(engine: NaviEngine, name_path: str, rel: str) -> list[tuple[str, int, str]]:
    result = engine.references(name_path, rel)
    return [(r.relative_path, r.line + 1, r.container.name_path if r.container else "") for r in result.references]


def test_overview_of_file_and_folder(engine: NaviEngine) -> None:
    files = engine.overview("app/models.py")
    assert list(files) == ["app/models.py"]
    assert [s.name for s in files["app/models.py"]] == ["MAX_USERS", "User", "Admin"]
    assert list(engine.overview("")) == ["app/models.py", "app/services.py", "web/client.ts", "web/main.ts"]


def test_find_symbol_with_kinds(engine: NaviEngine) -> None:
    assert [s.name_path for s in engine.find_symbol("User", kinds=["class"])] == ["User"]
    assert engine.find_symbol("User", exclude_kinds=["Class"]) == []
    with pytest.raises(ValueError, match="Unknown symbol kind"):
        engine.find_symbol("User", kinds=["widget"])


def test_get_symbol_errors_are_helpful(engine: NaviEngine) -> None:
    with pytest.raises(SymbolNotFoundError, match=r"Similar symbols: .*greet_all"):
        engine.get_symbol("greet_everyone", "app")
    with pytest.raises(AmbiguousSymbolError, match=r"__init__\[0\].*__init__\[1\]"):
        engine.get_symbol("__init__", "app")
    assert engine.get_symbol("__init__[1]", "app").name_path == "UserService/__init__"
    with pytest.raises(SymbolNotFoundError, match="out of range"):
        engine.get_symbol("__init__[7]", "app")
    with pytest.raises(SymbolNotFoundError, match="Invalid name path"):
        engine.get_symbol("a//b", "app")


def test_syntactic_references(engine: NaviEngine) -> None:
    result = engine.references("User", "app/models.py")
    assert result.backend == "tree-sitter"
    assert "approximate" in result.note
    assert refs(engine, "User", "app/models.py") == [
        ("app/models.py", 18, "Admin"),  # class Admin(User)
        ("app/services.py", 1, ""),  # import
        ("app/services.py", 6, "UserService/__init__"),
        ("app/services.py", 8, "UserService/add"),
        ("app/services.py", 9, "UserService/add"),
    ]  # the comment mentioning "User" in greet_all is not a reference


def test_references_skip_other_definitions_with_same_name(engine: NaviEngine) -> None:
    # `greet` is called once (u.greet()); the definition itself is not a reference.
    assert refs(engine, "User/greet", "app/models.py") == [("app/services.py", 15, "UserService/greet_all")]


def test_typescript_references_cross_files(engine: NaviEngine) -> None:
    assert refs(engine, "createClient", "web/client.ts") == [("web/main.ts", 1, ""), ("web/main.ts", 3, "client")]


def test_rename_without_language_server_needs_permission(engine: NaviEngine) -> None:
    with pytest.raises(EditError, match="allow_syntactic=true"):
        engine.rename_symbol("UserService", "app/services.py", "AccountService")


def test_syntactic_rename(engine: NaviEngine, sample_root: Path) -> None:
    result = engine.rename_symbol("User", "app/models.py", "Person", allow_syntactic=True)
    assert set(result.files) == {"app/models.py", "app/services.py"}
    models = (sample_root / "app" / "models.py").read_text()
    services = (sample_root / "app" / "services.py").read_text()
    assert "class Person:" in models and "class Admin(Person):" in models
    assert "from app.models import Person" in services
    assert "user = Person(name)" in services
    assert '"User" in this comment' in services  # comments are untouched
    assert [s.name_path for s in engine.find_symbol("Person")] == ["Person"]


def test_rename_validates_new_name(engine: NaviEngine) -> None:
    with pytest.raises(EditError, match="not a valid identifier"):
        engine.rename_symbol("User", "app/models.py", "not valid", allow_syntactic=True)
    with pytest.raises(EditError, match="same as the old"):
        engine.rename_symbol("User", "app/models.py", "User", allow_syntactic=True)


def test_read_line_ranges(engine: NaviEngine) -> None:
    assert engine.read("app/models.py", 1, 1) == '"""Data models."""\n'
    assert engine.read("app/models.py", start_line=3, end_line=3) == "MAX_USERS = 100\n"
    with pytest.raises(PathError, match="1-based"):
        engine.read("app/models.py", 0, 2)
    with pytest.raises(PathError, match="only"):
        engine.read("app/models.py", 500, 501)


def test_shell(engine: NaviEngine) -> None:
    result = engine.run_shell("echo hello && echo oops 1>&2 && exit 3", cwd="app")
    assert result.exit_code == 3
    assert result.stdout.strip() == "hello"
    assert result.stderr.strip() == "oops"
    assert engine.run_shell("pwd", cwd="app").stdout.strip().endswith("app")
    slow = engine.run_shell("sleep 5", timeout_seconds=0.5)
    assert slow.timed_out and "timed out" in slow.render()


def test_onboarding_status(engine: NaviEngine) -> None:
    assert "no memories yet" in engine.onboarding()
    engine.memory.write("project_overview", "A sample.")
    assert "already done" in engine.onboarding() and "project_overview" in engine.onboarding()


def test_help_lists_operations(engine: NaviEngine) -> None:
    text = engine.help()
    assert "navi.find_symbol(name_path" in text
    assert "navi.references(" in text
    assert "_on_file_changed" not in text
