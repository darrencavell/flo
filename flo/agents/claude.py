"""Claude Code: transcripts in ~/.claude/projects/<cwd-slug>/<session>.jsonl, and `claude -p` for summaries."""
import json
import re
from pathlib import Path

from . import Session, Turn, is_ui_command

NAME = "claude"
PROJECTS = Path.home() / ".claude" / "projects"
# Claude Code's built-in tools.
TOOLS = {"Bash": "shell", "Read": "read", "Write": "write", "Edit": "edit", "MultiEdit": "edit",
         "Grep": "search", "Glob": "search", "Agent": "agent", "Task": "agent"}

COMMAND_TAGS = re.compile(
    r"<command-name>([^<]+)</command-name>\s*(?:<command-message>[^<]*</command-message>\s*)?"
    r"(?:<command-args>([^<]*)</command-args>)?", re.S)


# --- capture ---------------------------------------------------------------------------------

def transcript_paths():
    """Main sessions only. Subagent transcripts (<session>/subagents/) already surface in their
    parent's tool results."""
    return sorted(PROJECTS.glob("*/*.jsonl")) if PROJECTS.is_dir() else []


def owns(path):
    return PROJECTS in path.parents


def human_text(text):
    """What the human typed, or None for harness noise. A skill invocation comes back as
    `/name args`; one of Claude Code's own UI commands comes back as None, since driving the harness
    is not something the session was about."""
    text = text.strip()
    if not text:
        return None
    command = COMMAND_TAGS.search(text)
    if command:
        name = command.group(1).lstrip("/").strip()
        if is_ui_command(name):
            return None
        return f"/{name} {command.group(2) or ''}".strip()
    if text.startswith("<") or "system-reminder" in text[:200]:
        return None
    if text.startswith(("(Re-invocation of ", "Base directory for this skill:")):
        return None
    return text


def block_text(content):
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content
                         if isinstance(b, dict) and b.get("type") == "text").strip()
    return ""


def read_session(path):
    session = Session(NAME, Path(path).stem, Path(path))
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
            kind = record.get("type")
            if kind == "ai-title":
                session.title = record.get("aiTitle") or session.title
                continue
            if kind not in ("user", "assistant") or record.get("isSidechain"):
                continue
            session.cwd = session.cwd or record.get("cwd") or ""   # where it started, not where it drifted
            branch = record.get("gitBranch") or ""
            if branch and branch != "HEAD":
                session.branch = branch
            timestamp = record.get("timestamp", "")
            content = (record.get("message") or {}).get("content")
            blocks = content if isinstance(content, list) else [{"type": "text", "text": content or ""}]
            for block in blocks:
                if not isinstance(block, dict):
                    continue
                block_type = block.get("type")
                if block_type == "text" and kind == "user":
                    text = None if record.get("isMeta") else human_text(block.get("text") or "")
                    if text:
                        session.turns.append(Turn("you", text, timestamp))
                elif block_type == "text" and (block.get("text") or "").strip():
                    session.turns.append(Turn("agent", block["text"].strip(), timestamp))
                elif block_type == "thinking" and (block.get("thinking") or "").strip():
                    session.turns.append(Turn("think", block["thinking"].strip(), timestamp))
                elif block_type == "tool_use":
                    session.turns.append(Turn("call", block.get("name") or "tool", timestamp,
                                              block.get("id") or "", block.get("input") or {}))
                elif block_type == "tool_result":
                    role = "error" if block.get("is_error") else "result"
                    session.turns.append(Turn(role, block_text(block.get("content")), timestamp,
                                              block.get("tool_use_id") or ""))
    return session


# --- summaries -----------------------------------------------------------------------------

def summary_command(prompt, model):
    command = ["claude", "-p", prompt, "--tools", "", "--no-session-persistence"]
    return command + (["--model", model] if model else [])
