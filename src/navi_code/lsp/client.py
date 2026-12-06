"""A small, synchronous Language Server Protocol client.

The language server runs as a child process and talks JSON-RPC over its stdin/stdout. A background
thread reads every message: answers to our requests complete a :class:`~concurrent.futures.Future`,
and requests *from* the server (configuration, progress, ...) get a sensible reply right away.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import logging
import os
import subprocess
import threading
import time
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path
from typing import IO, Any

from navi_code import __version__
from navi_code.errors import LspError

log = logging.getLogger(__name__)

_SHUTDOWN_TIMEOUT = 5.0


class LspClient:
    """One running language server process."""

    def __init__(self, command: list[str], root: Path, name: str, timeout: float) -> None:
        self.command = command
        self.root = root
        self.name = name
        self.timeout = timeout
        self._process: subprocess.Popen[bytes] | None = None
        self._ids = itertools.count(1)
        self._pending: dict[int, Future[Any]] = {}
        self._pending_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._reader: threading.Thread | None = None
        self._closed = False
        self._last_activity = time.monotonic()
        self._active_progress: set[Any] = set()
        self.capabilities: dict[str, Any] = {}

    # ------------------------------------------------------------ lifecycle

    @property
    def alive(self) -> bool:
        return self._process is not None and self._process.poll() is None and not self._closed

    def start(self) -> None:
        """Start the process and run the LSP ``initialize`` handshake."""
        log.info("Starting language server '%s': %s", self.name, " ".join(self.command))
        try:
            self._process = subprocess.Popen(
                self.command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self.root,
                env=os.environ.copy(),
            )
        except OSError as e:
            raise LspError(f"Cannot start language server '{self.name}' ({self.command[0]}): {e}") from e
        assert self._process.stdout is not None and self._process.stderr is not None
        self._reader = threading.Thread(
            target=self._read_loop, args=(self._process.stdout,), name=f"lsp-{self.name}", daemon=True
        )
        self._reader.start()
        threading.Thread(
            target=self._drain_stderr, args=(self._process.stderr,), name=f"lsp-{self.name}-stderr", daemon=True
        ).start()

        root_uri = self.root.as_uri()
        try:
            result = self.request(
                "initialize",
                {
                    "processId": os.getpid(),
                    "clientInfo": {"name": "navi-code", "version": __version__},
                    "rootUri": root_uri,
                    "rootPath": str(self.root),
                    "workspaceFolders": [{"uri": root_uri, "name": self.root.name}],
                    "capabilities": _CLIENT_CAPABILITIES,
                    "initializationOptions": {},
                },
            )
        except LspError:
            self.stop()
            raise
        self.capabilities = (result or {}).get("capabilities", {})
        self.notify("initialized", {})
        self._wait_until_settled()

    def _wait_until_settled(self, quiet_seconds: float = 0.5) -> None:
        """Wait for the server's start-up work (workspace scan, indexing) before the first request.

        Servers that report progress (``$/progress`` begin/end) are waited for until all progress has
        ended; servers that do not (e.g. pyright) until they have been quiet for ``quiet_seconds``.
        Bounded by the request timeout, so a busy server can never block navi-code for long.
        """
        deadline = time.monotonic() + self.timeout
        while self.alive and time.monotonic() < deadline:
            if not self._active_progress and time.monotonic() - self._last_activity >= quiet_seconds:
                return
            time.sleep(0.05)
        if self.alive:
            log.info("Language server '%s' still busy after %.0fs; continuing.", self.name, self.timeout)

    def wait_for_background_work(self, grace_seconds: float = 0.2) -> None:
        """Wait for work a server starts after a document is opened (e.g. loading a TypeScript project).

        Gives the server ``grace_seconds`` to announce work via ``$/progress``; if it does, waits until all
        announced work has ended (bounded by the request timeout).
        """
        grace_end = time.monotonic() + grace_seconds
        while self.alive and not self._active_progress and time.monotonic() < grace_end:
            time.sleep(0.02)
        deadline = time.monotonic() + self.timeout
        while self.alive and self._active_progress and time.monotonic() < deadline:
            time.sleep(0.05)

    def stop(self) -> None:
        """Ask the server to shut down; kill it if it does not."""
        if self._closed:
            return
        process = self._process
        if process is not None and process.poll() is None:
            try:
                self.request("shutdown", None, timeout=_SHUTDOWN_TIMEOUT)
                self.notify("exit", None)
            except LspError:
                pass
            try:
                process.wait(timeout=_SHUTDOWN_TIMEOUT)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=_SHUTDOWN_TIMEOUT)
        self._closed = True
        self._fail_pending(LspError(f"Language server '{self.name}' was stopped."))

    # ------------------------------------------------------------- messages

    def request(self, method: str, params: Any, timeout: float | None = None) -> Any:
        """Send a request and wait for its result."""
        if self._process is None or self._closed:
            raise LspError(f"Language server '{self.name}' is not running.")
        request_id = next(self._ids)
        future: Future[Any] = Future()
        with self._pending_lock:
            self._pending[request_id] = future
        try:
            self._send(_message(method, params, request_id))
            return future.result(timeout=timeout if timeout is not None else self.timeout)
        except FutureTimeout:
            self._send_quietly({"jsonrpc": "2.0", "method": "$/cancelRequest", "params": {"id": request_id}})
            raise LspError(
                f"Language server '{self.name}' did not answer '{method}' within "
                f"{timeout if timeout is not None else self.timeout:.0f}s."
            ) from None
        finally:
            with self._pending_lock:
                self._pending.pop(request_id, None)

    def notify(self, method: str, params: Any) -> None:
        """Send a notification (no answer expected)."""
        if self.alive:
            self._send(_message(method, params))

    def _send(self, message: dict[str, Any]) -> None:
        body = json.dumps(message, separators=(",", ":")).encode("utf-8")
        header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
        process = self._process
        if process is None or process.stdin is None:
            raise LspError(f"Language server '{self.name}' is not running.")
        try:
            with self._write_lock:
                process.stdin.write(header + body)
                process.stdin.flush()
        except (BrokenPipeError, OSError, ValueError) as e:
            raise LspError(f"Language server '{self.name}' closed its input: {e}") from e

    def _send_quietly(self, message: dict[str, Any]) -> None:
        with contextlib.suppress(LspError):
            self._send(message)

    # --------------------------------------------------------------- reader

    def _read_loop(self, stream: IO[bytes]) -> None:
        try:
            while True:
                message = _read_message(stream)
                if message is None:
                    break
                self._dispatch(message)
        except Exception as e:
            log.error("Language server '%s' reader stopped: %s", self.name, e)
        finally:
            self._fail_pending(LspError(f"Language server '{self.name}' exited unexpectedly."))

    def _dispatch(self, message: dict[str, Any]) -> None:
        self._last_activity = time.monotonic()
        if message.get("method") == "$/progress":
            self._track_progress(message.get("params") or {})
            return
        if "method" not in message:  # a response to one of our requests
            with self._pending_lock:
                future = self._pending.get(message.get("id"))  # type: ignore[arg-type]
            if future is None or future.done():
                return
            if "error" in message:
                error = message["error"] or {}
                future.set_exception(LspError(f"Language server '{self.name}' error: {error.get('message', error)}"))
            else:
                future.set_result(message.get("result"))
            return
        if "id" in message:  # a request from the server
            self._answer_server_request(message)

    def _track_progress(self, params: dict[str, Any]) -> None:
        token = params.get("token")
        value = params.get("value")
        kind = value.get("kind") if isinstance(value, dict) else None
        if kind == "begin":
            self._active_progress.add(token)
        elif kind == "end":
            self._active_progress.discard(token)

    def _answer_server_request(self, message: dict[str, Any]) -> None:
        method = message["method"]
        params = message.get("params") or {}
        response: dict[str, Any] = {"jsonrpc": "2.0", "id": message["id"]}
        if method == "workspace/configuration":
            response["result"] = [None for _ in params.get("items", [])]
        elif method == "workspace/workspaceFolders":
            response["result"] = [{"uri": self.root.as_uri(), "name": self.root.name}]
        elif method in (
            "client/registerCapability",
            "client/unregisterCapability",
            "window/workDoneProgress/create",
            "window/showMessageRequest",
            "workspace/semanticTokens/refresh",
            "workspace/inlayHint/refresh",
            "workspace/codeLens/refresh",
            "workspace/diagnostic/refresh",
        ):
            response["result"] = None
        elif method == "workspace/applyEdit":
            response["result"] = {"applied": False, "failureReason": "navi-code applies edits itself."}
        else:
            response["error"] = {"code": -32601, "message": f"Method not supported by navi-code: {method}"}
        self._send_quietly(response)

    def _drain_stderr(self, stream: IO[bytes]) -> None:
        for line in iter(stream.readline, b""):
            log.debug("[%s] %s", self.name, line.decode("utf-8", errors="replace").rstrip())

    def _fail_pending(self, error: LspError) -> None:
        with self._pending_lock:
            pending = list(self._pending.values())
            self._pending.clear()
        for future in pending:
            if not future.done():
                future.set_exception(error)


def _message(method: str, params: Any, request_id: int | None = None) -> dict[str, Any]:
    """A JSON-RPC message. ``params`` is left out when None (e.g. ``shutdown``/``exit`` take no params)."""
    message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if request_id is not None:
        message["id"] = request_id
    if params is not None:
        message["params"] = params
    return message


def _read_message(stream: IO[bytes]) -> dict[str, Any] | None:
    """Read one ``Content-Length``-framed JSON message (None at end of stream)."""
    length: int | None = None
    while True:
        line = stream.readline()
        if not line:
            return None
        line = line.strip()
        if not line:
            if length is None:
                continue
            break
        key, _, value = line.decode("ascii", errors="replace").partition(":")
        if key.strip().lower() == "content-length":
            length = int(value.strip())
    body = stream.read(length)
    if len(body) < length:
        return None
    try:
        message = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        log.warning("Skipping malformed language server message: %s", e)
        return {}
    return message if isinstance(message, dict) else {}


_CLIENT_CAPABILITIES: dict[str, Any] = {
    "general": {"positionEncodings": ["utf-16"]},
    "workspace": {
        "workspaceFolders": True,
        "configuration": True,
        "applyEdit": False,
        "workspaceEdit": {"documentChanges": True, "resourceOperations": []},
        "didChangeWatchedFiles": {"dynamicRegistration": False},
        "symbol": {"dynamicRegistration": False},
    },
    "textDocument": {
        "synchronization": {"dynamicRegistration": False, "didSave": False, "willSave": False},
        "definition": {"dynamicRegistration": False, "linkSupport": False},
        "references": {"dynamicRegistration": False},
        "rename": {"dynamicRegistration": False, "prepareSupport": False},
        "documentSymbol": {"dynamicRegistration": False, "hierarchicalDocumentSymbolSupport": True},
        "publishDiagnostics": {"relatedInformation": False},
    },
    "window": {"workDoneProgress": True},
}
