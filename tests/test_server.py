"""End-to-end tests: a real MCP client talks to the navi-code FastMCP server (in memory)."""

import asyncio
from pathlib import Path

import pytest
from fastmcp import Client

from navi_code.server import create_server, enabled_tools


@pytest.fixture
def server(sample_root: Path):
    (sample_root / ".navi-code").mkdir(exist_ok=True)
    (sample_root / ".navi-code" / "project.toml").write_text("[lsp]\nenabled = false\n")
    servers = []

    def make(context: str = "agent", interface: str = "tools"):
        mcp = create_server(sample_root, context=context, interface=interface)
        servers.append(mcp)
        return mcp

    yield make
    for mcp in servers:
        mcp.navi_state.close()


async def call(mcp, name: str, **arguments) -> str:
    async with Client(mcp) as client:
        result = await client.call_tool(name, arguments, raise_on_error=False)
        text = result.content[0].text
        return f"ERROR: {text}" if result.is_error else text


async def test_tool_sets_per_context_and_interface(server) -> None:
    async with Client(server("agent")) as client:
        names = {t.name for t in await client.list_tools()}
    assert names == set(enabled_tools("agent", "tools"))
    assert {"read_file", "execute_shell_command", "activate_project", "find_symbol"} <= names
    assert "navi_repl" not in names

    async with Client(server("claude-code")) as client:
        names = {t.name for t in await client.list_tools()}
    assert {"find_symbol", "write_memory", "activate_project"} <= names
    assert not names & {"read_file", "search_for_pattern", "execute_shell_command"}

    async with Client(server("claude-code", "repl")) as client:
        names = {t.name for t in await client.list_tools()}
    assert names == {"initial_instructions", "activate_project", "navi_repl"}

    with pytest.raises(ValueError):
        enabled_tools("nope", "tools")


async def test_instructions_and_annotations(server) -> None:
    async with Client(server()) as client:
        assert "SYMBOL level" in (client.instructions or "")
        assert "Active project: sample" in (client.instructions or "")
        tools = {t.name: t for t in await client.list_tools()}
    assert tools["find_symbol"].annotations.read_only_hint is True
    assert tools["replace_symbol_body"].annotations.read_only_hint is False
    assert tools["replace_symbol_body"].annotations.destructive_hint is True
    assert "name_path_pattern" in tools["find_symbol"].input_schema["properties"]


async def test_overview_and_find_symbol(server) -> None:
    mcp = server()
    overview = await call(mcp, "get_symbols_overview", relative_path="app/models.py")
    assert overview.splitlines() == [
        "app/models.py",
        "  Constant MAX_USERS  L3",
        "  Class User  L6-15",
        "    Field role  L9",
        "    Method __init__(self, name: str) -> None  L11-12",
        '    Method greet(self, greeting: str = "Hello") -> str  L14-15',
        "  Class Admin(User)  L18-23",
        "    Field role  L19",
        "    Method is_admin(self) -> bool  L21-23",
    ]
    found = await call(mcp, "find_symbol", name_path_pattern="UserService/add", include_body=True)
    assert found.splitlines()[:3] == [
        "Found 1 symbol(s):",
        "app/services.py  Method UserService/add(self, name: str) -> User  L8-11",
        "```",
    ]
    assert "        user = User(name)" in found


async def test_references_tool(server) -> None:
    text = await call(server(), "find_referencing_symbols", name_path="createClient", relative_path="web/client.ts")
    assert text.splitlines() == [
        "2 reference(s) to Function createClient (web/client.ts:15), found by tree-sitter.",
        "Note: Name-based match (approximate): unrelated symbols with the same name may be included.",
        "web/main.ts",
        '  L1 in (file level): import { createClient } from "./client";',
        "  L3 in client: const client = createClient();",
    ]


async def test_edit_tools_round_trip(server, sample_root: Path) -> None:
    mcp = server()
    result = await call(
        mcp,
        "insert_after_symbol",
        name_path="make_service",
        relative_path="app/services.py",
        body="\n\ndef reset() -> None:\n    pass\n",
    )
    assert result == "Inserted content after 'make_service' in app/services.py."
    assert "def reset() -> None:" in (sample_root / "app" / "services.py").read_text()
    found = await call(mcp, "find_symbol", name_path_pattern="reset")
    assert "Function reset() -> None" in found


async def test_errors_are_reported_as_tool_errors(server) -> None:
    mcp = server()
    text = await call(mcp, "find_referencing_symbols", name_path="Nope", relative_path="app")
    assert text.startswith("ERROR: No symbol 'Nope'")
    text = await call(mcp, "read_file", relative_path="../../etc/passwd")
    assert text.startswith("ERROR: Path '../../etc/passwd' is outside the project")
    text = await call(mcp, "find_symbol", name_path_pattern="User", include_kinds=["Widget"])
    assert text.startswith("ERROR: Unknown symbol kind 'Widget'")


async def test_answer_size_limit(server) -> None:
    text = await call(server(), "get_symbols_overview", relative_path="", max_answer_chars=50)
    assert text.startswith("The answer is too long")


async def test_memory_and_onboarding_tools(server) -> None:
    mcp = server()
    assert "no memories yet" in await call(mcp, "onboarding")
    assert await call(mcp, "write_memory", memory_name="project_overview", content="# Sample") == (
        "Memory 'project_overview' saved."
    )
    assert await call(mcp, "list_memories") == "project_overview"
    assert await call(mcp, "read_memory", memory_name="project_overview") == "# Sample\n"
    assert "already done" in await call(mcp, "onboarding")


async def test_basic_tools(server) -> None:
    mcp = server()
    assert await call(mcp, "list_dir", relative_path=".") == "app/\nweb/\nREADME.md"
    assert await call(mcp, "find_file", file_mask="*.ts") == "web/client.ts\nweb/main.ts"
    assert await call(mcp, "read_file", relative_path="README.md", start_line=1, end_line=1) == "# Sample\n"
    search = await call(mcp, "search_for_pattern", pattern="API_URL", paths_include_glob="*.ts")
    assert search.splitlines()[0] == "web/client.ts"
    shell = await call(mcp, "execute_shell_command", command="echo navi")
    assert "navi" in shell and "exit code 0" in shell
    config = await call(mcp, "get_current_config")
    assert "Context: agent" in config and "python: disabled" in config


async def test_repl_tool(server) -> None:
    mcp = server("agent", "both")
    code = 'svc = navi.find_symbol("UserService")[0]\n[c.name for c in svc.children]'
    assert await call(mcp, "navi_repl", code=code) == "['__init__', 'add', 'greet_all']"


async def test_activate_project(server, tmp_path: Path) -> None:
    other = tmp_path / "other"
    other.mkdir()
    (other / "lib.py").write_text("def helper():\n    return 1\n")
    mcp = server()
    text = await call(mcp, "activate_project", project_path=str(other))
    assert "Active project: other" in text
    assert "Function helper()" in await call(mcp, "find_symbol", name_path_pattern="helper")


async def test_concurrent_calls_are_safe(server) -> None:
    mcp = server()
    async with Client(mcp) as client:
        results = await asyncio.gather(
            *[client.call_tool("find_symbol", {"name_path_pattern": "User"}) for _ in range(10)],
            *[client.call_tool("get_symbols_overview", {"relative_path": "web"}) for _ in range(10)],
        )
    assert all(not r.is_error for r in results)
    assert len({r.content[0].text for r in results[:10]}) == 1


async def test_starts_without_project_and_guides_the_agent(tmp_path: Path) -> None:
    mcp = create_server(None)
    try:
        async with Client(mcp) as client:
            assert "No project is active" in (client.instructions or "")
            result = await client.call_tool("find_symbol", {"name_path_pattern": "x"}, raise_on_error=False)
            assert result.is_error and "call activate_project" in result.content[0].text
            config = await client.call_tool("get_current_config", {})
            assert "No project is active" in config.content[0].text
    finally:
        mcp.navi_state.close()


async def test_missing_project_folder_does_not_stop_the_server(sample_root: Path) -> None:
    mcp = create_server("/path/to/your/project")  # the exact mistake from a real config file
    try:
        async with Client(mcp) as client:
            assert "Project folder does not exist: /path/to/your/project" in (client.instructions or "")
            relative = await client.call_tool("activate_project", {"project_path": "sample"}, raise_on_error=False)
            assert relative.is_error and "not an absolute path" in relative.content[0].text
            activated = await client.call_tool("activate_project", {"project_path": str(sample_root)})
            assert "Active project: sample" in activated.content[0].text
            found = await client.call_tool("find_symbol", {"name_path_pattern": "UserService"})
            assert "Class UserService" in found.content[0].text
            instructions = await client.call_tool("initial_instructions", {})
            assert "does not exist" not in instructions.content[0].text
    finally:
        mcp.navi_state.close()
