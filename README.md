# vibe-memory

Persistent, project-scoped memory for [Vibe](https://github.com/mistralai/mistral-vibe),
**on-disk compatible with [maki](https://github.com/tontinton/maki)'s memory plugin**:
both agents read and write the same store.

## What you get

- A `memory` tool: `list` / `read` / `write` / `append` / `delete`, backed by
  plain markdown notes with `tags:` frontmatter, stored per project outside the
  repo.
- A `session_start` hook that injects the memory directory and tag inventory
  into context, so the model knows what is already remembered.
- A user-invocable `/vibe-memory:memory` skill to browse and clean up notes.

## Store layout

```
~/.local/state/maki/                     # XDG state dir; override with MEMORY_STATE_DIR
  projects/<name>-<fnv1a64>/memories/
    architecture.md                      # --- tags: [...] frontmatter + body
```

`<name>-<fnv1a64>` is the project id: the project root is the nearest ancestor
of the session directory containing a `.git` entry (else the directory itself),
hashed as spelled with FNV-1a 64 — the exact scheme maki uses, so notes written
by one agent are visible to the other.

## Install

Two parts: the executable on `PATH` (a uv tool) and the plugin package for Vibe.

```sh
uv tool install git+https://github.com/lu-zero/vibe-memory
git clone https://github.com/lu-zero/vibe-memory ~/.vibe/plugins/vibe-memory
```

Then run `/reload-plugins` in Vibe (or restart). Zero third-party dependencies; uv
resolves a Python >= 3.10 at install time. maki is *not* required; if it is
installed, both tools share the store.

## Development

The repo doubles as the plugin package and the Python project. `uv run` builds
a project environment on the fly, no install needed:

```sh
python3 tests/run_tests.py    # or: uv run tests/run_tests.py
```

## How it works

Vibe spawns plugin MCP servers with the plugin root as cwd and no session
information, so the plugin carries the session context itself:

```
vibe-memory-session-hook ──┬── writes the pointer file (~/.vibe/plugin-data/.../last-session.json)
                           │   (memories_dir for this session's project)
                           └── injects "Memory directory: … / Memory tags: …" into context
vibe-memory-server (MCP) ────── reads the pointer file, or the `dir` argument
```

The `dir` argument wins over the pointer file: concurrent sessions in different
projects overwrite each other's pointer, and the hook's context line gives each
session the right value to pass.

## Caveats

- MCP tools bypass Vibe's file-permission machinery; the server enforces its
  own containment (`safe_resolve`, no traversal outside the memories dir).
- Long-term, this wants to be a built-in Vibe capability with its own store
  root; this plugin is the prototype that proves the UX.
- The `session_start` hook and MCP server are the installed `vibe-memory`
  executables; if `uv tool install` has not run, the plugin reports a connection
  failure and the hook warns (fail-open).
