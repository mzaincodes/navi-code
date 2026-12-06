"""Texts given to the AI agent: the usage manual, the REPL manual and the onboarding guide.

They are kept short on purpose: they are sent to the model, and every word costs tokens.
"""

TOOLS_MANUAL = """\
You are connected to navi-code, which gives you IDE-like tools for the active project.
Work at the SYMBOL level (classes, functions, methods) instead of reading whole files: it is faster,
more precise and uses far fewer tokens.

How to explore code:
1. get_symbols_overview(file or folder) to see what a file contains (names, signatures, line ranges).
2. find_symbol(name_path) to locate a symbol anywhere; add include_body=true only for the code you
   really need. Name paths: "login" (any symbol named login), "UserService/login" (method of a class),
   "/UserService" (top level only). Use substring_matching=true when unsure of the exact name.
3. find_referencing_symbols(name_path, relative_path) to see who uses a symbol (callers, imports).
4. search_for_pattern for text that is not a symbol (strings, comments, config keys) if available.
Do not read entire files when an overview plus one or two symbol bodies answer the question.

How to edit code:
- replace_symbol_body replaces a whole definition (signature + body, as find_symbol shows it).
- insert_after_symbol / insert_before_symbol add new code next to an existing symbol.
- rename_symbol renames a symbol everywhere it is used.
- For small changes inside a function, use replace_content (if available) or your own edit tool.

Memories: short project notes in .navi-code/memories that survive between chats. At the start of a
task, look at the memory list and read the ones relevant to the task. If onboarding was not done yet,
call the onboarding tool first.
"""

REPL_MANUAL = """\
You are connected to navi-code. Its main tool is `navi_repl`: it runs Python code where the object
`navi` gives access to the project's code intelligence. Combine several lookups in ONE call and return
only what you need; intermediate results stay in Python and cost no tokens. Variables persist between calls.

The value of the last expression is returned (like a notebook); print() output is returned too.
Start with `navi.help()` to list all operations; use `help(navi.<operation>)` for details.

Most useful operations:
  navi.overview(path, depth=1)                 -> list[Symbol]   (outline of a file/folder)
  navi.find_symbol(name_path, path="", ...)    -> list[Symbol]   ("Cls/method", "/TopLevel", substring=True)
  navi.body(symbol)                            -> str            (source of one symbol)
  navi.references(name_path, path)             -> ReferenceResult(.backend, .references[...])
  navi.search(pattern, path="", ...)           -> list[SearchMatch]
  navi.read(path, start_line=None, end_line=None) -> str
  navi.replace_symbol_body(name_path, path, new_body) / insert_after_symbol / insert_before_symbol
  navi.rename_symbol(name_path, path, new_name)
  navi.memory.list() / .read(name) / .write(name, text)
Symbol has: name, kind, name_path, relative_path, start_line/end_line (0-based), line_range, signature, children.

Example:
  svc = navi.find_symbol("UserService", depth=1)[0]
  [(m.name, m.line_range) for m in svc.children]

At the start of a task call navi.memory.list() and read the relevant memories. If none exist, run
print(navi.onboarding()) and follow it.
"""

ONBOARDING_GUIDE = """\
Onboarding: this project has no memories yet. Learn the project once and save what you learn, so
future chats can start working immediately instead of exploring again.

1. Explore efficiently: list the top-level folders, read the README and the build/config files
   (pyproject.toml, package.json, go.mod, Cargo.toml, pom.xml, Makefile, ...), and use symbol
   overviews of the main folders rather than reading whole files.
2. Write these memories (short, dense Markdown; facts only, no filler):
   - project_overview: purpose, tech stack, main folders and what lives where, entry points.
   - suggested_commands: how to install, run, test, lint, format and build (exact commands).
   - code_style: naming, typing, docstring, error handling and other conventions you observed.
   - task_completion: what to run/check before saying a task is done.
3. Add more memories only for knowledge that is hard to rediscover (e.g. architecture/<topic>).
   Group related notes with '/' in the name.

Keep each memory focused; update memories when you learn they are wrong or outdated.
"""
