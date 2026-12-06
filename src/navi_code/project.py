"""The project: its root folder, safe path handling, ignore rules and file I/O."""

from __future__ import annotations

import fnmatch
import os
import stat
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pathspec

from navi_code.config import DATA_DIR_NAME, ProjectConfig
from navi_code.errors import PathError

# Folders that are never interesting for code navigation.
DEFAULT_IGNORED_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        DATA_DIR_NAME,
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".nox",
        ".idea",
        ".vscode",
        ".next",
        ".nuxt",
        ".gradle",
        ".dart_tool",
        "dist",
        "build",
        "target",
        "coverage",
        ".cache",
    }
)


class Project:
    """A folder of code that navi-code works on.

    All paths given to and returned from the public API are *relative* POSIX paths (``src/app.py``).
    """

    def __init__(self, root: str | Path, config: ProjectConfig | None = None) -> None:
        root_path = Path(root).expanduser()
        if not root_path.is_dir():
            raise PathError(f"Project folder does not exist: {root_path}")
        self.root: Path = root_path.resolve()
        self.config: ProjectConfig = config if config is not None else ProjectConfig.load(self.root)
        self._config_spec = pathspec.GitIgnoreSpec.from_lines(self.config.ignore)
        self._gitignore_specs: dict[str, pathspec.GitIgnoreSpec | None] = {}

    # ------------------------------------------------------------------ paths

    @property
    def data_dir(self) -> Path:
        """The ``.navi-code`` folder (created on demand)."""
        return self.root / DATA_DIR_NAME

    def ensure_data_dir(self) -> Path:
        """Create ``.navi-code`` (with a ``.gitignore`` that excludes the cache) if missing."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        gitignore = self.data_dir / ".gitignore"
        if not gitignore.exists():
            gitignore.write_text("cache/\n", encoding="utf-8")
        return self.data_dir

    def resolve(self, relative_path: str, *, must_exist: bool = True) -> Path:
        """Turn a project-relative path into an absolute one, refusing anything outside the project.

        Symlinks are resolved first, so a link pointing outside the project is refused too.
        """
        rel = (relative_path or ".").strip()
        candidate = Path(rel).expanduser()
        if not candidate.is_absolute():
            candidate = self.root / candidate
        resolved = candidate.resolve()
        if resolved != self.root and self.root not in resolved.parents:
            raise PathError(f"Path '{relative_path}' is outside the project ({self.root}).")
        if must_exist and not resolved.exists():
            raise PathError(f"Path '{relative_path}' does not exist in the project.")
        return resolved

    def relative(self, path: str | Path) -> str:
        """Project-relative POSIX path for an absolute path inside the project ('' for the root)."""
        rel = Path(path).resolve().relative_to(self.root).as_posix()
        return "" if rel == "." else rel

    def normalize(self, relative_path: str, *, must_exist: bool = True) -> str:
        """Canonical relative form of a user-supplied path (validated)."""
        return self.relative(self.resolve(relative_path, must_exist=must_exist))

    # ----------------------------------------------------------------- ignore

    def is_ignored(self, relative_path: str, is_dir: bool | None = None) -> bool:
        """True if the path, or any folder above it, is ignored."""
        rel = relative_path.strip("/")
        if not rel:
            return False
        parts = rel.split("/")
        for i in range(1, len(parts)):
            if self._is_ignored_entry("/".join(parts[:i]), is_dir=True):
                return True
        if is_dir is None:
            is_dir = (self.root / rel).is_dir()
        return self._is_ignored_entry(rel, is_dir=is_dir)

    def _is_ignored_entry(self, rel: str, *, is_dir: bool) -> bool:
        """Check one entry against all rules, assuming its parent folders are not ignored."""
        name = rel.rsplit("/", 1)[-1]
        if is_dir and name in DEFAULT_IGNORED_DIRS:
            return True
        match_path = rel + "/" if is_dir else rel
        if self._config_spec.match_file(match_path):
            return True
        # .gitignore files apply to paths below the folder that holds them.
        parent_parts = rel.split("/")[:-1]
        for depth in range(len(parent_parts) + 1):
            base = "/".join(parent_parts[:depth])
            spec = self._gitignore_spec(base)
            if spec is None:
                continue
            sub_path = match_path[len(base) + 1 :] if base else match_path
            if spec.match_file(sub_path):
                return True
        return False

    def _gitignore_spec(self, base: str) -> pathspec.GitIgnoreSpec | None:
        if base not in self._gitignore_specs:
            path = self.root / base / ".gitignore" if base else self.root / ".gitignore"
            spec = None
            if path.is_file():
                try:
                    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
                    spec = pathspec.GitIgnoreSpec.from_lines(lines)
                except OSError:
                    spec = None
            self._gitignore_specs[base] = spec
        return self._gitignore_specs[base]

    # ---------------------------------------------------------------- listing

    def iter_files(self, relative_path: str = "") -> Iterator[str]:
        """Yield every non-ignored file under ``relative_path`` (a folder or a single file), sorted."""
        start = self.resolve(relative_path)
        start_rel = self.relative(start)
        if start.is_file():
            if not self.is_ignored(start_rel, is_dir=False):
                yield start_rel
            return
        if start_rel and self.is_ignored(start_rel, is_dir=True):
            return
        for dirpath, dirnames, filenames in os.walk(start, followlinks=False):
            dir_rel = self.relative(dirpath)
            prefix = f"{dir_rel}/" if dir_rel else ""
            dirnames[:] = sorted(
                d
                for d in dirnames
                if not os.path.islink(os.path.join(dirpath, d)) and not self._is_ignored_entry(prefix + d, is_dir=True)
            )
            for filename in sorted(filenames):
                rel = prefix + filename
                full = os.path.join(dirpath, filename)
                if os.path.islink(full) and not self._link_inside_project(full):
                    continue
                if not self._is_ignored_entry(rel, is_dir=False):
                    yield rel

    def _link_inside_project(self, path: str) -> bool:
        try:
            target = Path(path).resolve()
        except OSError:
            return False
        return target.is_file() and (target == self.root or self.root in target.parents)

    def list_dir(self, relative_path: str = "", recursive: bool = False) -> tuple[list[str], list[str]]:
        """List (folders, files) under a folder. Ignored entries are skipped."""
        start = self.resolve(relative_path)
        if not start.is_dir():
            raise PathError(f"'{relative_path}' is not a folder.")
        start_rel = self.relative(start)
        if start_rel and self.is_ignored(start_rel, is_dir=True):
            return [], []
        dirs: list[str] = []
        files: list[str] = []
        for dirpath, dirnames, filenames in os.walk(start, followlinks=False):
            dir_rel = self.relative(dirpath)
            prefix = f"{dir_rel}/" if dir_rel else ""
            kept = sorted(d for d in dirnames if not self._is_ignored_entry(prefix + d, is_dir=True))
            dirs.extend(prefix + d for d in kept)
            files.extend(prefix + f for f in sorted(filenames) if not self._is_ignored_entry(prefix + f, is_dir=False))
            dirnames[:] = kept if recursive else []
        return dirs, files

    def find_files(self, pattern: str, relative_path: str = "") -> list[str]:
        """Files whose relative path or file name matches a glob pattern (``*.py``, ``src/**/test_*.py``)."""
        return [
            rel
            for rel in self.iter_files(relative_path)
            if fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(rel.rsplit("/", 1)[-1], pattern)
        ]

    # -------------------------------------------------------------------- I/O

    def read_bytes(self, relative_path: str) -> bytes:
        path = self.resolve(relative_path)
        if not path.is_file():
            raise PathError(f"'{relative_path}' is not a file.")
        return path.read_bytes()

    def read_text(self, relative_path: str) -> str:
        data = self.read_bytes(relative_path)
        try:
            return data.decode(self.config.encoding)
        except UnicodeDecodeError as e:
            raise PathError(f"'{relative_path}' is not valid {self.config.encoding} text (binary file?): {e}") from e

    def write_bytes(self, relative_path: str, data: bytes) -> None:
        """Write a file atomically (temp file + rename), keeping the original file permissions."""
        path = self.resolve(relative_path, must_exist=False)
        if path.is_dir():
            raise PathError(f"'{relative_path}' is a folder.")
        path.parent.mkdir(parents=True, exist_ok=True)
        mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else None
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".navi-tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            if mode is not None:
                os.chmod(tmp, mode)
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    def write_text(self, relative_path: str, text: str) -> None:
        self.write_bytes(relative_path, text.encode(self.config.encoding))
