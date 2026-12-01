"""Shared memory logic: layout, tags, commands. Imported by the MCP server and hooks."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

MAX_TAGS = 50
MAX_TAG_LEN = 64
MAX_FILE_BYTES = 20 * 1024
CAP_HINT_REWRITE = "rewrite the memory to fit under the cap"
CAP_HINT_NARROW = "narrow tags or read files by path"
CAP_HINT_FILTER = "filter `list` by `tags`"
NO_MEMORIES_MSG = "No memories yet."
TAGS_FROM_STEM = "none, indexed under the filename stem"
EDIT_HINT = "Notes are plain files; to change one, use `edit` on "
NO_MATCH_MSG = "no memory files matched any of the given tags; use `list` to see available tags"
PRUNE_ADVISORY = f"Consider removing or consolidating stale memories to stay under {MAX_TAGS} tags."
COMMANDS = ("list", "read", "write", "append", "delete")

TOOL_DESCRIPTION = (
    "Persistent, project-scoped scratchpad for learnings, patterns, decisions, "
    "and gotchas across sessions.\n\n"
    "- Notes are retrieved by tag; reuse the tags from the session context when they fit.\n"
    "- Save important context before compaction or to build up project knowledge.\n"
    "- Keep entries concise and current. Delete outdated information.\n"
    "- `append` adds to a note without reading it back or resending what is on it; "
    "`write` condenses or replaces a note.\n"
    "- Notes are plain files; `list` and `read` report the dir, so use the edit tool "
    "on `<dir>/<name>` for targeted changes.\n"
    "- `dir` is the memory directory given in the session context; pass it explicitly."
)

TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "command": {
            "type": "string",
            "enum": list(COMMANDS),
            "description": (
                "- `list`: tag-grouped index, no bodies; optional `tags`.\n"
                "- `read`: one body by `path`, or collated bodies by `tags`.\n"
                "- `write`: create/overwrite `path` with `content`; optional `tags`.\n"
                "- `append`: add `content` to the end of `path`, creating it with "
                "`tags` when missing. Refused when the note would pass the read cap.\n"
                "- `delete`: `path`."
            ),
        },
        "dir": {
            "type": "string",
            "description": "Memory directory from the session context. Optional; "
            "falls back to the directory the session_start hook registered.",
        },
        "path": {"type": "string", "description": "Relative path, e.g. 'architecture.md'."},
        "content": {
            "type": "string",
            "description": "Body for write or append. Tags go in `tags`. Never include frontmatter.",
        },
        "tags": {
            "type": "array",
            "items": {"type": "string"},
            "description": "snake_case tags. Filter for list/read; assigned on write, "
            "or on append when the memory is new (defaults to the filename stem).",
        },
    },
}


# --- project identity (mirrors maki-storage/src/paths.rs) ---

def fnv1a_64(data: bytes) -> int:
    h = 0xCBF29CE484222325
    for b in data:
        h = ((h ^ b) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


def project_root(cwd: str) -> str:
    current = Path(cwd).absolute()
    while True:
        if (current / ".git").exists():
            return str(current)
        parent = current.parent
        if parent == current:
            return str(Path(cwd).absolute())
        current = parent


def project_id(root: str) -> str:
    base = os.path.basename(root.rstrip("/")) or "root"
    return f"{base}-{fnv1a_64(root.encode('utf-8', 'surrogateescape')):016x}"


def memories_dir_for(cwd: str, state_dir: str) -> str:
    root = project_root(cwd)
    return str(Path(state_dir) / "projects" / project_id(root) / "memories")


# --- resolution ---

def state_dir() -> str:
    if env := os.environ.get("MEMORY_STATE_DIR"):
        return env
    xdg = os.environ.get("XDG_STATE_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "state"
    return str(base / "maki")


def pointer_path() -> str | None:
    if env := os.environ.get("MEMORY_PROJECT_POINTER"):
        return env
    data = os.environ.get("PLUGIN_DATA")
    return str(Path(data) / "last-session.json") if data else None


def resolve_dir(explicit: str | None) -> tuple[str | None, str | None]:
    if explicit:
        return explicit, None
    pp = pointer_path()
    if not pp:
        return None, "no memory directory: pass `dir` (see session context)"
    try:
        with open(pp, encoding="utf-8") as f:
            record = json.load(f)
    except (OSError, ValueError):
        return None, "no memory directory registered for this session: pass `dir` (see session context)"
    d = record.get("memories_dir")
    if not d:
        return None, "session registered no memory directory: pass `dir` (see session context)"
    return d, None


def safe_resolve(memories_dir: str, relative):
    if not relative or relative == "":
        return None, "path is required"
    if "\0" in relative or relative[0] in "/\\" or re.match(r"^[A-Za-z]:", relative):
        return None, "path must be relative"
    base = os.path.normpath(memories_dir)
    resolved = os.path.normpath(os.path.join(base, relative))
    if resolved != base and not resolved.startswith(base + os.sep):
        return None, "path traversal outside memories directory is not allowed"
    return resolved, None


# --- tags and frontmatter ---

def normalize_tag(raw):
    if raw is None:
        return None
    s = re.sub(r"[^a-z0-9]+", "_", str(raw).lower()).strip("_")
    return s[:MAX_TAG_LEN] or None


def normalize_tags(items):
    seen, out, rejected, coerced = set(), [], [], []
    for t in items or []:
        n = normalize_tag(t)
        if n:
            if n not in seen:
                seen.add(n)
                out.append(n)
            if n != str(t):
                coerced.append(f"{t} -> {n}")
        else:
            rejected.append(str(t))
    return out, rejected, coerced


def parse_frontmatter(content):
    """Return (mapping-or-None, rest). Honors only a leading YAML block."""
    if not content.startswith("---\n"):
        return None, content
    end = content.find("\n---", 4)
    if end < 0:
        return None, content
    block = content[4:end]
    rest = content[end + 4:]
    if rest.startswith("\n"):
        rest = rest[1:]
    fm = {}
    current_key = None
    for line in block.splitlines():
        if not line.strip() or line.strip().startswith("#"):
            continue
        item = re.match(r"^\s*-\s+(.*)$", line)
        if item and current_key:
            fm.setdefault(current_key, []).append(item.group(1).strip())
            continue
        kv = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$", line)
        if kv:
            key, value = kv.group(1), kv.group(2).strip()
            if value == "":
                fm[key] = []
                current_key = key
            else:
                current_key = key
                if value.startswith("[") and value.endswith("]"):
                    inner = value[1:-1].strip()
                    fm[key] = [v.strip().strip("'\"") for v in inner.split(",")] if inner else []
                else:
                    fm[key] = value.strip("'\"")
    return (fm if isinstance(fm.get("tags"), (list, str)) else None), rest


def take_frontmatter(content):
    """Peel stacked frontmatter blocks, collecting their tags. (tags-or-None, body, stripped)"""
    raw, body, stripped = [], content, False
    while True:
        fm, rest = parse_frontmatter(body)
        if fm is None:
            if not raw:
                return None, body, stripped
            tags, _, _ = normalize_tags(raw)
            return (tags or None), body, stripped
        stripped = True
        t = fm.get("tags")
        raw.extend([t] if isinstance(t, str) else list(t))
        body = rest


def stem_tag(path):
    base = os.path.basename(path)
    stem = re.sub(r"\.[^.]*$", "", base) or base
    return normalize_tag(stem) or "untagged"


def tags_for_file(path, content):
    tags, _, _ = take_frontmatter(content)
    if tags:
        return tags, None
    return [stem_tag(path)], None


def encode_frontmatter(tags):
    if not tags:
        return ""
    lines = "".join(f"- {t}\n" for t in tags)
    return f"---\ntags:\n{lines}---\n"


def advisory_suffix(note, stripped, adopted):
    parts = []
    if note:
        parts.append(note)
    if stripped:
        parts.append(
            "used the tags from the frontmatter in `content`. Pass `tags` instead"
            if adopted
            else "removed the frontmatter from `content`. The `tags` argument is what tags a note"
        )
    return f". {'.'.join(parts)}" if parts else ""


# --- file scanning ---

def files_with_tags(directory):
    files, warnings = [], []
    p = Path(directory)
    if not p.is_dir():
        return files, warnings
    for entry in sorted(p.iterdir(), key=lambda e: e.name):
        if not entry.is_file():
            continue
        try:
            content = entry.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            warnings.append(f"{entry.name}: {exc}")
            continue
        tags, _ = tags_for_file(entry.name, content)
        files.append({"name": entry.name, "size": entry.stat().st_size, "tags": tags})
    return files, warnings


def group_by_tag(files):
    groups = {}
    for f in files:
        for t in f["tags"]:
            groups.setdefault(t, []).append(f)
    return sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))


def grouped_tags(directory):
    files, warnings = files_with_tags(directory)
    return group_by_tag(files), warnings


# --- output caps ---

def cap_read_output(s, hint):
    if len(s) <= MAX_FILE_BYTES:
        return s
    cut = MAX_FILE_BYTES
    while cut > 0 and 0x80 <= s[cut] < 0xC0:
        cut -= 1
    return s[:cut] + f"\n... (output truncated at {MAX_FILE_BYTES} bytes; {hint})"


# --- commands ---

def format_list(directory, raw_tags):
    want = None
    warning = None
    if raw_tags:
        normalized, rejected, _ = normalize_tags(raw_tags)
        if not normalized:
            return None, "no valid tags after normalization" + (
                f"; rejected: {', '.join(rejected)}" if rejected else ""
            )
        want = set(normalized)
        if rejected:
            warning = f"warning: ignored invalid tag(s): {', '.join(rejected)}"

    groups, read_warnings = grouped_tags(directory)
    if not groups and not want:
        return join_parts("\n", combine_unreadable(read_warnings), NO_MEMORIES_MSG), None

    lines, matched = [], 0
    for tag, fs in groups:
        if want and tag not in want:
            continue
        matched += 1
        lines.append(f"{tag} ({len(fs)})")
        for f in fs:
            lines.append(f"  - {f['name']} ({f['size']} bytes)")
        lines.append("")
    unreadable = combine_unreadable(read_warnings)
    if matched == 0:
        return join_parts("\n", warning, unreadable, NO_MATCH_MSG), None
    body = cap_read_output("\n".join(lines), CAP_HINT_FILTER)
    if not want and len(groups) > MAX_TAGS:
        body += "\n" + PRUNE_ADVISORY
    return join_parts("\n", warning, unreadable, body), None


def format_read_entry(name, size, content):
    tags, body, _ = take_frontmatter(content)
    header = f"{name} ({size} bytes)"
    if tags:
        header += f" [{', '.join(tags)}]"
    return f"{header}\n\n{body}"


def read_by_path(directory, path):
    file_path, err = safe_resolve(directory, path)
    if not file_path:
        return None, err
    try:
        content = Path(file_path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"read error: {exc}"
    formatted = format_read_entry(path, len(content.encode('utf-8')), content)
    return cap_read_output(formatted, CAP_HINT_REWRITE), None


def read_by_tags(directory, raw_tags):
    normalized, rejected, _ = normalize_tags(raw_tags)
    if rejected and not normalized:
        return None, "no valid tags after normalization; rejected: " + ", ".join(rejected)
    want = set(normalized)
    warning = f"warning: ignored invalid tag(s): {', '.join(rejected)}" if rejected else None
    matches, read_warnings = [], []
    for entry in sorted(Path(directory).iterdir(), key=lambda e: e.name) if Path(directory).is_dir() else []:
        if not entry.is_file():
            continue
        try:
            content = entry.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            read_warnings.append(f"{entry.name}: {exc}")
            continue
        tags, _ = tags_for_file(entry.name, content)
        if want & set(tags):
            matches.append(format_read_entry(entry.name, entry.stat().st_size, content))
    hint = CAP_HINT_REWRITE if len(matches) <= 1 else CAP_HINT_NARROW
    body = cap_read_output("\n\n".join(matches), hint) if matches else NO_MATCH_MSG
    return join_parts("\n\n", warning, combine_unreadable(read_warnings), body), None


def validate_write_size(body):
    size = len(body.encode("utf-8"))
    if size > MAX_FILE_BYTES:
        return f"content exceeds {MAX_FILE_BYTES} bytes (got {size}); split the memory or trim to stay under the cap"
    return None


def cmd_write(directory, path, content, tags):
    file_path, err = safe_resolve(directory, path)
    if not file_path:
        return None, err
    inline_tags, body, stripped = take_frontmatter(content)
    if size_err := validate_write_size(body):
        return None, size_err
    explicit = bool(tags)
    adopted = not explicit and inline_tags is not None
    normalized, rejected, coerced = normalize_tags(tags if explicit else (inline_tags or []))
    note = f"normalized: {', '.join(coerced)}" if coerced else None
    if rejected:
        return None, "invalid tag(s) rejected: " + ", ".join(rejected)
    Path(directory).mkdir(parents=True, exist_ok=True)
    try:
        Path(file_path).write_text(encode_frontmatter(normalized) + body, encoding="utf-8")
    except OSError as exc:
        return None, f"write error: {exc}"
    tagstr = ", ".join(normalized) if normalized else TAGS_FROM_STEM
    return (
        f"wrote {path} (tags: {tagstr})" + advisory_suffix(note, stripped, adopted),
        None,
    )


def append_note(directory, path, content, tags):
    file_path, err = safe_resolve(directory, path)
    if not file_path:
        return None, err
    inline_tags, body, stripped = take_frontmatter(content)
    if size_err := validate_write_size(body):
        return None, size_err
    Path(directory).mkdir(parents=True, exist_ok=True)

    on_disk = None
    if Path(file_path).exists():
        try:
            on_disk = Path(file_path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return None, f"append error: {exc}"

    explicit = bool(tags)
    wanted = tags if explicit else inline_tags
    note = None
    tagstr = None
    chunk = body
    if on_disk is not None:
        kept, _, _ = take_frontmatter(on_disk)
        tagstr = ", ".join(kept) if kept else TAGS_FROM_STEM
        if wanted:
            note = ("kept the tags the memory already has: `tags` and any frontmatter in "
                    "`content` only head a new memory, and `write` retags one")
            stripped = False
        if not on_disk.endswith("\n"):
            chunk = "\n" + chunk
        size = len(on_disk.encode("utf-8")) + len(chunk.encode("utf-8"))
    else:
        normalized, rejected, coerced = normalize_tags(wanted or [])
        if rejected:
            return None, "invalid tag(s) rejected: " + ", ".join(rejected)
        note = f"normalized: {', '.join(coerced)}" if coerced else None
        head = encode_frontmatter(normalized)
        chunk = head + chunk
        tagstr = ", ".join(normalized) if normalized else TAGS_FROM_STEM
        size = len(chunk.encode("utf-8"))

    if not chunk.endswith("\n"):
        chunk += "\n"
    if size > MAX_FILE_BYTES:
        return None, (
            f"appending to {path} would make it {size} bytes, over the {MAX_FILE_BYTES} "
            "byte cap: condense it with `write` or start a new memory"
        )
    try:
        with open(file_path, "a", encoding="utf-8") as f:
            f.write(chunk)
    except OSError as exc:
        return None, f"append error: {exc}"
    out = f"appended {path} ({'now ' if on_disk is not None else 'created, '}{size} bytes; tags: {tagstr})"
    return out + advisory_suffix(note, stripped, not explicit and inline_tags is not None), None


def cmd_delete(directory, path):
    file_path, err = safe_resolve(directory, path)
    if not file_path:
        return None, err
    if not Path(file_path).exists():
        return None, f"'{path}' does not exist"
    try:
        Path(file_path).unlink()
    except OSError as exc:
        return None, f"delete error: {exc}"
    return f"deleted {path}", None


def join_parts(sep, *parts):
    return sep.join(p for p in parts if p)


def combine_unreadable(warnings):
    return f"warning: unreadable memory files: {', '.join(warnings)}" if warnings else None
