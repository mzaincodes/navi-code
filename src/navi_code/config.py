"""Project configuration (``.navi-code/project.toml``).

The file is optional. Every setting has a sensible default, so navi-code works on any folder
without setup. ``navi-code init`` writes a commented template.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from navi_code.errors import ConfigError

DATA_DIR_NAME = ".navi-code"
CONFIG_FILE_NAME = "project.toml"

_TEMPLATE = """\
# navi-code project settings. Every key is optional.

# Name used to refer to this project.
name = "{name}"

# Languages to index. Empty list = every supported language found in the project.
# Supported: python, javascript, typescript, go, rust, java
languages = []

# Extra paths to skip, in .gitignore syntax (the project's .gitignore files are always used too).
ignore = []

# true = the agent may read code but never change files.
read_only = false

# Source file encoding.
encoding = "utf-8"

# Files larger than this are not parsed for symbols.
max_file_size_kb = 2048

# Default size limit (in characters) of a single tool answer.
max_answer_chars = 40000

# Extra text given to the agent when the project is opened (conventions, warnings, ...).
initial_prompt = ""

[lsp]
# Use real language servers (if installed) for exact references and safe renames.
enabled = true
# Seconds to wait for a language server answer.
timeout_seconds = 60

# Override the command used for a language server, e.g.:
# [lsp.servers]
# python = ["basedpyright-langserver", "--stdio"]
"""


@dataclass
class LspSettings:
    """Language server settings."""

    enabled: bool = True
    timeout_seconds: float = 60.0
    servers: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class ProjectConfig:
    """All per-project settings."""

    name: str
    languages: list[str] = field(default_factory=list)
    ignore: list[str] = field(default_factory=list)
    read_only: bool = False
    encoding: str = "utf-8"
    max_file_size_kb: int = 2048
    max_answer_chars: int = 40_000
    initial_prompt: str = ""
    lsp: LspSettings = field(default_factory=LspSettings)

    @classmethod
    def load(cls, root: Path) -> ProjectConfig:
        """Load the config for the project at ``root`` (defaults if the file does not exist)."""
        path = config_path(root)
        if not path.is_file():
            return cls(name=root.name)
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
            raise ConfigError(f"Cannot parse {path}: {e}") from e
        return cls.from_dict(data, default_name=root.name, source=str(path))

    @classmethod
    def from_dict(cls, data: dict[str, Any], default_name: str, source: str = "config") -> ProjectConfig:
        """Build a config from parsed TOML data, validating every value."""
        reader = _Reader(data, source)
        lsp_reader = _Reader(reader.table("lsp"), f"{source} [lsp]")
        servers_raw = lsp_reader.table("servers")
        servers: dict[str, list[str]] = {}
        for lang, cmd in servers_raw.items():
            if not (isinstance(cmd, list) and cmd and all(isinstance(c, str) and c for c in cmd)):
                raise ConfigError(f"{source}: lsp.servers.{lang} must be a non-empty list of strings")
            servers[str(lang)] = list(cmd)
        config = cls(
            name=reader.string("name", default_name) or default_name,
            languages=[s.lower() for s in reader.string_list("languages")],
            ignore=reader.string_list("ignore"),
            read_only=reader.boolean("read_only", False),
            encoding=reader.string("encoding", "utf-8"),
            max_file_size_kb=reader.positive_int("max_file_size_kb", 2048),
            max_answer_chars=reader.positive_int("max_answer_chars", 40_000),
            initial_prompt=reader.string("initial_prompt", ""),
            lsp=LspSettings(
                enabled=lsp_reader.boolean("enabled", True),
                timeout_seconds=float(lsp_reader.positive_int("timeout_seconds", 60)),
                servers=servers,
            ),
        )
        try:
            "".encode(config.encoding)
        except LookupError as e:
            raise ConfigError(f"{source}: unknown encoding {config.encoding!r}") from e
        return config


def config_path(root: Path) -> Path:
    """Path of the project config file."""
    return root / DATA_DIR_NAME / CONFIG_FILE_NAME


def write_template(root: Path, overwrite: bool = False) -> Path:
    """Write a commented config template for the project at ``root`` and return its path."""
    path = config_path(root)
    if path.exists() and not overwrite:
        raise ConfigError(f"{path} already exists")
    path.parent.mkdir(parents=True, exist_ok=True)
    name = root.name.replace("\\", "\\\\").replace('"', '\\"')
    path.write_text(_TEMPLATE.format(name=name), encoding="utf-8")
    return path


class _Reader:
    """Typed access to a TOML table with clear error messages."""

    def __init__(self, data: dict[str, Any], source: str) -> None:
        self._data = data
        self._source = source

    def _fail(self, key: str, expected: str) -> ConfigError:
        return ConfigError(f"{self._source}: '{key}' must be {expected}, got {self._data[key]!r}")

    def string(self, key: str, default: str) -> str:
        if key not in self._data:
            return default
        value = self._data[key]
        if not isinstance(value, str):
            raise self._fail(key, "a string")
        return value

    def boolean(self, key: str, default: bool) -> bool:
        if key not in self._data:
            return default
        value = self._data[key]
        if not isinstance(value, bool):
            raise self._fail(key, "true or false")
        return value

    def positive_int(self, key: str, default: int) -> int:
        if key not in self._data:
            return default
        value = self._data[key]
        if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
            raise self._fail(key, "a positive number")
        return int(value)

    def string_list(self, key: str) -> list[str]:
        if key not in self._data:
            return []
        value = self._data[key]
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise self._fail(key, "a list of strings")
        return list(value)

    def table(self, key: str) -> dict[str, Any]:
        if key not in self._data:
            return {}
        value = self._data[key]
        if not isinstance(value, dict):
            raise self._fail(key, "a table")
        return value
