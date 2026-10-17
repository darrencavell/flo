"""Reads Claude Code session transcripts (~/.claude/projects/<cwd-slug>/<session>.jsonl).

This is the only module that knows Claude's transcript format. A reader for another agent is a
sibling module with the same two functions: `transcript_paths()` and `read_session(path)`.
"""
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

AGENT = "claude"
PROJECTS = Path.home() / ".claude" / "projects"

COMMAND_TAGS = re.compile(
    r"<command-name>([^<]+)</command-name>\s*(?:<command-message>[^<]*</command-message>\s*)?"
    r"(?:<command-args>([^<]*)</command-args>)?", re.S)


@dataclass
class Turn:
    role: str          # you, claude, think, call, result, error
    text: str
    timestamp: str


@dataclass
class Session:
    agent: str
    session_id: str
    source: Path
    cwd: str = ""
    branch: str = ""
    title: str = ""
    turns: list = field(default_factory=list)

    @property
    def started(self):
        return self.turns[0].timestamp if self.turns else ""

    @property
    def ended(self):
        return self.turns[-1].timestamp if self.turns else ""

    @property
    def prompts(self):
        return [turn.text for turn in self.turns if turn.role == "you"]


def transcript_paths():
    """Main-session transcripts only. Subagent transcripts live in <session>/subagents/ and are
    summarised inside their parent's tool results already."""
    return sorted(PROJECTS.glob("*/*.jsonl")) if PROJECTS.is_dir() else []


def human_text(text):
    """What the human typed, or None for harness noise (system reminders, hook output, caveats).
    A slash command comes back as `/name args`."""
    text = text.strip()
    if not text:
        return None
    command = COMMAND_TAGS.search(text)
    if command:
        return f"/{command.group(1).lstrip('/')} {command.group(2) or ''}".strip()
    if text.startswith("<") or "system-reminder" in text[:200]:
        return None
    if text.startswith("(Re-invocation of ") or text.startswith("Base directory for this skill:"):
        return None
    return text


def result_text(content):
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content
                         if isinstance(b, dict) and b.get("type") == "text").strip()
    return ""


def read_session(path):
    """The session in `path`, or None when it is unreadable."""
    session = Session(AGENT, Path(path).stem, Path(path))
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
                    if record.get("isMeta"):
                        continue
                    text = human_text(block.get("text") or "")
                    if text:
                        session.turns.append(Turn("you", text, timestamp))
                elif block_type == "text" and (block.get("text") or "").strip():
                    session.turns.append(Turn("claude", block["text"].strip(), timestamp))
                elif block_type == "thinking" and (block.get("thinking") or "").strip():
                    session.turns.append(Turn("think", block["thinking"].strip(), timestamp))
                elif block_type == "tool_use":
                    arguments = json.dumps(block.get("input") or {}, indent=1, ensure_ascii=False)
                    session.turns.append(Turn("call", f"{block.get('name')}\n{arguments}", timestamp))
                elif block_type == "tool_result":
                    role = "error" if block.get("is_error") else "result"
                    session.turns.append(Turn(role, result_text(block.get("content")), timestamp))
    return session
