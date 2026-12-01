#!/usr/bin/env python3
"""End-to-end tests: run the MCP server as a subprocess, drive it over stdio,
and check the hook. Zero dependencies; exit code 0 means all passed."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "server" / "memory_server.py"
HOOK = ROOT / "ai.mistral.vibe" / "hooks" / "session_start.py"

failures = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok  {name}")
    else:
        failures.append(name)
        print(f"FAIL  {name}  {detail}")


class Server:
    def __init__(self, env):
        self.env = {**os.environ, **env}
        self.proc = subprocess.Popen(
            ["uv", "run", str(SERVER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=self.env
        )
        self.next_id = 0

    def rpc(self, method, params=None):
        self.next_id += 1
        req = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            req["params"] = params
        self.proc.stdin.write((json.dumps(req) + "\n").encode())
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        return json.loads(line)

    def call(self, arguments):
        resp = self.rpc("tools/call", {"name": "memory", "arguments": arguments})
        return resp["result"]

    def text(self, arguments):
        return self.call(arguments)["content"][0]["text"]

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=5)


def ref_project_id(path):
    """Reference implementation mirroring maki's scheme."""
    h = 0xCBF29CE484222325
    for b in path.encode():
        h = ((h ^ b) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return f"{os.path.basename(path) or 'root'}-{h:016x}"


def check_maki_vectors():
    """Golden vectors from maki-storage/src/paths.rs tests."""
    sys.path.insert(0, str(ROOT / "server"))
    import memory_core as mc

    check("fnv1a64 empty vector", mc.fnv1a_64(b"") == 0xCBF29CE484222325)
    check("fnv1a64 'a' vector", mc.fnv1a_64(b"a") == 0xAF63DC4C8601EC8C)
    check("project_id /home/user/maki", mc.project_id("/home/user/maki") == "maki-87a295246017c748")
    check("project_id /", mc.project_id("/") == "root-af63a24c860189fe")


def main():
    tmp = Path(tempfile.mkdtemp())
    state = tmp / "state"
    pointer = tmp / "pointer" / "last-session.json"
    project = tmp / "proj"
    (project / ".git").mkdir(parents=True)
    (project / "sub").mkdir()

    expected_id = ref_project_id(str(project))
    expected_dir = str(state / "projects" / expected_id / "memories")

    # --- hook ---
    env = {
        "MEMORY_STATE_DIR": str(state),
        "MEMORY_PROJECT_POINTER": str(pointer),
        "PLUGIN_DATA": "",
    }
    env = {k: v for k, v in env.items()}
    hook_env = {**os.environ, "MEMORY_STATE_DIR": str(state), "MEMORY_PROJECT_POINTER": str(pointer)}
    hook_env.pop("PLUGIN_DATA", None)
    payload = json.dumps({"hook_event_name": "session_start", "cwd": str(project / "sub")})
    out = subprocess.run(
        ["uv", "run", str(HOOK)], input=payload, capture_output=True, text=True, env=hook_env
    )
    check("hook exits 0", out.returncode == 0, out.stderr)
    resp = json.loads(out.stdout)
    ctx = resp["hook_specific_output"]["additional_context"]
    check("hook context names the memory dir", expected_dir in ctx, ctx)
    check("hook wrote pointer", pointer.exists())
    rec = json.loads(pointer.read_text())
    check("pointer dir matches expected", rec["memories_dir"] == expected_dir, rec)

    # --- server over real stdio ---
    srv = Server({"MEMORY_STATE_DIR": str(state), "MEMORY_PROJECT_POINTER": str(pointer)})
    init = srv.rpc("initialize", {"protocolVersion": "2024-11-05"})
    check("initialize returns serverInfo", init["result"]["serverInfo"]["name"] == "vibe-memory")
    tools = srv.rpc("tools/list")
    check("tools/list has memory", tools["result"]["tools"][0]["name"] == "memory")

    # no dir argument, pointer file resolves the project
    r = srv.text({"command": "write", "path": "arch.md", "content": "decided: hexagonal ports", "tags": ["architecture"]})
    check("write via pointer", "wrote arch.md" in r, r)
    note = state / "projects" / expected_id / "memories" / "arch.md"
    check("note on disk in maki layout", note.exists(), note)
    body = note.read_text()
    check("frontmatter written", body.startswith("---\ntags:\n- architecture\n---\n"), body)

    r = srv.text({"command": "list"})
    check("list shows tag and dir", "architecture (1)" in r and f"dir: {expected_dir}" in r, r)

    r = srv.text({"command": "read", "tags": ["architecture"]})
    check("read by tags", "decided: hexagonal ports" in r, r)

    r = srv.text({"command": "append", "path": "arch.md", "content": "also: no singletons"})
    check("append delta", "appended arch.md" in r and "also: no singleton" in note.read_text(), r)

    # stem-tag fallback
    r = srv.text({"command": "write", "path": "gotchas.md", "content": "watch the cache"})
    check("write without tags", "indexed under the filename stem" in r, r)
    r = srv.text({"command": "read", "path": "gotchas.md"})
    check("read by path", "watch the cache" in r, r)
    r = srv.text({"command": "list", "tags": ["gotchas"]})
    check("list filtered by stem tag", "gotchas (1)" in r, r)

    # frontmatter in content is honored with advice
    r = srv.text({"command": "write", "path": "fm.md", "content": "---\ntags: [testing]\n---\nbody"})
    check("frontmatter content adopted", "used the tags from the frontmatter" in r, r)

    # explicit dir overrides pointer (concurrent-session safety)
    other = tmp / "other-project"
    (other / ".git").mkdir(parents=True)
    other_dir = str(state / "projects" / ref_project_id(str(other)) / "memories")
    r = srv.text({"command": "write", "path": "x.md", "content": "other", "tags": ["t"], "dir": other_dir})
    check("explicit dir override", (Path(other_dir) / "x.md").exists(), r)

    # validation and safety
    r = srv.text({"command": "read", "path": "../escape.md", "dir": expected_dir})
    check("traversal refused", "traversal" in r, r)
    r = srv.text({"command": "read"})
    check("read requires path or tags", "required" in r, r)
    r = srv.text({"command": "nope", "dir": expected_dir})
    check("unknown command", "unknown command" in r, r)
    r = srv.text({"command": "write", "path": "big.md", "content": "x" * (20 * 1024 + 1), "dir": expected_dir})
    check("size cap", "exceeds 20480" in r, r)

    r = srv.text({"command": "delete", "path": "fm.md", "dir": expected_dir})
    check("delete", "deleted fm.md" in r and not (Path(expected_dir) / "fm.md").exists(), r)

    srv.close()

    print()
    if failures:
        print(f"{len(failures)} failure(s): {failures}")
        sys.exit(1)
    print("all tests passed")


if __name__ == "__main__":
    check_maki_vectors()
    main()
