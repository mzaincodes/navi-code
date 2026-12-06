"""The code-execution interface: the agent sends Python code that uses the ``navi`` engine object.

Why: with separate tools, every intermediate result travels through the model's context. With the
REPL, the agent can chain several lookups, filter them in Python and return only the final answer.
Variables persist between calls, like a notebook.

The code runs inside the navi-code process with the user's permissions, exactly like the shell tool.
It is meant for a local, trusted agent.
"""

from __future__ import annotations

import ast
import builtins
import io
import linecache
import pprint
import traceback
from collections.abc import Callable
from contextlib import redirect_stderr, redirect_stdout
from typing import Any

from navi_code.engine import NaviEngine
from navi_code.symbols.model import Symbol

_FILENAME = "<navi_repl>"


class NaviRepl:
    """A persistent Python namespace with ``navi`` bound to the active engine."""

    def __init__(self, engine_provider: Callable[[], NaviEngine]) -> None:
        self._engine_provider = engine_provider
        self._namespace: dict[str, Any] = {"__name__": "__navi_repl__", "__builtins__": builtins}

    def reset(self) -> None:
        """Forget all variables (used when another project is activated)."""
        self._namespace = {"__name__": "__navi_repl__", "__builtins__": builtins}

    def run(self, code: str) -> str:
        """Execute code; return printed output plus the value of a trailing expression."""
        self._namespace["navi"] = self._engine_provider()
        linecache.cache[_FILENAME] = (len(code), None, code.splitlines(keepends=True), _FILENAME)
        try:
            tree = ast.parse(code, filename=_FILENAME, mode="exec")
        except SyntaxError as e:
            return "".join(traceback.format_exception_only(type(e), e)).rstrip()

        last_expr: ast.Expression | None = None
        last_statement = tree.body[-1] if tree.body else None
        if isinstance(last_statement, ast.Expr):
            tree.body.pop()
            last_expr = ast.Expression(body=last_statement.value)

        captured = io.StringIO()
        value_text = ""
        error_text = ""
        try:
            with redirect_stdout(captured), redirect_stderr(captured):
                if tree.body:
                    exec(compile(tree, _FILENAME, "exec"), self._namespace)
                if last_expr is not None:
                    value = eval(compile(last_expr, _FILENAME, "eval"), self._namespace)
                    if value is not None:
                        self._namespace["_"] = value
                        value_text = render_value(value)
        except SystemExit:
            error_text = "SystemExit is not allowed in the REPL (it would stop navi-code)."
        except Exception as e:
            error_text = _format_error(e)

        parts = [p for p in (captured.getvalue().rstrip(), value_text, error_text) if p]
        return "\n".join(parts) if parts else "(no output)"


def render_value(value: Any) -> str:
    """Readable text for a REPL result (strings are shown as-is, symbols compactly)."""
    if isinstance(value, str):
        return value
    if isinstance(value, Symbol):
        return repr(value)
    if isinstance(value, list | tuple) and value and all(isinstance(v, Symbol) for v in value):
        return "\n".join(repr(v) for v in value)
    return pprint.pformat(value, width=120, sort_dicts=False)


def _format_error(error: BaseException) -> str:
    """Traceback limited to frames of the agent's own code (navi-code internals are hidden)."""
    tb = traceback.TracebackException.from_exception(error)
    user_frames = [f for f in tb.stack if f.filename == _FILENAME]
    lines = ["Traceback (most recent call last):"]
    for frame in user_frames:
        lines.append(f"  line {frame.lineno}")
        if frame.line:
            lines.append(f"    {frame.line}")
    lines.extend(line.rstrip() for line in tb.format_exception_only())
    return "\n".join(lines)
