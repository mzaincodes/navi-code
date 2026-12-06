"""Language Server Protocol support (exact references and renames)."""

from navi_code.lsp.client import LspClient
from navi_code.lsp.manager import Location, LspManager

__all__ = ["Location", "LspClient", "LspManager"]
