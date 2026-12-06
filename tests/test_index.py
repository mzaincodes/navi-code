import json
import os
from pathlib import Path

import pytest

from navi_code.errors import PathError
from navi_code.project import Project
from navi_code.symbols.index import SymbolIndex
from navi_code.symbols.model import SymbolKind
from navi_code.symbols.namepath import NamePathPattern


def names(symbols) -> list[str]:
    return [s.name_path for s in symbols]


@pytest.fixture
def index(sample_root: Path) -> SymbolIndex:
    return SymbolIndex(Project(sample_root))


def test_name_path_patterns(index: SymbolIndex) -> None:
    assert names(index.find(NamePathPattern.parse("greet"))) == ["User/greet"]
    assert names(index.find(NamePathPattern.parse("User/greet"))) == ["User/greet"]
    assert names(index.find(NamePathPattern.parse("/User"))) == ["User"]
    assert names(index.find(NamePathPattern.parse("/greet"))) == []
    assert names(index.find(NamePathPattern.parse("__init__"))) == ["User/__init__", "UserService/__init__"]
    assert names(index.find(NamePathPattern.parse("__init__"), "app/services.py")) == ["UserService/__init__"]


def test_substring_matching_is_case_insensitive(index: SymbolIndex) -> None:
    found = names(index.find(NamePathPattern.parse("user"), substring=True))
    assert found == ["MAX_USERS", "User", "UserService", "ApiClient/fetchUser"]


def test_kind_filter(index: SymbolIndex) -> None:
    found = index.find(NamePathPattern.parse("role"), kinds={SymbolKind.FIELD})
    assert names(found) == ["User/role", "Admin/role"]
    assert index.find(NamePathPattern.parse("role"), kinds={SymbolKind.METHOD}) == []


def test_index_suffix_selects_one_match(index: SymbolIndex) -> None:
    pattern = NamePathPattern.parse("role[1]")
    assert pattern.index == 1 and pattern.parts == ("role",)
    assert names(pattern.select(index.find(pattern))) == ["Admin/role"]
    assert NamePathPattern.parse("role[5]").select(index.find(pattern)) == []


@pytest.mark.parametrize("bad", ["", "/", "a//b", "  "])
def test_invalid_patterns(bad: str) -> None:
    with pytest.raises(ValueError):
        NamePathPattern.parse(bad)


def test_ignored_files_are_not_indexed(index: SymbolIndex) -> None:
    assert index.find(NamePathPattern.parse("ignoredLibrary")) == []
    assert index.find(NamePathPattern.parse("ignored_build")) == []


def test_file_symbols_rejects_unsupported(index: SymbolIndex) -> None:
    with pytest.raises(PathError, match="not a supported source file"):
        index.file_symbols("README.md")


def test_symbol_at(index: SymbolIndex) -> None:
    assert index.symbol_at("app/models.py", 14).name_path == "User/greet"  # inside greet's body
    assert index.symbol_at("app/models.py", 0) is None  # module docstring


def test_cache_roundtrip_and_invalidation(sample_root: Path) -> None:
    first = SymbolIndex(Project(sample_root))
    stats = first.build()
    assert stats.files == 4 and stats.parsed == 4
    cache = json.loads(Path(first.cache_path).read_text())
    assert set(cache["files"]) == {"app/models.py", "app/services.py", "web/client.ts", "web/main.ts"}

    second = SymbolIndex(Project(sample_root))
    assert second.build().parsed == 0  # everything came from the cache
    assert names(second.find(NamePathPattern.parse("UserService/add"))) == ["UserService/add"]

    models = sample_root / "app" / "models.py"
    models.write_text(models.read_text() + "\n\ndef brand_new():\n    pass\n")
    st = models.stat()
    os.utime(models, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    assert names(second.find(NamePathPattern.parse("brand_new"))) == ["brand_new"]


def test_corrupt_cache_is_ignored(sample_root: Path) -> None:
    index = SymbolIndex(Project(sample_root))
    index.build()
    Path(index.cache_path).write_text("{not json")
    again = SymbolIndex(Project(sample_root))
    assert names(again.find(NamePathPattern.parse("User"))) == ["User"]


def test_language_restriction(sample_root: Path) -> None:
    (sample_root / ".navi-code").mkdir()
    (sample_root / ".navi-code" / "project.toml").write_text('languages = ["typescript"]\n')
    index = SymbolIndex(Project(sample_root))
    assert index.find(NamePathPattern.parse("User")) == []
    assert names(index.find(NamePathPattern.parse("ApiClient"))) == ["ApiClient"]
