"""Exception types.

Every error that should be shown to the AI agent is a :class:`NaviError`. Its message is written so the
agent knows what went wrong *and* what to try next. The MCP layer turns these into tool errors.
"""


class NaviError(Exception):
    """Base class for all expected, user-facing navi-code errors."""


class ConfigError(NaviError):
    """The project configuration file is invalid."""


class PathError(NaviError):
    """A path is invalid, outside the project, ignored or missing."""


class SymbolNotFoundError(NaviError):
    """No symbol matched the given name path."""


class AmbiguousSymbolError(NaviError):
    """More than one symbol matched where exactly one was required."""


class EditError(NaviError):
    """A code edit could not be applied."""


class LspError(NaviError):
    """A language server failed or returned an error."""


class MemoryStoreError(NaviError):
    """A memory (project note) operation failed."""
