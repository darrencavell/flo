"""Summaries: one headless model call per finished session, through the configured agent.

The daily pass (`flo sync --daily`) summarises sessions that have been idle for IDLE_BEFORE_SUMMARY
and changed within SUMMARY_MAX_AGE. The model call runs outside the repo lock, so a slow summary
never blocks an agent's Stop hook; the result is written and committed under it.
"""
import re
import subprocess
import time
from pathlib import Path

from . import agents, config, record, render
from .sync import PROMPT_MARK, in_data, load_state, save_state

IDLE_BEFORE_SUMMARY = 30 * 60      # seconds without new turns before a session counts as finished
SUMMARY_MAX_AGE = 3 * 24 * 3600    # older history is never summarised; resuming it makes it new
MAX_TRIES = 3                      # model calls per session and job, until its transcript changes
SUMMARY_INPUT_CHARS = 150_000      # the rendered transcript is cut from the middle past this
TITLE_WORDS = 7                    # words in the title line of a session.md


def split_trailer(text, key, fallback):
    """Splits a trailing `KEY: value` line off the model's output. Returns (body, value), with
    `fallback` as the value when the line is missing, so nothing depends on the contract holding."""
    found = re.search(rf"(?:^|\n){key}:\s*(.+?)\s*\Z", text, re.S)
    if not found:
        return text.strip(), fallback
    return text[:found.start()].strip(), " ".join(found.group(1).split())


def call_model(prompt, model):
    """One headless call through the configured agent, for a summary. Returns the text or None.
    Never run under the repo lock: a slow model call must not block an agent's Stop hook."""
    agent = agents.named(config.get("agent"))
    if not agent or not getattr(agent, "RUNNABLE", True):
        return None
    try:
        result = subprocess.run(agent.summary_command(prompt, model), capture_output=True,
                                text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 and result.stdout.strip() else None


SUMMARY_PROMPT = """{mark}
Summarise this coding-agent session for someone resuming the work later. Output markdown only:

First line: one sentence, under 100 characters, saying what was concluded or changed (not the topic).
Then a blank line, then short sections, each only if it has content:
**Decisions**, **Open questions**, **Files touched**, **Commands worth rerunning**.

Keep it under 250 words. End with one line `TITLE: <at most {words} words naming what the session was
about>`. The transcript:

{transcript}"""


def summarise_text(transcript):
    """(summary, title) for a rendered session, or None. The title is at most TITLE_WORDS words."""
    if len(transcript) > SUMMARY_INPUT_CHARS:
        half = SUMMARY_INPUT_CHARS // 2
        transcript = transcript[:half] + "\n\n[... middle of the session left out ...]\n\n" + transcript[-half:]
    answer = call_model(SUMMARY_PROMPT.format(mark=PROMPT_MARK, words=TITLE_WORDS,
                                              transcript=transcript),
                        config.get("summary_model"))
    if not answer:
        return None
    summary, title = split_trailer(answer, "TITLE", None)
    title = " ".join((title or record.headline(summary)).split()[:TITLE_WORDS])
    return (summary, title) if summary else None


def count_try(key, job):
    """Counts one model call against a session before it is made, so a call that keeps failing stops
    after MAX_TRIES. sync() drops the count when the transcript changes."""
    with record.locked():
        current = load_state()
        if key in current:
            current[key][job] = current[key].get(job, 0) + 1
            save_state(current)


def summarise(quiet=False):
    """Summarises finished sessions (idle for IDLE_BEFORE_SUMMARY, changed within SUMMARY_MAX_AGE)
    whose summary is missing or older than their transcript, newest first. The model call runs
    outside the lock, so a slow summary never blocks an agent's Stop hook.

    The summary's own TITLE: becomes the session's heading and its index line — better than the first
    prompt it was named from. The folder keeps the name it was minted with: a folder that renamed
    itself every time a title improved would break every path already written down."""
    with record.locked():
        state = load_state()
    now = time.time()
    due = sorted(((key, entry) for key, entry in state.items()
                  if entry.get("file") and IDLE_BEFORE_SUMMARY < now - entry["mtime"] < SUMMARY_MAX_AGE
                  and entry.get("summarised_mtime") != entry["mtime"]
                  and entry.get("summary_tries", 0) < MAX_TRIES),
                 key=lambda item: item[1]["mtime"], reverse=True)
    done = 0
    for key, entry in due:
        path = in_data(entry["file"])
        if not path.exists() or not record.writable(path):
            continue
        count_try(key, "summary_tries")
        result = summarise_text(path.read_text())
        if not result:
            continue
        summary, title = result
        reader = agents.owner_of(key)
        session = (reader.read_session(Path(key)) if reader and Path(key).is_file()
                   else render.recorded_session(path))
        if not session:
            continue
        with record.locked():
            current = load_state()
            entry = current.setdefault(key, entry)
            path = in_data(entry["file"])
            if session.turns is None:
                # The source is gone, so the turns cannot be re-rendered: patch the file in place.
                path.write_text(render.replace_summary(path.read_text(), summary, title))
            else:
                path.write_text(render.render(session, summary, title))
            entry["summarised_mtime"], entry["title"] = entry["mtime"], title
            save_state(current)
            record.forget()
            index = record.write_index()
            record.commit([path, *([index] if index else [])],
                          f"flo sync: summary for {path.parent.name}")
        done += 1
    if done and not quiet:
        print(f"flo sync: {done} summary(ies) written")
    return done
