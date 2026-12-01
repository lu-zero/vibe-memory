# vibe-memory

Persistent, project-scoped memory for [Vibe](https://github.com/mistralai/mistral-vibe),
**on-disk compatible with [maki](https://github.com/bones-ai/maki)'s memory plugin**:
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

```sh
git clone https://github.com/lu-zero/vibe-memory ~/.vibe/plugins/vibe-memory
```

Then run `/reload` in Vibe (or restart). Both entry points launch through `uv run`
(PEP 723 metadata), so any Python >= 3.10 is used — uv fetches a managed interpreter
if needed. Zero third-party dependencies. maki is *not* required; if it is
installed, both tools share the store.

## How it works

Vibe spawns plugin MCP servers with the plugin root as cwd and no session
information, so the plugin carries the session context itself:

```
session_start hook ──┬── writes ~/.vibe/plugin-data/.../last-session.json
                     │      (memories_dir for this session's project)
                     └── injects "Memory directory: … / Memory tags: …" into context
memory tool (MCP)   ──── reads the pointer file, or the `dir` argument
```

The `dir` argument wins over the pointer file: concurrent sessions in different
projects overwrite each other's pointer, and the hook's context line gives each
session the right value to pass.

## Caveats

- MCP tools bypass Vibe's file-permission machinery; the server enforces its
  own containment (`safe_resolve`, no traversal outside the memories dir).
- Long-term, this wants to be a built-in Vibe capability with its own store
  root; this plugin is the prototype that proves the UX.
- Each MCP tool call pays a `uv run` startup (~100 ms with a cached interpreter);
  fine for a prototype, another argument for a native tool later.
