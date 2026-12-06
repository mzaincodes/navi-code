"""Command line: ``navi-code serve | init | index | doctor``."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from navi_code import __version__
from navi_code.config import write_template
from navi_code.errors import NaviError


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="navi-code",
        description="navi-code: an MCP server that gives AI coding agents IDE-like, token-efficient code tools.",
    )
    parser.add_argument("--version", action="version", version=f"navi-code {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="Run the MCP server (this is what your AI client starts).")
    serve.add_argument(
        "--project",
        default=None,
        help="Project folder. If omitted (or missing), navi-code starts without one and the agent opens one "
        "with the activate_project tool.",
    )
    serve.add_argument(
        "--context",
        choices=["agent", "claude-code", "ide"],
        default="agent",
        help="'claude-code'/'ide' hide tools the client already has (file reading, grep, shell). Default: agent.",
    )
    serve.add_argument(
        "--interface",
        choices=["tools", "repl", "both"],
        default="tools",
        help="'tools' = one tool per operation, 'repl' = one Python tool, 'both'. Default: tools.",
    )
    serve.add_argument("--transport", choices=["stdio", "http", "sse"], default="stdio", help="Default: stdio.")
    serve.add_argument("--host", default="127.0.0.1", help="Host for http/sse (default: 127.0.0.1).")
    serve.add_argument("--port", type=int, default=8765, help="Port for http/sse (default: 8765).")
    serve.add_argument("--log-level", default="WARNING", help="DEBUG, INFO, WARNING or ERROR (logs go to stderr).")

    init = sub.add_parser("init", help="Create .navi-code/project.toml in a project.")
    init.add_argument("project", nargs="?", default=".", help="Project folder (default: current folder).")
    init.add_argument("--force", action="store_true", help="Overwrite an existing config.")
    init.add_argument("--index", action="store_true", help="Also build the symbol index.")

    index = sub.add_parser("index", help="Parse the whole project now so the first questions are instant.")
    index.add_argument("project", nargs="?", default=".", help="Project folder (default: current folder).")

    doctor = sub.add_parser("doctor", help="Show detected languages and which language servers are installed.")
    doctor.add_argument("project", nargs="?", default=".", help="Project folder (default: current folder).")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    level = getattr(args, "log_level", "WARNING").upper()
    logging.basicConfig(
        stream=sys.stderr,  # stdout belongs to the MCP protocol
        level=getattr(logging, level, logging.WARNING),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        if args.command == "serve":
            return _serve(args)
        if args.command == "init":
            return _init(args)
        if args.command == "index":
            return _index(Path(args.project))
        if args.command == "doctor":
            return _doctor(Path(args.project))
    except NaviError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 2


def _serve(args: argparse.Namespace) -> int:
    from navi_code.server import create_server

    mcp = create_server(args.project, context=args.context, interface=args.interface)
    try:
        if args.transport == "stdio":
            mcp.run(transport="stdio", show_banner=False)
        else:
            mcp.run(transport=args.transport, host=args.host, port=args.port, show_banner=False)
    except KeyboardInterrupt:
        pass
    finally:
        mcp.navi_state.close()  # type: ignore[attr-defined]
    return 0


def _init(args: argparse.Namespace) -> int:
    root = Path(args.project).expanduser().resolve()
    if not root.is_dir():
        print(f"error: {root} is not a folder", file=sys.stderr)
        return 1
    path = write_template(root, overwrite=args.force)
    (root / ".navi-code" / ".gitignore").write_text("cache/\n", encoding="utf-8")
    print(f"Created {path}")
    if args.index:
        return _index(root)
    return 0


def _index(project: Path) -> int:
    from navi_code.engine import NaviEngine

    engine = NaviEngine(project)
    try:
        print(f"Indexing {engine.root} ...", file=sys.stderr)
        stats = engine.index.build(
            progress=lambda n, rel: print(f"  {n} files ...", file=sys.stderr) if n % 500 == 0 else None
        )
    finally:
        engine.close()
    print(
        f"Done: {stats.files} source files, {stats.symbols} symbols "
        f"({stats.parsed} parsed now, {stats.files - stats.parsed - stats.skipped_large} from cache, "
        f"{stats.skipped_large} too large)."
    )
    return 0


def _doctor(project: Path) -> int:
    from navi_code.engine import NaviEngine

    engine = NaviEngine(project)
    try:
        detected = engine.detected_languages()
        print(f"navi-code {__version__}")
        print(f"Project:   {engine.name} ({engine.root})")
        print("Languages: " + (", ".join(f"{k} ({v} files)" for k, v in detected.items()) or "no supported files"))
        print("Language servers (optional; give exact references and safe renames):")
        for lang, status in engine.lsp.status(list(detected) or engine.index.languages).items():
            print(f"  {lang:<11} {status}")
        print(f"Memories:  {', '.join(engine.memory.list()) or 'none'}")
    finally:
        engine.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
