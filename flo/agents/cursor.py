"""Cursor: the IDE agent and the `cursor-agent` CLI both write
~/.cursor/projects/<workspace-slug>/agent-transcripts/<chat>/<chat>.jsonl.

That transcript has prompts, replies and tool calls, but no tool results, no per-line times and no
cwd: the time comes from the <timestamp> tag Cursor puts on each prompt, and the cwd is decoded from
the workspace slug.
"""
import datetime as dt
import itertools
import json
import os
import re
from pathlib import Path

from . import Session, Turn, bare_ui_command

NAME = "cursor"
BINARY = "cursor-agent"
PROJECTS = Path.home() / ".cursor" / "projects"
TIMESTAMP_TAG = re.compile(r"<timestamp>(.*?)</timestamp>", re.S)
QUERY_TAG = re.compile(r"<user_query>(.*?)</user_query>", re.S)


# --- capture ---------------------------------------------------------------------------------

def transcript_paths():
    """Main chats only: <chat>/<chat>.jsonl. Subagent chats sit in <chat>/subagents/."""
    if not PROJECTS.is_dir():
        return []
    return sorted(p for p in PROJECTS.glob("*/agent-transcripts/*/*.jsonl") if p.stem == p.parent.name)


def owns(path):
    return PROJECTS in path.parents


def decode_workspace(slug, root="/"):
    """`Users-alice-smith-Documents-billing-portal` back to `/Users/alice.smith/Documents/billing-portal`.
    The slug turns `/`, `.` and `-` all into `-`, so each folder name is rebuilt by trying joiners
    against the real filesystem, longest folder name first. Falls back to treating every `-` as `/`."""
    parts = slug.split("-")

    def walk(base, index):
        if index == len(parts):
            return base
        for end in range(min(len(parts), index + 6), index, -1):
            words = parts[index:end]
            for joiners in itertools.product("-._", repeat=len(words) - 1):
                name = words[0] + "".join(j + w for j, w in zip(joiners, words[1:]))
                candidate = os.path.join(base, name)
                if os.path.isdir(candidate):
                    found = walk(candidate, end)
                    if found:
                        return found
        return None

    return walk(root, 0) or root + "/".join(parts)


def prompt_time(text):
    """Cursor stamps each prompt like `Sunday, Oct 18, 2026, 1:05 AM (UTC+7)`."""
    found = TIMESTAMP_TAG.search(text)
    if not found:
        return ""
    match = re.match(r"(.*?)\s*\(UTC([+-]\d+)(?::(\d+))?\)", found.group(1).strip())
    if not match:
        return ""
    try:
        moment = dt.datetime.strptime(match.group(1), "%A, %b %d, %Y, %I:%M %p")
    except ValueError:
        return ""
    hours = int(match.group(2))
    offset = dt.timedelta(hours=hours, minutes=int(match.group(3) or 0) * (1 if hours >= 0 else -1))
    return moment.replace(tzinfo=dt.timezone(offset)).isoformat()


def human_text(text):
    """The <user_query> part of a prompt, or None for a message that is only harness context or one
    of Cursor's own UI commands."""
    query = QUERY_TAG.search(text)
    if query:
        text = query.group(1).strip()
    else:
        text = TIMESTAMP_TAG.sub("", text).strip()
        if text.startswith("<"):
            return None
    return None if not text or bare_ui_command(text) else text


def read_session(path):
    path = Path(path)
    session = Session(NAME, path.stem, path,
                      cwd=decode_workspace(path.parent.parent.parent.name))
    try:
        lines = path.read_text(errors="replace").splitlines()
        modified = dt.datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat()
    except OSError:
        return None
    session.last_activity = modified
    timestamp = ""
    for raw in lines:
        try:
            record = json.loads(raw)
        except json.JSONDecodeError:
            continue
        role = record.get("role")
        for block in (record.get("message") or {}).get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text" and role == "user":
                text = block.get("text") or ""
                timestamp = prompt_time(text) or timestamp or modified
                prompt = human_text(text)
                if prompt:
                    session.turns.append(Turn("you", prompt, timestamp))
            elif block.get("type") == "text" and (block.get("text") or "").strip():
                session.turns.append(Turn("agent", block["text"].strip(), timestamp or modified))
            elif block.get("type") == "tool_use":
                arguments = json.dumps(block.get("input") or {}, indent=1, ensure_ascii=False)
                session.turns.append(Turn("call", f"{block.get('name')}\n{arguments}",
                                          timestamp or modified))
    return session


# --- running ---------------------------------------------------------------------------------

def run_command(prompt, write, model, resume, add_dirs):
    """Read-only comes from Cursor's ask mode. A write call gets --force, the y/N before it being
    flo's gate."""
    command = ["cursor-agent", "-p", "--trust", "--output-format", "stream-json"]
    command += ["--force"] if write else ["--mode", "ask"]
    if model:
        command += ["--model", model]
    if resume:
        command += ["--resume", resume]
    for directory in add_dirs:
        command += ["--add-dir", directory]   # repeated, unlike claude's
    return command + [prompt]


def summary_command(prompt, model):
    command = ["cursor-agent", "-p", "--trust", "--mode", "ask", "--output-format", "text"]
    return command + (["--model", model] if model else []) + [prompt]


def stream_lines(event, state):
    """(role, text) pairs for one cursor-agent stream-json event. Thinking arrives as deltas and is
    printed once it completes; a tool call prints when it starts and its result when it completes."""
    kind, subtype = event.get("type"), event.get("subtype")
    if kind == "system" and subtype == "init":
        return [("flo", f"session {event.get('session_id')} · model {event.get('model')} · "
                        f"cwd {event.get('cwd')}")]
    if kind == "thinking":
        if subtype == "delta":
            state["thinking"] = state.get("thinking", "") + (event.get("text") or "")
            return []
        text, state["thinking"] = state.get("thinking", "").strip(), ""
        return [("think", text)] if text else []
    if kind == "tool_call":
        name, call = next(iter((event.get("tool_call") or {}).items()), ("tool", {}))
        name = name.removesuffix("ToolCall")
        if subtype == "started":
            arguments = json.dumps(call.get("args") or {}, indent=1, ensure_ascii=False)
            return [("call", f"{name}\n{arguments}")]
        result = call.get("result") or {}
        role = "error" if "error" in result else "result"
        body = json.dumps(result.get("error") or result.get("success") or result,
                          indent=1, ensure_ascii=False)
        return [(role, f"{name}\n{body}")]
    if kind == "assistant":
        return [("agent", b["text"].strip()) for b in (event.get("message") or {}).get("content") or []
                if b.get("type") == "text" and b.get("text", "").strip()]
    return []
