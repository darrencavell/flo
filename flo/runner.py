"""Runs an agent headless (claude -p, cursor-agent -p) with a live, role-tagged stream to the
terminal and to a trace file, and loops on NEED_INPUT so a question the model cannot answer reaches
the human instead of a guess.
"""
import json
import queue
import re
import shutil
import subprocess
import threading
import time

from . import terminal
from .terminal import log_line

# The first line of every prompt flo sends. `flo sync` skips sessions that start with it, because
# flo records its own runs and would otherwise capture them twice.
PROMPT_MARK = "[flo]"

HEARTBEAT_SECONDS = 15

NEED_INPUT_RULE = (
    "If completing this needs a decision only a human can make (ambiguous scope, a destructive or "
    "irreversible choice, missing access, anything you would otherwise have to guess), do not guess. "
    "End your entire response with a final line of exactly: NEED_INPUT: <your question>")


def run_agent(agent, prompt, cwd, write, add_dirs, trace_path, model, resume=None, timeout=1200):
    """One headless call to `agent` (a flo.agents module). Returns (text, error, session_id).

    Reader threads feed a queue that is polled once a second, so a stuck child cannot block past
    `timeout`, and a quiet stretch prints a heartbeat instead of looking like a hang. stdin is
    /dev/null, so a permission prompt fails fast instead of waiting on input nobody can see.
    How a call is kept read-only is the agent module's business (see its run_command)."""
    prompt = f"{PROMPT_MARK}\n{prompt}"
    if not shutil.which(agent.BINARY):
        return None, f"{agent.BINARY} is not on PATH (agent {agent.NAME})", None
    command = agent.run_command(prompt, write, model, resume, add_dirs)

    with open(trace_path, "a") as trace:
        log_line(f"prompt ({len(prompt)} chars, {agent.NAME}, model {model or 'default'}):\n{prompt}",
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
        result, stderr, open_streams, stream_state = None, [], {"out", "err"}, {}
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
                for role, text in agent.stream_lines(event, stream_state):
                    log_line(text, trace, role=role)
                if event.get("type") == "result":
                    result = event

        child.wait(timeout=5)
        stderr_text = "".join(stderr).strip()
        if result is None:
            error = stderr_text or f"{agent.BINARY} exited without producing a result"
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


def run_until_answered(agent, prompt, cwd, write, add_dirs, trace_path, model, on_answer, assets,
                       max_rounds=4):
    """run_agent, looping on a trailing NEED_INPUT line: ask the human, then --resume the same
    session with the answer so the investigation so far is not paid for twice. `on_answer` records
    each exchange right away, so it survives a run that later fails. Returns (text, error)."""
    next_prompt, session_id = prompt, None
    for _ in range(max_rounds):
        text, error, session_id = run_agent(agent, next_prompt, cwd, write, add_dirs, trace_path,
                                            model, resume=session_id)
        if text is None:
            return None, error
        need = re.search(r"(?:^|\n)NEED_INPUT:\s*(.+)\s*\Z", text)
        if not need:
            return text, None
        question = need.group(1).strip()
        answer = terminal.ask_human(question, assets)
        with open(trace_path, "a") as trace:
            log_line(f"NEED_INPUT: {question}", trace, role="agent")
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
