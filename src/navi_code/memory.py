"""Memories: short Markdown notes about a project, kept in ``.navi-code/memories/``.

The agent writes them once (during onboarding) and reads them in later chats instead of
re-exploring the codebase. They are plain files, so people can read, edit and commit them.
Names may contain ``/`` to group notes into topics (``modules/auth``).
"""

from __future__ import annotations

import re
from pathlib import Path

from navi_code.errors import MemoryStoreError
from navi_code.project import Project

_NAME = re.compile(r"^[A-Za-z0-9_\-][A-Za-z0-9_\-. ]*(/[A-Za-z0-9_\-][A-Za-z0-9_\-. ]*)*$")
_SUFFIX = ".md"


class MemoryStore:
    """Read and write project memories."""

    def __init__(self, project: Project) -> None:
        self.project = project

    @property
    def directory(self) -> Path:
        return self.project.data_dir / "memories"

    def _path(self, name: str) -> Path:
        clean = name.strip().removesuffix(_SUFFIX).strip("/")
        if not clean or not _NAME.match(clean) or any(part in (".", "..") for part in clean.split("/")):
            raise MemoryStoreError(
                f"Invalid memory name '{name}'. Use letters, digits, '-', '_', '.', and '/' for topics "
                "(e.g. 'project_overview' or 'modules/auth')."
            )
        return self.directory / f"{clean}{_SUFFIX}"

    def write(self, name: str, content: str) -> str:
        """Create or replace a memory. Returns the memory name."""
        if self.project.config.read_only:
            raise MemoryStoreError("The project is read-only; memories cannot be written.")
        if not content.strip():
            raise MemoryStoreError("Memory content is empty.")
        path = self._path(name)
        self.project.ensure_data_dir()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content if content.endswith("\n") else content + "\n", encoding="utf-8")
        return self._name_of(path)

    def read(self, name: str) -> str:
        path = self._path(name)
        if not path.is_file():
            available = ", ".join(self.list()) or "none"
            raise MemoryStoreError(f"Memory '{name}' does not exist. Available memories: {available}.")
        return path.read_text(encoding="utf-8")

    def delete(self, name: str) -> None:
        if self.project.config.read_only:
            raise MemoryStoreError("The project is read-only; memories cannot be deleted.")
        path = self._path(name)
        if not path.is_file():
            raise MemoryStoreError(f"Memory '{name}' does not exist.")
        path.unlink()
        parent = path.parent
        while parent != self.directory and parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent

    def list(self, topic: str = "") -> list[str]:
        """Names of all memories (optionally only those under a topic), sorted."""
        if not self.directory.is_dir():
            return []
        names = sorted(self._name_of(p) for p in self.directory.rglob(f"*{_SUFFIX}") if p.is_file())
        prefix = topic.strip("/")
        return [n for n in names if not prefix or n == prefix or n.startswith(prefix + "/")]

    def _name_of(self, path: Path) -> str:
        return path.relative_to(self.directory).as_posix().removesuffix(_SUFFIX)
