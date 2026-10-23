"""`flo sync`: copies every agent session (Claude, Cursor, Codex) into the repo, files it under its
ticket, and later adds a summary. Runs from launchd every 5 minutes for every agent, and from the
Claude and Cursor Stop hooks for an instant copy.

Parallel safe: a session only ever writes its own transcript file, and every shared write (a
ticket's context.md, the journal, the sync state) plus the commit happens under the repo lock.
"""
import collections
import datetime as dt
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import agents, config, record
from .runner import PROMPT_MARK

MAX_RESULT_BYTES = 64 * 1024       # per tool result, so one stray `cat` of a log stays reasonable
IDLE_BEFORE_SUMMARY = 30 * 60      # seconds without new turns before a session counts as finished
SUMMARIES_PER_RUN = 10
SUMMARY_INPUT_CHARS = 150_000      # the rendered transcript is cut from the middle past this
SUMMARY_PENDING = "_Not summarised yet._"


def state_path():
    return record.STATE / "sync-state.json"


def load_state():
    try:
        return json.loads(state_path().read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(state):
    record.ensure_state_dir()
    state_path().write_text(json.dumps(state, indent=1, sort_keys=True))


def local_time(timestamp):
    try:
        return dt.datetime.fromisoformat(timestamp.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return dt.datetime.now().astimezone()


# --- routing -------------------------------------------------------------------------------

def route(session):
    """The ticket a session belongs to, or None. In order: its cwd is inside a ticket folder, its
    git branch names a ticket, or the ticket its prompts mention most. A prompt mention is an id
    with a known prefix, or the literal name of an existing ticket folder."""
    from_cwd = record.ticket_from_cwd(session.cwd) if session.cwd else None
    if from_cwd:
        return from_cwd
    from_branch = record.ticket_from_branch(session.branch)
    if from_branch:
        return from_branch
    prefixes = record.known_prefixes()
    folder_names = [name for name in record.ticket_names() if not record.TICKET_ID.fullmatch(name)]
    mentions = collections.Counter()
    for prompt in session.prompts:
        if prompt.startswith(PROMPT_MARK):
            continue
        mentions.update(record.ticket_ids_in(prompt, prefixes))
        mentions.update(name for name in folder_names if re.search(rf"\b{re.escape(name)}\b", prompt))
    return mentions.most_common(1)[0][0] if mentions else None


# --- rendering --------------------------------------------------------------------------------

def fence(text, info=""):
    """A code fence longer than any backtick run inside, so a transcript can never break out of it."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    ticks = "`" * max(3, longest + 1)
    return f"{ticks}{info}\n{text}\n{ticks}"


def session_file(session):
    started = local_time(session.started)
    return (record.SESSIONS / session.agent / started.strftime("%Y-%m")
            / f"{started:%Y-%m-%d}-{session.session_id[:8]}.md")


def session_title(session):
    return record.headline(session.title or (session.prompts or ["untitled session"])[0])


def existing_summary(path):
    if not path.exists():
        return SUMMARY_PENDING
    found = re.search(r"^## Summary\n\n(.*?)\n\n## Transcript\n", path.read_text(), re.S | re.M)
    return found.group(1).strip() if found else SUMMARY_PENDING


def render(session, ticket, summary):
    lines = [
        "---",
        f"agent: {session.agent}",
        f"session: {session.session_id}",
        f"cwd: {session.cwd}",
        f"branch: {session.branch or '-'}",
        f"ticket: {ticket or '-'}",
        f"started: {local_time(session.started).isoformat(timespec='seconds')}",
        f"ended: {local_time(session.ended).isoformat(timespec='seconds')}",
        f"source: {session.source}",
        "---",
        "",
        f"# {session_title(session)}",
        "",
        "## Summary",
        "",
        summary,
        "",
        "## Transcript",
        "",
    ]
    for turn in session.turns:
        stamp = local_time(turn.timestamp).strftime("%Y-%m-%d %H:%M")
        text = turn.text
        if len(text.encode()) > MAX_RESULT_BYTES:
            text = (text.encode()[:MAX_RESULT_BYTES].decode(errors="ignore")
                    + f"\n[cut at {MAX_RESULT_BYTES // 1024} KB, full text in {session.source}]")
        if turn.role == "you":
            lines += [f"### you · {stamp}", "", record.quote(text), ""]
        elif turn.role == "agent":
            lines += [f"### {session.agent} · {stamp}", "", text, ""]
        elif turn.role == "think":
            lines += ["<details><summary>thinking</summary>", "", text, "", "</details>", ""]
        elif turn.role == "call":
            name, _, arguments = text.partition("\n")
            lines += [f"**call** `{name}`", "", fence(arguments, "json"), ""]
        else:
            lines += [f"**{turn.role}**", "", fence(text or "(no output)"), ""]
    return "\n".join(lines).rstrip() + "\n"


# --- writing ----------------------------------------------------------------------------------

def session_heading(session, summary_headline=None):
    _, time_of_day = record.now_parts(local_time(session.started))
    return f"{time_of_day} · session · {summary_headline or session_title(session)}"


def session_body(session, path, summary):
    relative = path.relative_to(record.ROOT)
    pointer = f"{session.agent} session, {len(session.prompts)} prompts: `{relative}`"
    if summary == SUMMARY_PENDING:
        return pointer
    return f"{summary.split(chr(10) + chr(10))[0]}\n\n{pointer}"


def add_session_entry(ticket, session, path, summary):
    folder, _ = record.ensure_ticket(ticket)
    context = folder / "context.md"
    date, _ = record.now_parts(local_time(session.started))
    context.write_text(record.add_entry(context.read_text(), date, session_heading(session),
                                        session_body(session, path, summary)))
    return context


def add_journal_line(session, path):
    started = local_time(session.started)
    journal = record.JOURNAL / f"{started:%Y-%m-%d}.md"
    journal.parent.mkdir(parents=True, exist_ok=True)
    text = journal.read_text() if journal.exists() else f"# {started:%Y-%m-%d}\n\n"
    text += f"- {started:%H:%M} · {session.agent} · {session_title(session)} · `{path.relative_to(record.ROOT)}`\n"
    journal.write_text(text)
    return journal


def is_flo_run(session):
    prompts = session.prompts
    return bool(prompts) and prompts[0].startswith(PROMPT_MARK)


def sync(quiet=False):
    """Copies new or grown sessions into the repo and commits them. Returns the number synced."""
    changed_paths, synced = [], 0
    with record.locked():
        state = load_state()
        for reader in agents.ALL:
            for source in reader.transcript_paths():
                stat = source.stat()
                key = str(source)
                seen = state.get(key, {})
                if seen.get("size") == stat.st_size and seen.get("mtime") == stat.st_mtime:
                    continue
                session = reader.read_session(source)
                entry = {"size": stat.st_size, "mtime": stat.st_mtime, **{
                    k: seen[k] for k in ("file", "tickets", "journaled", "summarised_mtime") if k in seen}}
                state[key] = entry
                if not session or not session.prompts or is_flo_run(session):
                    continue
                path = session_file(session)
                ticket = route(session)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(render(session, ticket, existing_summary(path)))
                entry["file"] = str(path.relative_to(record.ROOT))
                changed_paths.append(path)
                tickets = set(entry.get("tickets", []))
                if ticket and ticket not in tickets:
                    changed_paths.append(add_session_entry(ticket, session, path, SUMMARY_PENDING))
                    entry["tickets"] = sorted(tickets | {ticket})
                elif not ticket and not tickets and not entry.get("journaled"):
                    changed_paths.append(add_journal_line(session, path))
                    entry["journaled"] = True
                synced += 1
        save_state(state)
        if changed_paths:
            record.commit(changed_paths, f"flo sync: {synced} session(s)")
    if synced and not quiet:
        print(f"flo sync: {synced} session(s) recorded")
    return synced


# --- summaries --------------------------------------------------------------------------------

SUMMARY_PROMPT = """{mark}
Summarise this coding-agent session for someone resuming the work later. Output markdown only:

First line: one sentence, under 100 characters, saying what was concluded or changed (not the topic).
Then a blank line, then short sections, each only if it has content:
**Decisions**, **Open questions**, **Files touched**, **Commands worth rerunning**.

Keep it under 250 words. The transcript:

{transcript}"""


def summarise_text(transcript):
    if len(transcript) > SUMMARY_INPUT_CHARS:
        half = SUMMARY_INPUT_CHARS // 2
        transcript = transcript[:half] + "\n\n[... middle of the session left out ...]\n\n" + transcript[-half:]
    agent = agents.named(config.get("agent"))
    if not agent or not getattr(agent, "RUNNABLE", True) or not shutil.which(agent.BINARY):
        return None
    prompt = SUMMARY_PROMPT.format(mark=PROMPT_MARK, transcript=transcript)
    try:
        result = subprocess.run(agent.summary_command(prompt, config.get("summary_model")),
                                capture_output=True, text=True, timeout=300, cwd=record.ROOT,
                                stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return None
    summary = result.stdout.strip()
    return summary if result.returncode == 0 and summary else None


def summarise(limit=SUMMARIES_PER_RUN, quiet=False):
    """Summarises finished sessions (idle for IDLE_BEFORE_SUMMARY) whose summary is missing or
    older than their transcript, newest first. The model call runs outside the lock, so a slow
    summary never blocks an agent's Stop hook."""
    with record.locked():
        state = load_state()
    now = time.time()
    due = sorted(((key, entry) for key, entry in state.items()
                  if entry.get("file") and now - entry["mtime"] > IDLE_BEFORE_SUMMARY
                  and entry.get("summarised_mtime") != entry["mtime"]),
                 key=lambda item: item[1]["mtime"], reverse=True)[:limit]
    done = 0
    for key, entry in due:
        path = record.ROOT / entry["file"]
        if not path.exists():
            continue
        summary = summarise_text(path.read_text())
        if not summary:
            continue
        reader = agents.owner_of(key)
        session = reader.read_session(Path(key)) if reader else None
        if not session:
            continue
        with record.locked():
            current = load_state()
            changed = [path]
            path.write_text(render(session, route(session), summary))
            for ticket in entry.get("tickets", []):
                context = record.ticket_dir(ticket) / "context.md"
                updated = record.replace_entry(
                    context.read_text(), str(path.relative_to(record.ROOT)),
                    session_heading(session, record.headline(summary)),
                    session_body(session, path, summary))
                if updated:
                    context.write_text(updated)
                    changed.append(context)
            current.setdefault(key, entry)["summarised_mtime"] = entry["mtime"]
            save_state(current)
            record.commit(changed, f"flo sync: summary for {path.name}")
        done += 1
    if done and not quiet:
        print(f"flo sync: {done} summary(ies) written")
    return done
