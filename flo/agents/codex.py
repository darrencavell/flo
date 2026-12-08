"""OpenAI Codex CLI: transcripts in ~/.codex/sessions/<YYYY>/<MM>/<DD>/rollout-<time>-<id>.jsonl.

Capture only. Written from Codex's published rollout format; Codex was not installed on this machine
when it was written, so check the first synced Codex session after installing it.
"""
import json
from pathlib import Path

from . import Session, Turn, bare_ui_command

NAME = "codex"
# `shell` in older rollouts, `exec_command` in newer ones. apply_patch takes a raw patch string,
# which render.call_lines() shows as a diff.
TOOLS = {"shell": "shell", "exec_command": "shell"}
RUNNABLE = False
SESSIONS = Path.home() / ".codex" / "sessions"


def transcript_paths():
    return sorted(SESSIONS.rglob("rollout-*.jsonl")) if SESSIONS.is_dir() else []


def owns(path):
    return SESSIONS in path.parents


def human_text(text):
    """Codex sends AGENTS.md and environment context as user messages too; skip those, and skip its
    own UI commands, which drive the harness rather than the work."""
    text = text.strip()
    if not text or text.startswith("<") or text.startswith("# AGENTS.md instructions"):
        return None
    return None if bare_ui_command(text) else text


def arguments_of(raw):
    """function_call.arguments is a JSON string; custom_tool_call.input (apply_patch) is raw text."""
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return str(raw or "")


def output_text(output):
    """function_call_output.output is a string, sometimes JSON carrying an `output` field."""
    try:
        parsed = json.loads(output)
    except (TypeError, ValueError):
        return str(output or "")
    return str(parsed.get("output", output)) if isinstance(parsed, dict) else str(output)


def read_session(path):
    path = Path(path)
    uuid_from_name = "-".join(path.stem.split("-")[-5:])   # rollout-<time>-<uuid>; session_meta wins
    session = Session(NAME, uuid_from_name, path)
    try:
        handle = open(path, errors="replace")
    except OSError:
        return None
    with handle:
        for raw in handle:
            try:
                record = json.loads(raw)
            except json.JSONDecodeError:
                continue
            timestamp = record.get("timestamp", "")
            payload = record.get("payload") or {}
            kind = record.get("type")
            if kind == "session_meta":
                session.session_id = payload.get("id") or session.session_id
                session.cwd = payload.get("cwd") or session.cwd
                session.branch = (payload.get("git") or {}).get("branch") or session.branch
                continue
            if kind != "response_item":
                continue
            item = payload.get("type")
            if item == "message":
                for block in payload.get("content") or []:
                    text = block.get("text") or ""
                    if payload.get("role") == "user":
                        prompt = human_text(text)
                        if prompt:
                            session.turns.append(Turn("you", prompt, timestamp))
                    elif payload.get("role") == "assistant" and text.strip():
                        session.turns.append(Turn("agent", text.strip(), timestamp))
            elif item == "reasoning":
                text = "\n".join(s.get("text", "") for s in payload.get("summary") or []).strip()
                if text:
                    session.turns.append(Turn("think", text, timestamp))
            elif item in ("function_call", "custom_tool_call"):
                arguments = arguments_of(payload.get("arguments", payload.get("input")))
                session.turns.append(Turn("call", payload.get("name") or "tool", timestamp,
                                          payload.get("call_id") or "", arguments))
            elif item == "local_shell_call":
                session.turns.append(Turn("call", "shell", timestamp, payload.get("call_id") or "",
                                          payload.get("action") or {}))
            elif item in ("function_call_output", "custom_tool_call_output"):
                session.turns.append(Turn("result", output_text(payload.get("output")), timestamp,
                                          payload.get("call_id") or ""))
    return session
