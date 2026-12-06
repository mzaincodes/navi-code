# navi-code

[![CI](https://github.com/mzaincodes/navi-code/actions/workflows/ci.yml/badge.svg)](https://github.com/mzaincodes/navi-code/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**An MCP server that gives AI coding agents IDE-like, token-efficient tools for any codebase.**

Normally an AI agent reads whole files to answer a question about your code. With navi-code it asks
for exactly what it needs: the outline of a file, the code of one function, or every place that calls
a method. It can also edit code by symbol name and keep notes about your project between chats.

- **Languages:** Python, JavaScript, TypeScript (including JSX/TSX), Go, Rust, Java
- **Clients:** Claude Code, Claude Desktop, Cursor, VS Code, Codex, and any other MCP client
- **Engines:** [tree-sitter](https://tree-sitter.github.io) (built in), plus real language servers when installed
- **Built with:** [FastMCP](https://gofastmcp.com)

---

## Contents

- [Why navi-code](#why-navi-code)
- [Install](#install)
- [Connect your AI client](#connect-your-ai-client)
- [Use it in a project](#use-it-in-a-project)
- [Tools](#tools)
- [Configuration](#configuration)
- [How it works](#how-it-works)
- [Limits](#limits)
- [Troubleshooting](#troubleshooting)
- [Development](#development)
- [License](#license)

---

## Why navi-code

An agent pays, in tokens and time, for every line it reads. Here is what it costs to answer
*"what does `get_symbol` do?"*, measured on navi-code's own `engine.py`:

| What the agent reads | Size | Approx. tokens |
|---|---|---|
| The whole file | 20,218 chars | ~5,050 |
| navi-code: outline of the file | 3,464 chars | ~870 (6x smaller) |
| navi-code: only the method it needs | 1,699 chars | ~420 (12x smaller) |

Four things make this work:

1. **Symbol-level answers.** Answers are about classes and functions, not whole files.
2. **Pre-parsed code.** Files are parsed once and cached, so answers are instant.
3. **Compact output.** Results are short indented text, not verbose JSON.
4. **Memories.** What the agent learns is saved as short notes for the next chat.

**What the agent can do:**

- see the outline of a file or folder without reading it
- find any class, function or method by name, anywhere in the project
- see who uses a function, with exact results when a language server is installed
- replace a function, or insert code next to it, by its name
- rename a symbol across the whole project
- keep project notes ("memories") between chats

---

## Install

Requires **Python 3.11+**.

**Option 1: as a tool, with [uv](https://docs.astral.sh/uv/) or [pipx](https://pipx.pypa.io)**

```bash
uv tool install git+https://github.com/mzaincodes/navi-code
# or
pipx install git+https://github.com/mzaincodes/navi-code
```

**Option 2: from source**

```bash
git clone https://github.com/mzaincodes/navi-code.git
cd navi-code
python3 -m venv .venv
.venv/bin/pip install -e .
```

Check it works, and note the full path that `which` prints. You will need it below.

```bash
navi-code --version      # or .venv/bin/navi-code --version
which navi-code          # e.g. /Users/you/.local/bin/navi-code
```

---

## Connect your AI client

In the examples below:

- `/full/path/to/navi-code` is the path printed by `which navi-code`, or `<clone>/.venv/bin/navi-code`.
- `/full/path/to/your/project` is the folder you want to work on.

Always use **full paths**, because desktop apps do not see your shell's `PATH`.

### Claude Code

Run this inside your project folder:

```bash
claude mcp add navi-code -- /full/path/to/navi-code serve --context claude-code --project "$(pwd)"
```

Check it with `claude mcp list`, or with `/mcp` inside Claude Code.

### Claude Desktop

Open **Settings → Developer → Edit Config** and add `mcpServers` *inside* the outer `{ }` of the file:

```json
{
  "mcpServers": {
    "navi-code": {
      "command": "/full/path/to/navi-code",
      "args": ["serve"]
    }
  }
}
```

Quit Claude Desktop fully (**Cmd+Q** on macOS) and open it again. Then tell Claude in a chat:

> activate project /full/path/to/your/project

To open the same project every time, use `"args": ["serve", "--project", "/full/path/to/your/project"]`.

### Cursor

Create `.cursor/mcp.json` in your project with the same JSON as Claude Desktop, but with these `args`:

```json
"args": ["serve", "--context", "ide", "--project", "/full/path/to/your/project"]
```

### VS Code

Create `.vscode/mcp.json` in your project:

```json
{
  "servers": {
    "navi-code": {
      "type": "stdio",
      "command": "/full/path/to/navi-code",
      "args": ["serve", "--context", "ide", "--project", "${workspaceFolder}"]
    }
  }
}
```

### Any client over HTTP

Use this when one server should be shared by several agents:

```bash
navi-code serve --transport http --port 8765 --project /full/path/to/your/project
# then connect the client to http://127.0.0.1:8765/mcp
```

---

## Use it in a project

### 1. Prepare the project (optional, recommended)

```bash
navi-code init   /full/path/to/your/project --index   # creates .navi-code/ and parses all code now
navi-code doctor /full/path/to/your/project           # shows languages found and language servers
```

### 2. Install language servers (optional, for exact results)

navi-code works without them. With them, "who uses this?" and renames become **exact**.

| Language | Install |
|---|---|
| Python | `npm install -g pyright` (or `pip install basedpyright`) |
| JavaScript / TypeScript | `npm install -g typescript-language-server typescript@5` |
| Go | `go install golang.org/x/tools/gopls@latest` |
| Rust | `rustup component add rust-analyzer` |
| Java | install `jdtls` (e.g. `brew install jdtls`) |

Servers installed inside the project (`node_modules/.bin`, `.venv/bin`) are found too.
With TypeScript 7, installing only `typescript` is enough, because it has its own server (`tsc --lsp`).

### 3. Onboard once

In your first chat, say **"Run navi-code onboarding."** The agent explores the project once and saves
memories, such as an overview, useful commands and code style. Start a new chat afterwards.

### 4. Ask normally

- "Give me an overview of `src/auth/`."
- "Show me the `PaymentProcessor.charge` method."
- "Where is `UserService.authenticate` used?"
- "Add a `logout` method right after `login` in `UserService`."
- "Rename `get_usr` to `get_user` everywhere."

The agent picks navi-code's tools by itself.

---

## Tools

| Tool | What it does | `claude-code` / `ide` context |
|---|---|:---:|
| `get_symbols_overview` | Outline of a file or folder | ✓ |
| `find_symbol` | Find symbols by name path, optionally with their code | ✓ |
| `find_referencing_symbols` | Who uses a symbol | ✓ |
| `replace_symbol_body` | Replace a whole function or class | ✓ |
| `insert_after_symbol` / `insert_before_symbol` | Add code next to a symbol | ✓ |
| `rename_symbol` | Rename a symbol everywhere | ✓ |
| `write_memory` / `read_memory` / `list_memories` / `delete_memory` | Project notes | ✓ |
| `initial_instructions` | Manual and project summary | ✓ |
| `onboarding` | Learn a project once | ✓ |
| `get_current_config` | Project, languages, language servers, tools | ✓ |
| `activate_project` | Open a project or switch to another one | ✓ |
| `search_for_pattern` | Regex search, for non-code text | |
| `read_file` / `list_dir` / `find_file` | Basic file access | |
| `replace_content` / `create_text_file` | Plain-text edits | |
| `execute_shell_command` | Run tests or builds | |
| `navi_repl` | Run Python over the engine (`--interface repl` or `both`) | optional |

### Contexts and interfaces

Every tool description costs tokens, so navi-code shows only the tools that help:

- `--context agent` (default) shows all 22 tools. Use it for clients without their own file tools.
- `--context claude-code` or `--context ide` shows 15 tools. It hides reading, grep, shell and
  plain-text edits, because the client already has them.
- `--interface tools` (default) gives one tool per operation, `repl` gives a single Python tool
  (the leanest), and `both` gives both.

### Name paths

Tools point at symbols with **name paths**:

| Name path | Means |
|---|---|
| `login` | any symbol called `login` |
| `UserService/login` | `login` directly inside `UserService` |
| `/UserService` | only a top-level `UserService` |
| `area[1]` | the second of several symbols with the same name |

If a name is not found, navi-code suggests similar names ("did you mean `greet_all`?").

---

## Configuration

### Command line

```text
navi-code serve  [--project DIR] [--context agent|claude-code|ide] [--interface tools|repl|both]
                 [--transport stdio|http|sse] [--host HOST] [--port PORT] [--log-level LEVEL]
navi-code init   [DIR] [--force] [--index]    create .navi-code/project.toml
navi-code index  [DIR]                        parse the whole project now
navi-code doctor [DIR]                        show languages and language servers
```

If `--project` is missing or wrong, the server still starts, and the agent asks you which folder
to open.

### Project settings: `.navi-code/project.toml`

Every key is optional:

```toml
name = "my-project"
languages = []            # empty = every supported language found
ignore = ["generated/"]   # extra paths to skip (.gitignore is always respected)
read_only = false         # true = no tool may change files
encoding = "utf-8"
max_file_size_kb = 2048   # bigger files are not parsed
max_answer_chars = 40000  # size limit of one tool answer
initial_prompt = ""       # notes given to the agent at start

[lsp]
enabled = true
timeout_seconds = 60

[lsp.servers]             # override a language server command
python = ["basedpyright-langserver", "--stdio"]
```

Commit `.navi-code/project.toml` and `.navi-code/memories/`. The cache folder is git-ignored automatically.

---

## How it works

```text
 AI agent (Claude Code, Cursor, ...)
        |  MCP (stdio or http)
        v
 FastMCP server  (server.py)     chooses visible tools, handles errors, limits answer size
        |
        v
 NaviEngine  (engine.py)         one API used by every tool and by the REPL
        |
   +----+--------+-------------+-------------+-------------+--------+
 Project     SymbolIndex    LspManager    CodeEditor    MemoryStore   Repl
 safe paths  tree-sitter    language      edit by       markdown      Python over
 ignores     + disk cache   servers       symbol name   notes         the engine
```

**One question, step by step.** Here is what happens for `find_symbol("UserService/login", include_body=true)`:

1. The tool takes a lock, so two calls never edit at the same time, and asks the engine.
2. The name path becomes a pattern: "`login` directly inside `UserService`".
3. The index checks each source file's cache (same modified time and size). It re-parses only
   changed files, and skips files that don't even contain the text `login`.
4. Each file's symbols form a tree (class → methods), with exact byte positions.
5. The body is cut out of the file by those positions, formatted compactly, checked against the
   size limit, and returned.

**Symbols (tree-sitter).** A small rule table per language (`languages.py`) maps syntax nodes to
symbols. For example, Python `class_definition` is a Class, a TypeScript `const x = () => {}` is a
Function, and a Rust `impl` block is an Impl.

- Local variables are not listed, but module and class variables are.
- A symbol's range includes its decorators and its `export` keyword.
- The walker is a loop, not recursion, so deeply nested code cannot crash it.

**References.**

- **With a language server**, the answer is exact. The server understands types, so it knows which
  `run()` each call goes to. navi-code starts the server on first use, waits until it has finished
  indexing, and converts between byte columns and the protocol's UTF-16 columns, so emoji and
  accents never shift a position.
- **Without a language server**, navi-code finds identifiers with the same name in files of the
  same language, skipping comments and strings. The answer is clearly marked as *approximate*.

**Safe editing.** Every edit:

- keeps the file's line endings and permissions
- is written atomically (temporary file, then swapped in)
- is re-parsed, with a warning if it introduced a syntax error
- updates the index and any running language servers

Rename uses the language server. Without one, rename refuses unless `allow_syntactic=true` is passed.
Paths outside the project, including those reached through symlinks, are always rejected.

**Memories.** Plain Markdown files in `.navi-code/memories/`. The agent sees their names at the start
and reads only the ones it needs.

**REPL.** With `navi_repl`, the agent sends Python code that uses a `navi` object. It can chain many
lookups in one call, and only the final result comes back:

```python
eng = navi.find_symbol("NaviEngine", kinds=["Class"])[0]
editing = [m.name for m in eng.children if m.name.startswith(("replace", "insert", "rename"))]
{m: len(navi.references("NaviEngine/" + m, "src/navi_code/engine.py").references) for m in editing}
```

---

## Limits

- Without a language server, references are name-based: two different functions with the same name
  can be mixed up. The answer always says so.
- Language servers improve references and renames. Outlines and symbol search always use tree-sitter.
- A declaration with several names (`int a = 1, b = 2;` in Java) is listed under its first name only.
- Go methods are listed at the file's top level, not under their struct.
- `navi_repl` and `execute_shell_command` run with your permissions. Use them only with a trusted, local agent.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| The agent does not see the tools | Restart the client; check `claude mcp list` or the client's MCP panel |
| "navi-code couldn't start" | Make sure the config is valid JSON and `command` is the full path to `navi-code` |
| "No project is active" | Tell the agent: "activate project /full/path/to/project" |
| References say "approximate" | Install the language server; check with `navi-code doctor` |
| A language server shows "failed" | Run `navi-code doctor`; serve with `--log-level INFO` to see why |
| First question is slow on a huge project | Run `navi-code index /full/path/to/project` once |
| "The answer is too long" | Ask a narrower question (a file instead of a folder, or `depth=0`) |
| The agent edits a project it should not | Set `read_only = true` in `.navi-code/project.toml` |

---

## Development

```bash
git clone https://github.com/mzaincodes/navi-code.git
cd navi-code
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"

.venv/bin/pytest                    # tests (language-server tests skip if none are installed)
.venv/bin/ruff check src tests      # lint
.venv/bin/ruff format src tests     # format
.venv/bin/mypy src                  # type check
```

The tests cover:

- symbol extraction in all 6 languages, name paths, and the cache
- safe paths and `.gitignore` rules
- every edit type, including CRLF files, emoji positions and read-only mode
- memories, search and the REPL
- every MCP tool through a real client, and the real server over stdio
- references and renames through real pyright and TypeScript servers

### Code map

| Path | Job |
|---|---|
| `src/navi_code/cli.py` | Command line: `serve`, `init`, `index`, `doctor` |
| `src/navi_code/server.py` | FastMCP server: tools, contexts, errors, size limits |
| `src/navi_code/engine.py` | The engine: every operation in one place |
| `src/navi_code/project.py` | Project root, safe paths, ignore rules, atomic writes |
| `src/navi_code/config.py` | Reading and validating `.navi-code/project.toml` |
| `src/navi_code/languages.py` | Languages: extensions, grammars, symbol rules, language servers |
| `src/navi_code/symbols/` | Symbol model, extractor, name paths, index and cache |
| `src/navi_code/lsp/` | Language server client and manager |
| `src/navi_code/editing.py` | All file edits |
| `src/navi_code/memory.py` | Memories |
| `src/navi_code/search.py` | Regex search |
| `src/navi_code/repl.py` | The Python REPL tool |
| `src/navi_code/output.py` | Compact text formatting |
| `src/navi_code/instructions.py` | Texts sent to the agent (manual, onboarding guide) |
| `src/navi_code/text_utils.py` | Line and column conversions (bytes, UTF-16, characters) |

Contributions are welcome. Please open an issue to discuss larger changes. Before sending a pull
request, make sure `pytest`, `ruff check` and `mypy` pass.

---

## Acknowledgements

Inspired by [Serena](https://github.com/oraios/serena). navi-code is an independent implementation
written from scratch.

## License

[MIT](LICENSE) © Muhammad Zain
