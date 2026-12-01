#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///

"""session_start hook: register the session's memory directory and inject the
tag inventory into context.

Reads the hook payload on stdin, resolves the project the way maki does
(nearest ancestor of cwd holding a .git entry, else cwd, as spelled), writes a
pointer file the memory server reads, and returns the tag line as
additional_context.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))
import memory_core as mc

MAX_TAGS = 50


def pointer_path():
    if env := os.environ.get("MEMORY_PROJECT_POINTER"):
        return Path(env)
    data = os.environ.get("PLUGIN_DATA")
    return Path(data) / "last-session.json" if data else None


def main():
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return
    cwd = payload.get("cwd")
    if not cwd:
        return

    root = mc.project_root(cwd)
    memories_dir = mc.memories_dir_for(cwd, mc.state_dir())

    if pp := pointer_path():
        try:
            pp.parent.mkdir(parents=True, exist_ok=True)
            tmp = pp.with_name(f"{pp.name}.{os.getpid()}.tmp")
            tmp.write_text(
                json.dumps({"cwd": cwd, "root": root, "memories_dir": memories_dir}),
                encoding="utf-8",
            )
            os.replace(tmp, pp)
        except OSError:
            pass  # context injection still works; the model passes dir explicitly

    files, _warnings = mc.files_with_tags(memories_dir)
    tags = [tag for tag, _group in mc.group_by_tag(files)]

    lines = [f"Memory directory: {memories_dir}"]
    if tags:
        shown = ", ".join(tags[:MAX_TAGS])
        if len(tags) > MAX_TAGS:
            shown += f" ... ({len(tags) - MAX_TAGS} tags omitted; use memory `list` to see all)"
        lines.append(f"Memory tags (memory `read` by `tags`): {shown}")
    else:
        lines.append("No memories yet for this project.")
    lines.append(
        f'Pass dir="{memories_dir}" on memory calls; edit a note directly with the '
        "edit tool on <dir>/<name>."
    )

    print(json.dumps({"hook_specific_output": {"additional_context": "\n".join(lines) + "\n"}}))


if __name__ == "__main__":
    main()
