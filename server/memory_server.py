#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///

"""MCP stdio server: newline-delimited JSON-RPC over stdin/stdout, zero dependencies."""

from __future__ import annotations

import json
import sys
import os
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import memory_core as mc

TOOLS = [
    {
        "name": "memory",
        "description": mc.TOOL_DESCRIPTION,
        "inputSchema": mc.TOOL_SCHEMA,
    }
]


def ok(text):
    return {"content": [{"type": "text", "text": text}], "isError": False}


def err(text):
    return {"content": [{"type": "text", "text": f"error: {text}"}], "isError": True}


def handle_tool_call(args):
    cmd = args.get("command")
    if cmd not in mc.COMMANDS:
        msg = f"unknown command '{cmd}'. Valid commands: {', '.join(mc.COMMANDS)}"
        if d := args.get("dir"):
            msg += f". {mc.EDIT_HINT}{os.path.join(d, args.get('path') or '<name>')}"
        return err(msg)

    directory, derr = mc.resolve_dir(args.get("dir"))
    if not directory:
        return err(derr)

    path = args.get("path")
    content = args.get("content")
    tags = args.get("tags")
    if isinstance(tags, str):
        tags = [tags]

    if cmd == "list":
        result, fatal = mc.format_list(directory, tags)
        if fatal:
            return err(fatal)
        return ok(mc.join_parts("\n", f"dir: {directory}", result))
    if cmd == "read":
        if path and tags:
            return err("provide 'path' or 'tags', not both")
        if not path and not tags:
            return err("'path' or 'tags' is required for read")
        result, rerr = mc.read_by_path(directory, path) if path else mc.read_by_tags(directory, tags)
        if rerr:
            return err(rerr)
        return ok(f"dir: {directory}\n\n{result}")
    if cmd in ("write", "append"):
        if not path:
            return err(f"'path' is required for {cmd}")
        if content is None:
            return err(f"'content' is required for {cmd}")
        if cmd == "write":
            result, werr = mc.cmd_write(directory, path, content, tags)
        else:
            result, werr = mc.append_note(directory, path, content, tags)
        return err(werr) if werr else ok(result)
    if cmd == "delete":
        if not path:
            return err("'path' is required for delete")
        result, derr = mc.cmd_delete(directory, path)
        return err(derr) if derr else ok(result)
    return err(f"unhandled command {cmd}")


def dispatch(msg):
    method = msg.get("method")
    msg_id = msg.get("id")
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": msg.get("params", {}).get("protocolVersion", "2024-11-05"),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "vibe-memory", "version": "0.1.0"},
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        try:
            result = handle_tool_call(msg["params"].get("arguments") or {})
        except Exception as exc:  # never crash the protocol loop on tool bugs
            result = err(f"{type(exc).__name__}: {exc}")
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if msg_id is not None:
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32601, "message": f"method not found: {method}"},
        }
    return None  # notification


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        reply = dispatch(msg)
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
