---
name: memory
description: View, edit, and delete this project's persistent memory notes. Use when the user asks to see, clean up, or organize saved memories.
user-invocable: true
---

# Memory notes

This project's memories live in the directory named in the session context
(`Memory directory: ...`). They are plain markdown files with an optional
`tags:` frontmatter list; untagged notes are indexed under their filename stem.

To show the user their memories:

1. Call the `memory` tool with `command: "list"` (pass `dir` from the session
   context) to get the tag-grouped index.
2. Present it, or call `read` with a `path` or `tags` to show note contents.

To edit or clean up:

- Prefer the `edit` tool on `<dir>/<name>` for small changes; notes are plain
  files the user can also open in an editor.
- Use `memory` `write` to replace a note's body (it rewrites frontmatter), or
  `delete` to remove one.
- After deleting or retagging, call `list` again so the user sees the result.
