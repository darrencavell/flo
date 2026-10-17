"""Runs `claude -p` with a live, role-tagged stream to the terminal and to a trace file, and loops
on NEED_INPUT so a question the model cannot answer reaches the human instead of a guess.
"""
import json
import os
import queue
import re
import subprocess
import threading
import time

from . import terminal
from .terminal import log_line

# The first line of every prompt flo sends. `flo sync` skips sessions that start with it, because
# flo records its own runs and would otherwise capture them twice.
PROMPT_MARK = "[flo]"

MODEL = os.environ.get("FLO_MODEL", "").strip()   # unset: whatever `claude` defaults to
READ_TOOLS = ["Read", "Grep", "Glob", "Bash"]
WRITE_TOOLS = READ_TOOLS + ["Edit", "Write"]
HEARTBEAT_SECONDS = 15

NEED_INPUT_RULE = (
    "If completing this needs a decision only a human can make (ambiguous scope, a destructive or "
    "irreversible choice, missing access, anything you would otherwise have to guess), do not guess. "
    "End your entire response with a final line of exactly: NEED_INPUT: <your question>")


def tool_arguments(arguments):
    return "\n".join(f"  {key}: {value if isinstance(value, str) else json.dumps(value)}"
                     for key, value in (arguments or {}).items())


def tool_result_text(content):
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict)).strip()
    return "" if content is None else json.dumps(content)


def stream_lines(event, tool_names):
    """(role, text) pairs for one stream-json event, untruncated. `tool_names` maps tool_use_id to
    the tool's name across events, so a result can say which tool it came from."""
    kind = event.get("type")
    if kind == "system" and event.get("subtype") == "init":
        return [("flo", f"session {event.get('session_id')} · model {event.get('model')} · "
                        f"{len(event.get('tools') or [])} tools · cwd {event.get('cwd')}")]
    if kind not in ("assistant", "user"):
        return []
    lines = []
    for block in (event.get("message") or {}).get("content") or []:
        block_type = block.get("type")
        if block_type == "text" and block.get("text", "").strip():
            lines.append(("claude", block["text"].strip()))
        elif block_type == "thinking" and block.get("thinking", "").strip():
            lines.append(("think", block["thinking"].strip()))
        elif block_type == "tool_use":
            tool_names[block.get("id")] = block.get("name")
            arguments = tool_arguments(block.get("input"))
            lines.append(("call", block.get("name") + (f"\n{arguments}" if arguments else "")))
        elif block_type == "tool_result":
            name = tool_names.get(block.get("tool_use_id"), "tool")
            body = tool_result_text(block.get("content"))
            role = "error" if block.get("is_error") else "result"
            lines.append((role, name + (f"\n{body}" if body else " (no output)")))
    return lines


def run_claude(prompt, cwd, tools, add_dirs, trace_path, resume=None, timeout=1200):
    """One `claude -p` call. Returns (text, error, session_id).

    Reader threads feed a queue that is polled once a second, so a stuck child cannot block past
    `timeout`, and a quiet stretch prints a heartbeat instead of looking like a hang. stdin is
    /dev/null, so a permission prompt fails fast instead of waiting on input nobody can see.
    Permission mode "auto" keeps Claude Code's own classifier in play; the tool list is what makes
    a read-only call read-only."""
    prompt = f"{PROMPT_MARK}\n{prompt}"
    command = ["claude", "-p", prompt, "--permission-mode", "auto", "--tools", ",".join(tools),
               "--output-format", "stream-json", "--verbose"]
    if MODEL:
        command += ["--model", MODEL]
    if resume:
        command += ["--resume", resume]
    if add_dirs:
        command += ["--add-dir", *add_dirs]   # one flag, many values: a repeated flag keeps only the last

    with open(trace_path, "a") as trace:
        log_line(f"prompt ({len(prompt)} chars, model {MODEL or 'default'}):\n{prompt}",
                 trace, quiet=True)
        child = subprocess.Popen(command, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True, bufsize=1)
        lines = queue.Queue()

        def pump(stream, tag):
            for line in stream:
                lines.put((tag, line))
            lines.put((tag, None))

        for stream, tag in ((child.stdout, "out"), (child.stderr, "err")):
            threading.Thread(target=pump, args=(stream, tag), daemon=True).start()

        started = time.monotonic()
        next_heartbeat = started + HEARTBEAT_SECONDS
        result, stderr, open_streams, tool_names = None, [], {"out", "err"}, {}
        while open_streams:
            now = time.monotonic()
            if now - started > timeout:
                child.kill()
                log_line(f"timed out after {timeout}s, killed\n{''.join(stderr)}".strip(),
                         trace, role="error")
                return None, f"timed out after {timeout}s (trace: {trace_path})", None
            try:
                tag, line = lines.get(timeout=1)
            except queue.Empty:
                if now >= next_heartbeat:
                    log_line(f"... still working ({int(now - started)}s)", trace)
                    next_heartbeat = now + HEARTBEAT_SECONDS
                continue
            next_heartbeat = time.monotonic() + HEARTBEAT_SECONDS
            if line is None:
                open_streams.discard(tag)
            elif tag == "err":
                stderr.append(line)
                log_line(f"stderr: {line.rstrip()}", trace, quiet=True)
            elif line.strip():
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                for role, text in stream_lines(event, tool_names):
                    log_line(text, trace, role=role)
                if event.get("type") == "result":
                    result = event

        child.wait(timeout=5)
        stderr_text = "".join(stderr).strip()
        if result is None:
            error = stderr_text or "claude exited without producing a result"
            log_line(f"exit {child.returncode}: {error}", trace, role="error")
            return None, error, None
        session_id = result.get("session_id")
        if result.get("is_error"):
            parts = [str(result.get("subtype", "error"))]
            if result.get("permission_denials"):
                parts.append(f"permission denials: {json.dumps(result['permission_denials'], indent=2)}")
            if (result.get("result") or "").strip():
                parts.append(result["result"].strip())
            if stderr_text:
                parts.append(f"stderr:\n{stderr_text}")
            error = "\n".join(parts)
            log_line(error, trace, role="error")
            return None, error, session_id
        text = (result.get("result") or "").strip()
        log_line(f"done ({len(text)} chars)", trace)
        return text, None, session_id


def run_until_answered(prompt, cwd, tools, add_dirs, trace_path, on_answer, assets, max_rounds=4):
    """run_claude, looping on a trailing NEED_INPUT line: ask the human, then --resume the same
    session with the answer so the investigation so far is not paid for twice. `on_answer` records
    each exchange right away, so it survives a run that later fails. Returns (text, error)."""
    next_prompt, session_id = prompt, None
    for _ in range(max_rounds):
        text, error, session_id = run_claude(next_prompt, cwd, tools, add_dirs, trace_path,
                                             resume=session_id)
        if text is None:
            return None, error
        need = re.search(r"(?:^|\n)NEED_INPUT:\s*(.+)\s*\Z", text)
        if not need:
            return text, None
        question = need.group(1).strip()
        answer = terminal.ask_human(question, assets)
        with open(trace_path, "a") as trace:
            log_line(f"NEED_INPUT: {question}", trace, role="claude")
            log_line(answer, trace, role="you")
        on_answer(question, answer)
        next_prompt = f"Your answer: {answer}\n\nContinue the task using this answer."
        if "assets/" in answer:
            next_prompt += " An `assets/...` path in it is a real file relative to your cwd: Read it."
    return None, f"still asking after {max_rounds} rounds, giving up rather than looping"


def split_trailer(text, key, fallback):
    """Splits a trailing `KEY: value` line off the model's output. Returns (body, value), with
    `fallback` as the value when the line is missing, so nothing depends on the contract holding."""
    found = re.search(rf"(?:^|\n){key}:\s*(.+?)\s*\Z", text, re.S)
    if not found:
        return text.strip(), fallback
    return text[:found.start()].strip(), " ".join(found.group(1).split())
