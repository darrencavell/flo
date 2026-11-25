"""Claude Code: transcripts in ~/.claude/projects/<cwd-slug>/<session>.jsonl, and `claude -p`."""
import json
import re
from pathlib import Path

from . import Session, Turn, is_ui_command

NAME = "claude"
BINARY = "claude"
PROJECTS = Path.home() / ".claude" / "projects"
READ_TOOLS = "Read,Grep,Glob,Bash"
WRITE_TOOLS = READ_TOOLS + ",Edit,Write"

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


# --- running ---------------------------------------------------------------------------------

def run_command(prompt, write, model, resume, add_dirs):
    """Read-only comes from the tool list (no Edit/Write), not from an instruction, and from loading
    no MCP servers: --tools only limits built-in tools, and an MCP tool can write (post to Lark,
    edit a Jira issue). Permission mode "auto" keeps Claude Code's own classifier in play."""
    command = ["claude", "-p", prompt, "--permission-mode", "auto",
               "--tools", WRITE_TOOLS if write else READ_TOOLS,
               "--output-format", "stream-json", "--verbose"]
    if not write:
        command += ["--strict-mcp-config"]   # with no --mcp-config: no MCP servers at all
    if model:
        command += ["--model", model]
    if resume:
        command += ["--resume", resume]
    if add_dirs:
        command += ["--add-dir", *add_dirs]   # one flag, many values: a repeated flag keeps only the last
    return command


def summary_command(prompt, model):
    command = ["claude", "-p", prompt, "--tools", "", "--no-session-persistence"]
    return command + (["--model", model] if model else [])


def tool_arguments(arguments):
    return "\n".join(f"  {key}: {value if isinstance(value, str) else json.dumps(value)}"
                     for key, value in (arguments or {}).items())


def stream_lines(event, state):
    """(role, text) pairs for one stream-json event, untruncated. `state` carries tool names across
    events, so a result can say which tool it came from."""
    kind = event.get("type")
    if kind == "system" and event.get("subtype") == "init":
        return [("flo", f"session {event.get('session_id')} · model {event.get('model')} · "
                        f"{len(event.get('tools') or [])} tools · cwd {event.get('cwd')}")]
    if kind not in ("assistant", "user"):
        return []
    tool_names = state.setdefault("tool_names", {})
    lines = []
    for block in (event.get("message") or {}).get("content") or []:
        block_type = block.get("type")
        if block_type == "text" and block.get("text", "").strip() and kind == "assistant":
            lines.append(("agent", block["text"].strip()))
        elif block_type == "thinking" and block.get("thinking", "").strip():
            lines.append(("think", block["thinking"].strip()))
        elif block_type == "tool_use":
            tool_names[block.get("id")] = block.get("name")
            arguments = tool_arguments(block.get("input"))
            lines.append(("call", block.get("name") + (f"\n{arguments}" if arguments else "")))
        elif block_type == "tool_result":
            name = tool_names.get(block.get("tool_use_id"), "tool")
            body = block_text(block.get("content"))
            role = "error" if block.get("is_error") else "result"
            lines.append((role, name + (f"\n{body}" if body else " (no output)")))
    return lines
