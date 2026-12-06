"""Name path patterns: how the agent names a symbol.

* ``authenticate``             any symbol named ``authenticate``, at any depth
* ``UserService/authenticate`` ``authenticate`` directly inside something named ``UserService``
* ``/UserService``             absolute: only a top-level ``UserService``
* ``Point/area[1]``            the second match (0-based) when several symbols share a name path
  (overloads, several ``impl`` blocks, ...)
* with ``substring=True`` the *last* part may match partially (case-insensitive): ``User`` finds
  ``UserService`` and ``get_user``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from navi_code.symbols.model import Symbol

_INDEX_SUFFIX = re.compile(r"^(.*)\[(\d+)\]$")


@dataclass(frozen=True)
class NamePathPattern:
    parts: tuple[str, ...]
    absolute: bool
    index: int | None = None

    @classmethod
    def parse(cls, pattern: str) -> NamePathPattern:
        text = pattern.strip()
        index = None
        m = _INDEX_SUFFIX.match(text)
        if m is not None:
            text, index = m.group(1).strip(), int(m.group(2))
        absolute = text.startswith("/")
        parts = tuple(p.strip() for p in text.strip("/").split("/"))
        if not parts or any(not p for p in parts):
            raise ValueError(
                f"Invalid name path '{pattern}'. Use a name like 'login', 'UserService/login' or '/UserService'."
            )
        return cls(parts=parts, absolute=absolute, index=index)

    @property
    def last(self) -> str:
        return self.parts[-1]

    def matches(self, symbol: Symbol, substring: bool = False) -> bool:
        path = symbol.name_path_parts
        if len(path) < len(self.parts) or (self.absolute and len(path) != len(self.parts)):
            return False
        tail = path[len(path) - len(self.parts) :]
        if tail[:-1] != self.parts[:-1]:
            return False
        if substring:
            return self.last.lower() in tail[-1].lower()
        return tail[-1] == self.last

    def select(self, matches: list[Symbol]) -> list[Symbol]:
        """Apply the ``[n]`` index (if any) to a list of matches."""
        if self.index is None:
            return matches
        return [matches[self.index]] if self.index < len(matches) else []

    def __str__(self) -> str:
        text = ("/" if self.absolute else "") + "/".join(self.parts)
        return text if self.index is None else f"{text}[{self.index}]"
