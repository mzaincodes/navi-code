# navi-code

[![CI](https://github.com/mzaincodes/navi-code/actions/workflows/ci.yml/badge.svg)](https://github.com/mzaincodes/navi-code/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**Give your AI coding agent IDE superpowers, and save tokens.**

navi-code is an MCP server. Instead of reading whole files, your agent asks for exactly what it needs:
a file's outline, one function's code, or every place a function is used. Answers are faster, more
precise and up to **12x smaller** in tokens.

Works with **Python, JavaScript, TypeScript, Go, Rust and Java**, in Claude Code, Claude Desktop,
Cursor, VS Code or any MCP client.

---

## Setup in one step (Claude Code)

**Requirements:** Git, Python 3.11+, and [Claude Code](https://claude.com/claude-code).
Node.js is needed only for the JavaScript, TypeScript and Python language servers.

1. Open a terminal **in your project folder** and start Claude Code: `claude`
2. Copy the prompt below, paste it, and press Enter.
3. When it says it's done, restart Claude Code (`/exit`, then `claude`). Now ask anything about your code.

```text
Set up the navi-code MCP server (https://github.com/mzaincodes/navi-code) for this project.
Do every step yourself in the terminal, fix any problem you meet, and only stop to ask me
if you need my permission (for example for sudo).

1. Check that Python 3.11 or newer is installed. If not, install it (on macOS: brew install python).
2. Install navi-code in ~/navi-code:
   - if ~/navi-code does not exist: git clone https://github.com/mzaincodes/navi-code.git ~/navi-code
   - if it exists: git -C ~/navi-code pull
   - then: python3 -m venv ~/navi-code/.venv && ~/navi-code/.venv/bin/pip install -e ~/navi-code
   (On Windows the program is ~/navi-code/.venv/Scripts/navi-code.exe instead of .venv/bin/navi-code.)
3. Find which languages this project uses (ignore node_modules, .venv, build and dist folders)
   and install the language server for each one that is missing:
   - JavaScript / TypeScript: npm install -g typescript-language-server typescript@5
   - Python: npm install -g pyright
   - Go: go install golang.org/x/tools/gopls@latest
   - Rust: rustup component add rust-analyzer
   - Java: brew install jdtls
4. Prepare this project: ~/navi-code/.venv/bin/navi-code init "$(pwd)" --index
   (if it says the config already exists, run ~/navi-code/.venv/bin/navi-code index "$(pwd)" instead).
5. Check it: ~/navi-code/.venv/bin/navi-code doctor "$(pwd)"
   Every language found should show its language server as "available". If not, fix it.
6. Register the MCP server for this project, using the absolute path of the program:
   claude mcp remove navi-code -s local   (ignore the error if it is not there)
   claude mcp add -s local navi-code -- <absolute path to ~/navi-code/.venv/bin/navi-code> serve --context claude-code --project "$(pwd)"
7. Test it: run `claude mcp list` and confirm navi-code shows "Connected".
8. Finish with a short summary: languages found, language servers installed, and whether
   navi-code is connected. Then tell me to restart Claude Code (/exit, then claude) and,
   in the new session, to say "Run navi-code onboarding" once.
```

After the restart, say **"Run navi-code onboarding"** once. Claude learns the project and saves
notes for future chats.

---

## Ask questions

Just talk normally. Claude uses navi-code by itself:

- "Give me an overview of the `backend` folder."
- "Show me the `login` function."
- "Where is `createOrder` used?"
- "Rename `fetchUser` to `loadUser` everywhere."
- "Add a `logout` method after `login` in `AuthService`."

---

## Manual setup

```bash
git clone https://github.com/mzaincodes/navi-code.git ~/navi-code
python3 -m venv ~/navi-code/.venv && ~/navi-code/.venv/bin/pip install -e ~/navi-code

cd /path/to/your/project
~/navi-code/.venv/bin/navi-code init . --index      # prepare the project
~/navi-code/.venv/bin/navi-code doctor .            # check languages and language servers
claude mcp add navi-code -- ~/navi-code/.venv/bin/navi-code serve --context claude-code --project "$(pwd)"
```

**Claude Desktop, Cursor or VS Code:** add this to the app's MCP config. Use your real home path,
because these apps don't expand `~`.

```json
{
  "mcpServers": {
    "navi-code": {
      "command": "/Users/you/navi-code/.venv/bin/navi-code",
      "args": ["serve", "--project", "/Users/you/path/to/project"],
      "env": { "PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin" }
    }
  }
}
```

The `env` line lets the app find language servers installed with npm or brew. Restart the app
fully after editing. In Claude Desktop you can leave out `--project` and say
*"activate project /full/path"* in the chat instead.

---

## What is the LSP part?

navi-code reads code with **tree-sitter**, which is built in and always on. It handles outlines,
finding symbols and editing.

If a **language server** (LSP) is installed (the same engine VS Code uses), two things become exact
instead of name-based:

- "Where is this used?"
- "Rename everywhere"

The setup prompt installs language servers for you. To check them, run `navi-code doctor`.

---

## Tools

| Tool | Does |
|---|---|
| `get_symbols_overview` | Outline of a file or folder |
| `find_symbol` | Find a class, function or method, optionally with its code |
| `find_referencing_symbols` | Where a symbol is used |
| `replace_symbol_body`, `insert_after_symbol`, `insert_before_symbol` | Edit code by symbol name |
| `rename_symbol` | Rename a symbol everywhere |
| `write_memory`, `read_memory`, `list_memories`, `delete_memory` | Project notes kept between chats |
| `onboarding`, `initial_instructions`, `get_current_config`, `activate_project` | Setup and status |
| `search_for_pattern`, `read_file`, `list_dir`, `find_file`, `replace_content`, `create_text_file`, `execute_shell_command` | Basic file tools (hidden with `--context claude-code`) |

---

## Troubleshooting

| Problem | Fix |
|---|---|
| Claude doesn't use navi-code | Restart Claude Code; run `claude mcp list` and check it shows "Connected" |
| "No project is active" | Say: "activate project /full/path/to/project" |
| References say "approximate" | A language server is missing: run `navi-code doctor .` |
| "couldn't start" in a desktop app | Check the JSON and use full paths (no `~`) |

Optional settings go in `.navi-code/project.toml`, created by `init`. For example,
`read_only = true` blocks all edits, and `ignore = ["generated/"]` skips a folder.

---

## Development

```bash
pip install -e ".[dev]"
pytest && ruff check src tests && mypy src
```

Inspired by [Serena](https://github.com/oraios/serena) and written from scratch.
Licensed under the [MIT License](LICENSE) © Muhammad Zain.
