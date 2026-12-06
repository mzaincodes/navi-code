"""The MCP server (built with FastMCP): exposes the engine as tools.

Contexts choose which tools are shown, so the agent is not given tools its client already has:

* ``agent``       every tool (for clients with no file/shell tools of their own)
* ``claude-code`` / ``ide``  semantic + memory tools only (the client already reads, greps and runs shell)

Interfaces choose the style:

* ``tools`` one MCP tool per operation (works with every client)
* ``repl``  a single ``navi_repl`` tool that runs Python against the engine (most token-efficient)
* ``both``  everything
"""

import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field

from navi_code import __version__
from navi_code.engine import NaviEngine
from navi_code.errors import NaviError
from navi_code.instructions import REPL_MANUAL, TOOLS_MANUAL
from navi_code.output import format_overview, format_references, format_search, format_symbols, limit
from navi_code.repl import NaviRepl

log = logging.getLogger(__name__)

CONTEXTS = ("agent", "claude-code", "ide")
INTERFACES = ("tools", "repl", "both")

SEMANTIC_TOOLS = (
    "get_symbols_overview",
    "find_symbol",
    "find_referencing_symbols",
    "replace_symbol_body",
    "insert_after_symbol",
    "insert_before_symbol",
    "rename_symbol",
)
MEMORY_TOOLS = ("write_memory", "read_memory", "list_memories", "delete_memory")
WORKFLOW_TOOLS = ("initial_instructions", "onboarding", "get_current_config")
BASIC_TOOLS = (
    "search_for_pattern",
    "read_file",
    "list_dir",
    "find_file",
    "replace_content",
    "create_text_file",
    "execute_shell_command",
)
PROJECT_TOOLS = ("activate_project",)
REPL_TOOLS = ("navi_repl",)


def enabled_tools(context: str, interface: str) -> list[str]:
    """Names of the tools exposed for a context and interface."""
    if context not in CONTEXTS:
        raise ValueError(f"Unknown context '{context}'. Choose one of: {', '.join(CONTEXTS)}")
    if interface not in INTERFACES:
        raise ValueError(f"Unknown interface '{interface}'. Choose one of: {', '.join(INTERFACES)}")
    # activate_project is always offered: it is how the agent opens a project when navi-code was
    # started without one (or with a folder that does not exist).
    names: list[str] = ["initial_instructions", *PROJECT_TOOLS]
    if interface in ("tools", "both"):
        names = [*SEMANTIC_TOOLS, *MEMORY_TOOLS, *WORKFLOW_TOOLS, *PROJECT_TOOLS]
        if context == "agent":
            names += list(BASIC_TOOLS)
    if interface in ("repl", "both"):
        names += list(REPL_TOOLS)
    return names


# --------------------------------------------------------------- parameter types

RelPath = Annotated[str, Field(description="Path relative to the project root. '' or '.' means the whole project.")]
FilePath = Annotated[str, Field(description="File path relative to the project root.")]
NamePath = Annotated[
    str,
    Field(
        description=(
            "Symbol name path: 'login' (any symbol named login), 'UserService/login' (member of a class), "
            "'/UserService' (top level only), or 'Name[1]' to pick one of several equal matches."
        )
    ),
]
SymbolFile = Annotated[
    str, Field(description="File (or folder) that contains the symbol, relative to the project root.")
]
MaxChars = Annotated[int, Field(description="Maximum answer length in characters; -1 uses the project default.")]


DEFAULT_MAX_ANSWER_CHARS = 40_000


class ServerState:
    """The active engine plus everything needed to call it safely from concurrent tool calls.

    ``engine`` is None while no project is active (navi-code was started without ``--project``, or the
    folder could not be opened). The server still runs; the agent is told to call ``activate_project``.
    """

    def __init__(self, engine: NaviEngine | None, context: str, interface: str, startup_problem: str = "") -> None:
        self.engine = engine
        self.context = context
        self.interface = interface
        self.startup_problem = startup_problem
        self.tools = enabled_tools(context, interface)
        self.lock = threading.RLock()
        self.repl = NaviRepl(self.require_engine)

    def require_engine(self) -> NaviEngine:
        """The active engine, or an error that tells the agent how to activate a project."""
        if self.engine is None:
            raise NaviError(self.no_project_message())
        return self.engine

    def no_project_message(self) -> str:
        problem = f"{self.startup_problem} " if self.startup_problem else ""
        return (
            f"{problem}No project is active. Ask the user which project folder to work on, then call "
            "activate_project with its absolute path (e.g. /Users/name/projects/my-app)."
        )

    @contextmanager
    def session(self) -> Iterator[NaviEngine]:
        """A tool call that needs the active project."""
        with self.guard():
            yield self.require_engine()

    @contextmanager
    def guard(self) -> Iterator[None]:
        """Serialize tool calls and turn errors into clear MCP tool errors."""
        with self.lock:
            try:
                yield
            except ToolError:
                raise
            except NaviError as e:
                raise ToolError(str(e)) from e
            except ValueError as e:
                raise ToolError(str(e)) from e
            except Exception as e:
                log.exception("Unexpected error in tool call")
                raise ToolError(f"Internal navi-code error ({type(e).__name__}): {e}") from e

    def max_chars(self, requested: int) -> int:
        if requested > 0:
            return requested
        return self.engine.project.config.max_answer_chars if self.engine else DEFAULT_MAX_ANSWER_CHARS

    def close(self) -> None:
        with self.lock:
            if self.engine is not None:
                self.engine.close()

    def instructions(self) -> str:
        manual = REPL_MANUAL if self.interface == "repl" else TOOLS_MANUAL
        status = project_summary(self.engine) if self.engine is not None else self.no_project_message()
        return f"{manual}\n{status}"


def project_summary(engine: NaviEngine) -> str:
    """A short description of the active project for the agent."""
    config = engine.project.config
    memories = engine.memory.list()
    lines = [
        f"Active project: {config.name} ({engine.root})",
        f"Languages: {', '.join(engine.index.languages) if config.languages else 'all supported (auto-detected)'}",
        "Memories: " + (", ".join(memories) if memories else "none yet (call onboarding first)"),
    ]
    if config.read_only:
        lines.append("The project is READ-ONLY: do not try to edit files.")
    if config.initial_prompt.strip():
        lines.append(f"Project notes: {config.initial_prompt.strip()}")
    return "\n".join(lines)


def create_server(project: str | Path | None = None, context: str = "agent", interface: str = "tools") -> FastMCP:
    """Build the FastMCP server.

    A missing or invalid project never stops the server: it starts without an active project, logs the
    reason (visible in the MCP client's log) and lets the agent call ``activate_project``.
    """
    engine: NaviEngine | None = None
    problem = ""
    if project is not None:
        try:
            engine = NaviEngine(project)
        except NaviError as e:
            problem = str(e)
            log.warning("Starting without an active project: %s", e)
    state = ServerState(engine, context, interface, startup_problem=problem)
    mcp = FastMCP(name="navi-code", instructions=state.instructions(), version=__version__)
    mcp.navi_state = state  # type: ignore[attr-defined]  # used by the CLI (shutdown) and tests
    _register_tools(mcp, state)
    return mcp


def _register_tools(mcp: FastMCP, state: ServerState) -> None:
    def tool(name: str, *, read_only: bool, destructive: bool = False) -> Any:
        """Register a tool only if the current context/interface enables it."""

        def decorator(fn: Any) -> Any:
            if name in state.tools:
                annotations = {"readOnlyHint": read_only, "openWorldHint": False}
                if not read_only:
                    annotations["destructiveHint"] = destructive
                mcp.tool(name=name, annotations=annotations)(fn)
            return fn

        return decorator

    # ------------------------------------------------------------ retrieval

    @tool("get_symbols_overview", read_only=True)
    def get_symbols_overview(
        relative_path: RelPath,
        depth: Annotated[int, Field(description="0 = top-level symbols only, 1 = also their members, ...")] = 1,
        max_answer_chars: MaxChars = -1,
    ) -> str:
        """Outline of a source file or folder: symbols with kind, signature and line range.
        Use this first to understand a file instead of reading it."""
        with state.session() as engine:
            text = format_overview(engine.overview(relative_path), max(depth, 0))
            return limit(text, state.max_chars(max_answer_chars))

    @tool("find_symbol", read_only=True)
    def find_symbol(
        name_path_pattern: NamePath,
        relative_path: Annotated[
            str, Field(description="Only search in this file or folder ('' = whole project).")
        ] = "",
        depth: Annotated[
            int, Field(description="Also list members down to this depth (e.g. 1 = methods of a class).")
        ] = 0,
        include_body: Annotated[bool, Field(description="Include the source code of each match.")] = False,
        include_kinds: Annotated[
            list[str] | None, Field(description="Only these kinds, e.g. ['Class', 'Method', 'Function'].")
        ] = None,
        exclude_kinds: Annotated[list[str] | None, Field(description="Skip these kinds.")] = None,
        substring_matching: Annotated[
            bool,
            Field(
                description="Let the last name part match partially, case-insensitive ('auth' finds 'authenticate')."
            ),
        ] = False,
        max_answer_chars: MaxChars = -1,
    ) -> str:
        """Find classes, functions, methods, fields... by name anywhere in the project.
        Ask for include_body=true only for the symbols whose code you need."""
        with state.session() as engine:
            symbols = engine.find_symbol(
                name_path_pattern,
                relative_path,
                kinds=include_kinds,
                exclude_kinds=exclude_kinds,
                substring=substring_matching,
            )
            text = format_symbols(symbols, max(depth, 0), engine.body if include_body else None)
            return limit(text, state.max_chars(max_answer_chars))

    @tool("find_referencing_symbols", read_only=True)
    def find_referencing_symbols(
        name_path: NamePath,
        relative_path: SymbolFile,
        max_answer_chars: MaxChars = -1,
    ) -> str:
        """Find where a symbol is used: each reference with its line and the function/class containing it."""
        with state.session() as engine:
            return limit(
                format_references(engine.references(name_path, relative_path)), state.max_chars(max_answer_chars)
            )

    # -------------------------------------------------------------- editing

    @tool("replace_symbol_body", read_only=False, destructive=True)
    def replace_symbol_body(
        name_path: NamePath,
        relative_path: SymbolFile,
        body: Annotated[
            str,
            Field(
                description=(
                    "The complete new definition: signature and body (and decorators, if the symbol has any), "
                    "exactly as find_symbol(include_body=true) shows it."
                )
            ),
        ],
    ) -> str:
        """Replace the whole definition of a symbol (function, method, class, ...) with new code."""
        with state.session() as engine:
            return engine.replace_symbol_body(name_path, relative_path, body).render()

    @tool("insert_after_symbol", read_only=False)
    def insert_after_symbol(
        name_path: NamePath,
        relative_path: SymbolFile,
        body: Annotated[
            str, Field(description="Code to insert, with its full indentation. Include blank lines you want.")
        ],
    ) -> str:
        """Insert code on the lines right after a symbol's definition (e.g. a new method after another one)."""
        with state.session() as engine:
            return engine.insert_after_symbol(name_path, relative_path, body).render()

    @tool("insert_before_symbol", read_only=False)
    def insert_before_symbol(
        name_path: NamePath,
        relative_path: SymbolFile,
        body: Annotated[
            str, Field(description="Code to insert, with its full indentation. Include blank lines you want.")
        ],
    ) -> str:
        """Insert code on the lines right before a symbol's definition (e.g. an import before the first symbol)."""
        with state.session() as engine:
            return engine.insert_before_symbol(name_path, relative_path, body).render()

    @tool("rename_symbol", read_only=False, destructive=True)
    def rename_symbol(
        name_path: NamePath,
        relative_path: SymbolFile,
        new_name: Annotated[str, Field(description="The new name.")],
        allow_syntactic: Annotated[
            bool,
            Field(
                description=(
                    "If no language server is available, rename every identifier with this exact name in files of "
                    "the same language (may hit unrelated symbols with the same name)."
                )
            ),
        ] = False,
    ) -> str:
        """Rename a symbol and every reference to it across the project (uses the language server)."""
        with state.session() as engine:
            return engine.rename_symbol(name_path, relative_path, new_name, allow_syntactic).render()

    # --------------------------------------------------------------- memory

    @tool("write_memory", read_only=False)
    def write_memory(
        memory_name: Annotated[str, Field(description="Name, e.g. 'project_overview' or 'modules/auth'.")],
        content: Annotated[str, Field(description="Markdown content (short, dense, factual).")],
    ) -> str:
        """Save a project note for future chats (creates or replaces it)."""
        with state.session() as engine:
            return f"Memory '{engine.memory.write(memory_name, content)}' saved."

    @tool("read_memory", read_only=True)
    def read_memory(memory_name: Annotated[str, Field(description="Memory name from list_memories.")]) -> str:
        """Read a project note. Only read memories relevant to the current task."""
        with state.session() as engine:
            return engine.memory.read(memory_name)

    @tool("list_memories", read_only=True)
    def list_memories(
        topic: Annotated[str, Field(description="Only memories under this topic ('' = all).")] = "",
    ) -> str:
        """List the names of the project notes."""
        with state.session() as engine:
            names = engine.memory.list(topic)
            return "\n".join(names) if names else "No memories yet."

    @tool("delete_memory", read_only=False, destructive=True)
    def delete_memory(memory_name: Annotated[str, Field(description="Memory to delete.")]) -> str:
        """Delete a project note (only when the user asks for it or it is clearly wrong)."""
        with state.session() as engine:
            engine.memory.delete(memory_name)
            return f"Memory '{memory_name}' deleted."

    # ------------------------------------------------------------- workflow

    @tool("initial_instructions", read_only=True)
    def initial_instructions() -> str:
        """The navi-code manual and the active project's summary. Call this first if you have not seen them."""
        with state.guard():
            return state.instructions()

    @tool("onboarding", read_only=True)
    def onboarding() -> str:
        """Check whether the project was onboarded; if not, get the steps to learn it and save memories."""
        with state.session() as engine:
            return engine.onboarding()

    @tool("get_current_config", read_only=True)
    def get_current_config() -> str:
        """Active project, languages, language-server status, context and available tools."""
        with state.guard():
            engine = state.engine
            if engine is None:
                return "\n".join(
                    [
                        f"navi-code {__version__}",
                        state.no_project_message(),
                        f"Context: {state.context}   Interface: {state.interface}",
                        "Tools: " + ", ".join(state.tools),
                    ]
                )
            detected = engine.detected_languages()
            lsp = engine.lsp.status(list(detected) or engine.index.languages)
            lines = [
                f"navi-code {__version__}",
                project_summary(engine),
                f"Context: {state.context}   Interface: {state.interface}",
                "Source files: " + (", ".join(f"{k} {v}" for k, v in detected.items()) or "none found"),
                "Language servers:",
                *(f"  {lang}: {status}" for lang, status in lsp.items()),
                "Tools: " + ", ".join(state.tools),
            ]
            return "\n".join(lines)

    @tool("activate_project", read_only=False)
    def activate_project(
        project_path: Annotated[str, Field(description="Absolute path of the project folder to work on.")],
    ) -> str:
        """Open a project folder (or switch to another one). Use the folder's absolute path."""
        with state.guard():
            path = Path(project_path.strip()).expanduser()
            if not path.is_absolute():
                raise NaviError(
                    f"'{project_path}' is not an absolute path. Give the full path, e.g. /Users/name/my-app."
                )
            new_engine = NaviEngine(path)
            if state.engine is not None:
                state.engine.close()
            state.engine = new_engine
            state.startup_problem = ""
            state.repl.reset()
            return f"Project activated.\n{project_summary(new_engine)}\n\n{new_engine.onboarding()}"

    # ---------------------------------------------------------------- basic

    @tool("search_for_pattern", read_only=True)
    def search_for_pattern(
        pattern: Annotated[str, Field(description="Python regular expression.")],
        relative_path: Annotated[
            str, Field(description="Only search in this file or folder ('' = whole project).")
        ] = "",
        paths_include_glob: Annotated[str, Field(description="Only files matching this glob, e.g. '*.py'.")] = "",
        paths_exclude_glob: Annotated[str, Field(description="Skip files matching this glob.")] = "",
        context_lines_before: Annotated[int, Field(description="Lines of context before each match.")] = 0,
        context_lines_after: Annotated[int, Field(description="Lines of context after each match.")] = 0,
        multiline: Annotated[bool, Field(description="Match across lines ('.' also matches line breaks).")] = False,
        ignore_case: bool = False,
        max_matches: Annotated[int, Field(description="Stop after this many matches.")] = 200,
        max_answer_chars: MaxChars = -1,
    ) -> str:
        """Regex search in project files, for text that is not a symbol (strings, comments, config keys).
        For code symbols prefer find_symbol."""
        with state.session() as engine:
            matches, truncated = engine.search(
                pattern,
                relative_path,
                include_glob=paths_include_glob,
                exclude_glob=paths_exclude_glob,
                context_before=max(context_lines_before, 0),
                context_after=max(context_lines_after, 0),
                multiline=multiline,
                ignore_case=ignore_case,
                max_matches=max(max_matches, 1),
            )
            return limit(format_search(matches, truncated), state.max_chars(max_answer_chars))

    @tool("read_file", read_only=True)
    def read_file(
        relative_path: FilePath,
        start_line: Annotated[int | None, Field(description="First line to read (1-based).")] = None,
        end_line: Annotated[int | None, Field(description="Last line to read (1-based, inclusive).")] = None,
        max_answer_chars: MaxChars = -1,
    ) -> str:
        """Read a file or a range of its lines. Prefer symbol tools for code."""
        with state.session() as engine:
            return limit(engine.read(relative_path, start_line, end_line), state.max_chars(max_answer_chars))

    @tool("list_dir", read_only=True)
    def list_dir(
        relative_path: RelPath = ".",
        recursive: bool = False,
        max_answer_chars: MaxChars = -1,
    ) -> str:
        """List folders and files (ignored ones such as node_modules are skipped)."""
        with state.session() as engine:
            dirs, files = engine.list_dir(relative_path, recursive)
            text = "\n".join([*(f"{d}/" for d in dirs), *files]) or "(empty)"
            return limit(text, state.max_chars(max_answer_chars))

    @tool("find_file", read_only=True)
    def find_file(
        file_mask: Annotated[str, Field(description="Glob for the file name or path, e.g. '*.py' or 'test_*'.")],
        relative_path: RelPath = "",
        max_answer_chars: MaxChars = -1,
    ) -> str:
        """Find files by name pattern."""
        with state.session() as engine:
            files = engine.find_files(file_mask, relative_path)
            return limit("\n".join(files) if files else "No files found.", state.max_chars(max_answer_chars))

    @tool("replace_content", read_only=False, destructive=True)
    def replace_content(
        relative_path: FilePath,
        needle: Annotated[str, Field(description="Exact text to find (or a regex if mode='regex').")],
        repl: Annotated[str, Field(description="Replacement text (regex mode supports \\1 backreferences).")],
        mode: Literal["literal", "regex"] = "literal",
        allow_multiple_occurrences: Annotated[
            bool, Field(description="Replace every match; otherwise the needle must match exactly once.")
        ] = False,
    ) -> str:
        """Replace text inside a file. Best for small changes within a function."""
        with state.session() as engine:
            return engine.replace_content(
                relative_path, needle, repl, regex=mode == "regex", allow_multiple=allow_multiple_occurrences
            ).render()

    @tool("create_text_file", read_only=False, destructive=True)
    def create_text_file(relative_path: FilePath, content: str) -> str:
        """Create a new file, or overwrite an existing one, with the given content."""
        with state.session() as engine:
            return engine.create_text_file(relative_path, content).render()

    @tool("execute_shell_command", read_only=False, destructive=True)
    def execute_shell_command(
        command: Annotated[str, Field(description="Shell command, e.g. 'pytest -q tests/test_auth.py'.")],
        cwd: Annotated[str, Field(description="Working folder relative to the project root.")] = "",
        timeout_seconds: Annotated[float, Field(description="Stop the command after this many seconds.")] = 120,
        max_answer_chars: MaxChars = -1,
    ) -> str:
        """Run a shell command in the project (tests, builds, linters). Never run destructive commands without
        the user's consent."""
        with state.session() as engine:
            result = engine.run_shell(command, cwd, timeout_seconds)
            return limit(result.render(), state.max_chars(max_answer_chars))

    # ----------------------------------------------------------------- REPL

    @tool("navi_repl", read_only=False, destructive=True)
    def navi_repl(
        code: Annotated[
            str,
            Field(
                description=(
                    "Python code. `navi` is the project engine (navi.help() lists operations). The last "
                    "expression's value and anything printed are returned. Variables persist."
                )
            ),
        ],
        max_answer_chars: MaxChars = -1,
    ) -> str:
        """Run Python against navi-code's code intelligence: chain several lookups in one call and return
        only what you need."""
        with state.session():
            return limit(state.repl.run(code), state.max_chars(max_answer_chars))
