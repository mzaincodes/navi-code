from pathlib import Path

import pytest

from navi_code.engine import NaviEngine
from navi_code.errors import EditError

GREET_NEW = '''\
    def greet(self, greeting: str = "Hi") -> str:
        return f"{greeting}!! {self.name}"'''


def test_body_includes_decorators_and_indentation(engine: NaviEngine) -> None:
    symbol = engine.get_symbol("Admin/is_admin", "app/models.py")
    assert engine.body(symbol) == "    @property\n    def is_admin(self) -> bool:\n        return True"


def test_replace_symbol_body(engine: NaviEngine, sample_root: Path) -> None:
    result = engine.replace_symbol_body("User/greet", "app/models.py", GREET_NEW)
    assert result.warnings == []
    text = (sample_root / "app" / "models.py").read_text()
    assert 'def greet(self, greeting: str = "Hi") -> str:\n        return f"{greeting}!! {self.name}"\n' in text
    assert "class Admin(User):" in text  # the rest of the file is untouched
    assert engine.body(engine.get_symbol("User/greet", "app/models.py")) == GREET_NEW


def test_replace_body_adds_missing_first_line_indent(engine: NaviEngine, sample_root: Path) -> None:
    engine.replace_symbol_body("User/greet", "app/models.py", GREET_NEW.lstrip())
    assert '\n    def greet(self, greeting: str = "Hi")' in (sample_root / "app" / "models.py").read_text()


def test_replace_body_warns_about_new_syntax_errors(engine: NaviEngine) -> None:
    result = engine.replace_symbol_body("User/greet", "app/models.py", "    def greet(self:\n        pass")
    assert result.warnings and "syntax error" in result.warnings[0]


def test_replace_body_rejects_empty(engine: NaviEngine) -> None:
    with pytest.raises(EditError, match="empty"):
        engine.replace_symbol_body("User/greet", "app/models.py", "   \n")


def test_insert_after_and_before(engine: NaviEngine, sample_root: Path) -> None:
    engine.insert_after_symbol("User/greet", "app/models.py", "\n    def bye(self) -> str:\n        return 'bye'\n")
    engine.insert_before_symbol("User", "app/models.py", "import os\n\n\n")
    text = (sample_root / "app" / "models.py").read_text()
    assert "return f\"{greeting}, {self.name}\"\n\n    def bye(self) -> str:\n        return 'bye'\n" in text
    assert "MAX_USERS = 100\n\n\nimport os\n\n\nclass User:" in text
    assert [s.name for s in engine.get_symbol("User", "app/models.py").children] == [
        "role",
        "__init__",
        "greet",
        "bye",
    ]


def test_insert_after_last_symbol_without_trailing_newline(engine: NaviEngine, sample_root: Path) -> None:
    (sample_root / "app" / "tail.py").write_text("def a():\n    pass")
    engine.insert_after_symbol("a", "app/tail.py", "def b():\n    pass")
    assert (sample_root / "app" / "tail.py").read_text() == "def a():\n    pass\ndef b():\n    pass\n"


def test_crlf_line_endings_are_kept(engine: NaviEngine, sample_root: Path) -> None:
    path = sample_root / "app" / "crlf.py"
    path.write_bytes(b"def a():\r\n    return 1\r\n\r\ndef b():\r\n    return 2\r\n")
    engine.replace_symbol_body("a", "app/crlf.py", "def a():\n    return 10")
    engine.insert_after_symbol("b", "app/crlf.py", "\ndef c():\n    return 3\n")
    data = path.read_bytes()
    assert b"\n" not in data.replace(b"\r\n", b"")
    assert data == b"def a():\r\n    return 10\r\n\r\ndef b():\r\n    return 2\r\n\r\ndef c():\r\n    return 3\r\n"


def test_replace_content_literal(engine: NaviEngine, sample_root: Path) -> None:
    engine.replace_content("app/models.py", "MAX_USERS = 100", "MAX_USERS = 5")
    assert "MAX_USERS = 5\n" in (sample_root / "app" / "models.py").read_text()


def test_replace_content_must_be_unique_unless_allowed(engine: NaviEngine, sample_root: Path) -> None:
    with pytest.raises(EditError, match="matches 2 times"):
        engine.replace_content("app/models.py", "role = ", "kind = ")
    result = engine.replace_content("app/models.py", "role = ", "kind = ", allow_multiple=True)
    assert "2 occurrence" in result.message
    assert (sample_root / "app" / "models.py").read_text().count("kind = ") == 2


def test_replace_content_regex_with_backreference(engine: NaviEngine, sample_root: Path) -> None:
    engine.replace_content("app/models.py", r"MAX_USERS = (\d+)", r"MAX_USERS = \1 * 2", regex=True)
    assert "MAX_USERS = 100 * 2" in (sample_root / "app" / "models.py").read_text()


def test_replace_content_errors(engine: NaviEngine) -> None:
    with pytest.raises(EditError, match="not found"):
        engine.replace_content("app/models.py", "does not exist", "x")
    with pytest.raises(EditError, match="Invalid regular expression"):
        engine.replace_content("app/models.py", "(", "x", regex=True)


def test_create_text_file(engine: NaviEngine, sample_root: Path) -> None:
    assert "Created" in engine.create_text_file("docs/new.md", "# New\n").message
    assert "Overwrote" in engine.create_text_file("docs/new.md", "# Newer\n").message
    assert (sample_root / "docs" / "new.md").read_text() == "# Newer\n"


def test_edits_refresh_the_index(engine: NaviEngine) -> None:
    engine.insert_after_symbol("make_service", "app/services.py", "\n\ndef added_later():\n    return 1\n")
    assert [s.name_path for s in engine.find_symbol("added_later")] == ["added_later"]


def test_read_only_project_blocks_all_edits(sample_root: Path) -> None:
    (sample_root / ".navi-code").mkdir()
    (sample_root / ".navi-code" / "project.toml").write_text("read_only = true\n[lsp]\nenabled = false\n")
    eng = NaviEngine(sample_root)
    before = (sample_root / "app" / "models.py").read_text()
    with pytest.raises(EditError, match="read-only"):
        eng.replace_symbol_body("User/greet", "app/models.py", GREET_NEW)
    with pytest.raises(EditError, match="read-only"):
        eng.replace_content("app/models.py", "MAX_USERS", "MAX")
    with pytest.raises(EditError, match="read-only"):
        eng.create_text_file("x.txt", "x")
    with pytest.raises(EditError, match="read-only"):
        eng.rename_symbol("User", "app/models.py", "Person", allow_syntactic=True)
    assert (sample_root / "app" / "models.py").read_text() == before
    assert not (sample_root / "x.txt").exists()
    eng.close()


def test_apply_workspace_edit_with_utf16_positions(engine: NaviEngine, sample_root: Path) -> None:
    path = sample_root / "app" / "emoji.py"
    path.write_text('s = "😀"; value = 1\nprint(value)\n')
    uri = path.as_uri()
    # In UTF-16 the emoji is 2 code units, so `value` on line 0 starts at character 10.
    edit = {
        "changes": {
            uri: [
                {
                    "range": {"start": {"line": 0, "character": 10}, "end": {"line": 0, "character": 15}},
                    "newText": "total",
                },
                {
                    "range": {"start": {"line": 1, "character": 6}, "end": {"line": 1, "character": 11}},
                    "newText": "total",
                },
            ]
        }
    }
    result = engine.editor.apply_workspace_edit(edit, engine.lsp.uri_to_relative)
    assert result.files == ["app/emoji.py"]
    assert path.read_text() == 's = "😀"; total = 1\nprint(total)\n'


def test_workspace_edit_outside_project_changes_nothing(engine: NaviEngine, sample_root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.py"
    outside.write_text("x = 1\n")
    rng = {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 1}}
    edit = {
        "changes": {
            (sample_root / "app" / "models.py").as_uri(): [{"range": rng, "newText": "Y"}],
            outside.as_uri(): [{"range": rng, "newText": "y"}],
        }
    }
    before = (sample_root / "app" / "models.py").read_text()
    with pytest.raises(EditError, match="outside the project"):
        engine.editor.apply_workspace_edit(edit, engine.lsp.uri_to_relative)
    assert (sample_root / "app" / "models.py").read_text() == before
    assert outside.read_text() == "x = 1\n"


def test_workspace_edit_file_operations_are_refused(engine: NaviEngine) -> None:
    with pytest.raises(EditError, match="Unsupported file operation"):
        engine.editor.apply_workspace_edit(
            {"documentChanges": [{"kind": "rename", "oldUri": "file:///a", "newUri": "file:///b"}]},
            engine.lsp.uri_to_relative,
        )
