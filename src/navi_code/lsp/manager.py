"""Starts language servers on demand and offers the few LSP features navi-code needs.

* A server is started the first time a feature is used for one of its languages.
* If no server is installed (or it fails), the manager says so and callers fall back to
  tree-sitter based results.
* Files are opened in the server with their current disk contents before each request, so the
  server always sees what is on disk (including navi-code's own edits).
"""

from __future__ import annotations

import logging
import os
import shutil
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import url2pathname

from navi_code.config import LspSettings
from navi_code.errors import LspError
from navi_code.languages import LANGUAGES, LanguageSpec, extension_of, language_for_path
from navi_code.lsp.client import LspClient
from navi_code.project import Project
from navi_code.text_utils import byte_col_to_utf16, line_bytes

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Location:
    """A position reported by a language server, converted to a project-relative path."""

    relative_path: str
    line: int  # 0-based
    utf16_col: int


@dataclass
class _OpenDocument:
    version: int
    text: str


class _Server:
    """A language server plus the documents opened in it."""

    def __init__(self, client: LspClient) -> None:
        self.client = client
        self.documents: dict[str, _OpenDocument] = {}


class LspManager:
    """All language servers of one project."""

    def __init__(self, project: Project, settings: LspSettings) -> None:
        self.project = project
        self.settings = settings
        self._servers: dict[str, _Server] = {}
        self._failures: dict[str, str] = {}
        self._lock = threading.RLock()

    # --------------------------------------------------------------- status

    def commands_for(self, spec: LanguageSpec) -> list[list[str]]:
        """Installed commands that can start the server for a language, in order of preference."""
        override = self.settings.servers.get(spec.name) or self.settings.servers.get(spec.lsp_group)
        candidates = [override] if override else [list(c) for c in spec.lsp_commands]
        commands: list[list[str]] = []
        for candidate in candidates:
            executable = self._which(candidate[0])
            if executable is not None:
                command = [executable, *candidate[1:]]
                if os.name == "nt" and executable.lower().endswith((".cmd", ".bat")):
                    command = ["cmd", "/c", *command]
                commands.append(command)
        return commands

    def _which(self, program: str) -> str | None:
        """Find a program on PATH or in the project's own tool folders (node_modules/.bin, .venv)."""
        if os.path.isabs(program):
            return program if os.access(program, os.X_OK) else None
        local_dirs = [
            self.project.root / "node_modules" / ".bin",
            self.project.root / ".venv" / ("Scripts" if os.name == "nt" else "bin"),
        ]
        path = os.pathsep.join([*(str(d) for d in local_dirs if d.is_dir()), os.environ.get("PATH", "")])
        return shutil.which(program, path=path)

    def status(self, languages: list[str]) -> dict[str, str]:
        """Human-readable state of the server for each language."""
        result: dict[str, str] = {}
        for name in languages:
            spec = LANGUAGES[name]
            group = spec.lsp_group
            if not self.settings.enabled:
                result[name] = "disabled (tree-sitter only)"
            elif group in self._servers and self._servers[group].client.alive:
                result[name] = "running"
            elif group in self._failures:
                result[name] = f"failed: {self._failures[group]} (using tree-sitter)"
            else:
                commands = self.commands_for(spec)
                result[name] = (
                    f"available: {' '.join(commands[0])} (starts on first use)"
                    if commands
                    else f"not installed (install {spec.lsp_commands[0][0]} for exact results; using tree-sitter)"
                )
        return result

    # ------------------------------------------------------------- features

    def references(self, relative_path: str, line: int, byte_col: int) -> list[Location] | None:
        """References to the symbol at a position, including its declaration(s). None if no server is usable.

        Declarations are requested on purpose: some servers (e.g. TypeScript 7's ``tsc --lsp``) count import
        and re-export lines as declarations and would drop them otherwise. Callers remove the definition itself.
        """
        server = self._server_for(relative_path)
        if server is None:
            return None
        params = {
            **self._position_params(server, relative_path, line, byte_col),
            "context": {"includeDeclaration": True},
        }
        result = self._request(server, relative_path, "textDocument/references", params)
        return None if result is None else self._locations(result)

    def rename(self, relative_path: str, line: int, byte_col: int, new_name: str) -> dict[str, Any] | None:
        """The workspace edit for renaming the symbol at a position. None if no server is usable."""
        server = self._server_for(relative_path)
        if server is None:
            return None
        params = {**self._position_params(server, relative_path, line, byte_col), "newName": new_name}
        result = self._request(server, relative_path, "textDocument/rename", params)
        if result is None:
            raise LspError("The language server cannot rename the symbol at this position.")
        return result

    def file_changed(self, relative_path: str, created: bool = False) -> None:
        """Tell running servers that a file changed on disk (after navi-code edited it)."""
        with self._lock:
            servers = list(self._servers.values())
        uri = self._uri(relative_path)
        for server in servers:
            if not server.client.alive:
                continue
            try:
                if relative_path in server.documents:
                    self._sync_document(server, relative_path)
                server.client.notify(
                    "workspace/didChangeWatchedFiles", {"changes": [{"uri": uri, "type": 1 if created else 2}]}
                )
            except LspError as e:
                log.debug("Could not notify language server about %s: %s", relative_path, e)

    def shutdown(self) -> None:
        with self._lock:
            servers = list(self._servers.values())
            self._servers.clear()
        for server in servers:
            try:
                server.client.stop()
            except Exception as e:
                log.debug("Error while stopping language server: %s", e)

    # ------------------------------------------------------------- internals

    def _server_for(self, relative_path: str) -> _Server | None:
        if not self.settings.enabled:
            return None
        spec = language_for_path(relative_path)
        if spec is None:
            return None
        group = spec.lsp_group
        with self._lock:
            server = self._servers.get(group)
            if server is not None:
                if server.client.alive:
                    return server
                del self._servers[group]
                self._failures[group] = "the server stopped"
                return None
            if group in self._failures:
                return None
            errors: list[str] = []
            for command in self.commands_for(spec):
                client = LspClient(command, self.project.root, name=group, timeout=self.settings.timeout_seconds)
                try:
                    client.start()
                except LspError as e:
                    log.warning("%s", e)
                    errors.append(str(e))
                    continue
                server = self._servers[group] = _Server(client)
                return server
            if errors:
                self._failures[group] = "; ".join(errors)
            return None

    def _request(self, server: _Server, relative_path: str, method: str, params: dict[str, Any]) -> Any:
        try:
            return server.client.request(method, params)
        except LspError:
            if not server.client.alive:
                with self._lock:
                    self._servers.pop(server.client.name, None)
                    self._failures[server.client.name] = "the server stopped"
            raise

    def _position_params(self, server: _Server, relative_path: str, line: int, byte_col: int) -> dict[str, Any]:
        data = self._sync_document(server, relative_path).encode(self.project.config.encoding)
        utf16_col = byte_col_to_utf16(line_bytes(data, line), byte_col, self.project.config.encoding)
        return {
            "textDocument": {"uri": self._uri(relative_path)},
            "position": {"line": line, "character": utf16_col},
        }

    def _sync_document(self, server: _Server, relative_path: str) -> str:
        """Make sure the server has the file open with its current disk contents; return the text."""
        text = self.project.read_text(relative_path)
        doc = server.documents.get(relative_path)
        uri = self._uri(relative_path)
        if doc is None:
            spec = language_for_path(relative_path)
            assert spec is not None
            server.client.notify(
                "textDocument/didOpen",
                {
                    "textDocument": {
                        "uri": uri,
                        "languageId": spec.lsp_language_id(extension_of(relative_path)),
                        "version": 1,
                        "text": text,
                    }
                },
            )
            server.documents[relative_path] = _OpenDocument(1, text)
            server.client.wait_for_background_work()
        elif doc.text != text:
            doc.version += 1
            doc.text = text
            server.client.notify(
                "textDocument/didChange",
                {"textDocument": {"uri": uri, "version": doc.version}, "contentChanges": [{"text": text}]},
            )
        return text

    def _uri(self, relative_path: str) -> str:
        return (self.project.root / relative_path).as_uri()

    def uri_to_relative(self, uri: str) -> str | None:
        """Project-relative path of a ``file://`` URI (None if outside the project or ignored)."""
        parsed = urlparse(uri)
        if parsed.scheme != "file":
            return None
        raw = url2pathname(parsed.path)  # also decodes %XX escapes
        if parsed.netloc and os.name == "nt":
            raw = f"//{parsed.netloc}{raw}"
        try:
            path = Path(raw).resolve()
        except OSError:
            return None
        if path != self.project.root and self.project.root not in path.parents:
            return None
        rel = self.project.relative(path)
        if not rel or self.project.is_ignored(rel, is_dir=False):
            return None
        return rel

    def _locations(self, result: Any) -> list[Location]:
        locations: list[Location] = []
        for item in result if isinstance(result, list) else [result]:
            if not isinstance(item, dict):
                continue
            uri = item.get("uri") or item.get("targetUri")
            rng = item.get("range") or item.get("targetSelectionRange") or item.get("targetRange")
            if not uri or not rng:
                continue
            rel = self.uri_to_relative(uri)
            if rel is None:
                continue
            start = rng["start"]
            locations.append(Location(rel, int(start["line"]), int(start["character"])))
        return locations
