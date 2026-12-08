"""Antigravity CLI (`agy`, Gemini Enterprise): transcripts in
~/.gemini/antigravity-cli/brain/<conversation>/.system_generated/logs/transcript_full.jsonl.

One JSON step per line. A USER_INPUT step wraps the prompt in <USER_REQUEST>, a PLANNER_RESPONSE
carries the reply and any tool_calls, and the steps after it hold the tool output. The transcript
has no cwd: that is the conversation's workspace in conversation_summaries.db.

Capture only. The sibling transcript.jsonl double-quotes string arguments, so the _full one is read.
"""
import contextlib
import json
import re
import sqlite3
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import Session, Turn, bare_ui_command

NAME = "antigravity"
# Antigravity's tool names; read_file and run_command are seen in a fixture, the rest are inferred.
TOOLS = {"run_command": "shell", "read_file": "read", "view_file": "read", "write_to_file": "write",
         "replace_file_content": "edit", "grep_search": "search", "find_by_name": "search"}
RUNNABLE = False
HOME = Path.home() / ".gemini" / "antigravity-cli"
BRAIN = HOME / "brain"
SUMMARIES = HOME / "conversation_summaries.db"
TRANSCRIPT = Path(".system_generated") / "logs" / "transcript_full.jsonl"
REQUEST_TAG = re.compile(r"<USER_REQUEST>(.*?)</USER_REQUEST>", re.S)
STEP_TIMES = re.compile(r"\A(?:(?:Created|Completed) At: .*\n)+")


def conversations():
    """conversation id -> (workspace uris, parent id) from agy's own index, or {} when it is
    missing or locked."""
    try:
        # `with connect()` alone commits but never closes, and leaks the handle until GC.
        with contextlib.closing(sqlite3.connect(f"file:{SUMMARIES}?mode=ro", uri=True)) as db:
            rows = db.execute("select conversation_id, workspace_uris, parent_conversation_id "
                              "from conversation_summaries").fetchall()
    except sqlite3.Error:
        return {}
    return {conversation: (workspaces, parent) for conversation, workspaces, parent in rows}


def transcript_paths():
    """Main conversations only: a subagent's conversation has a parent in the index."""
    if not BRAIN.is_dir():
        return []
    known = conversations()
    return sorted(p for p in BRAIN.glob(f"*/{TRANSCRIPT}")
                  if not known.get(p.parents[2].name, ("", ""))[1])


def owns(path):
    return BRAIN in path.parents


def workspace(conversation):
    """The first workspace of a conversation as a path, or "" when the index does not have it."""
    try:
        uris = json.loads(conversations().get(conversation, ("[]", ""))[0] or "[]")
    except ValueError:
        return ""
    return unquote(urlparse(uris[0]).path) if uris else ""


def human_text(text):
    """The <USER_REQUEST> part of a prompt, without the time and settings notes agy appends, or
    None for a message that is only harness context or one of agy's own UI commands."""
    request = REQUEST_TAG.search(text)
    text = request.group(1).strip() if request else text.strip()
    if not text or (not request and text.startswith("<")):
        return None
    return None if bare_ui_command(text) else text


def read_session(path):
    path = Path(path)
    conversation = path.parents[2].name
    session = Session(NAME, conversation, path, cwd=workspace(conversation))
    try:
        handle = open(path, errors="replace")
    except OSError:
        return None
    pending = []    # ids of the last response's calls not yet answered, oldest first
    with handle:
        for raw in handle:
            try:
                step = json.loads(raw)
            except json.JSONDecodeError:
                continue
            timestamp = step.get("created_at", "")
            kind = step.get("type")
            content = (step.get("content") or "").strip()
            if kind == "USER_INPUT":
                pending = []
                prompt = human_text(content)
                if prompt:
                    session.turns.append(Turn("you", prompt, timestamp))
            elif kind == "PLANNER_RESPONSE":
                if content:
                    session.turns.append(Turn("agent", content, timestamp))
                # agy gives a call no id, but answers a response's calls with one GENERIC step
                # each, in order, so the position is the id.
                pending = []
                for number, call in enumerate(step.get("tool_calls") or []):
                    pending.append(f"{step.get('step_index')}:{number}")
                    session.turns.append(Turn("call", call.get("name") or "tool", timestamp,
                                              pending[-1], call.get("args") or {}))
            elif content:
                role = "error" if "ERROR" in f"{kind} {step.get('status')}" else "result"
                answers = pending.pop(0) if kind == "GENERIC" and pending else ""
                session.turns.append(Turn(role, STEP_TIMES.sub("", content).strip(), timestamp,
                                          answers))
    return session
