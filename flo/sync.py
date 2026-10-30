"""Capture: copies agent sessions (Claude, Cursor, Codex) into the workflow they belong to, then
summarises and files them. Three passes, cheapest first:

  flo sync              the chat that just ended (the Claude and Cursor Stop hooks). No model calls.
  flo sync --daily      the launchd run, once a day: copy anything missed, Haiku-summarise the chats
                        of the last few days, and have the brain file the inbox.
  flo sync --backfill   onboarding: copy every chat on the machine and have the brain file the
                        history, from titles only. Never summarises history.

A session lives at `workflows/<name>/sessions/`. A rule files it (cwd, branch, ticket mentioned);
one no rule can file waits in `workflows/_inbox/` until the brain files it into an existing
workflow or a new one it names.

Parallel safe: a session only ever writes its own transcript file, and every shared write (a
ticket's context.md, the sync state) plus the commit happens under the repo lock.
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
from .runner import PROMPT_MARK, split_trailer

MAX_RESULT_BYTES = 64 * 1024       # per tool result, so one stray `cat` of a log stays reasonable
IDLE_BEFORE_SUMMARY = 30 * 60      # seconds without new turns before a session counts as finished
SUMMARY_MAX_AGE = 3 * 24 * 3600    # older history is never summarised; resuming a chat makes it new
MAX_TRIES = 3                      # model calls per session and job, until its transcript changes
SUMMARY_INPUT_CHARS = 150_000      # the rendered transcript is cut from the middle past this
SUMMARY_PENDING = "_Not summarised yet._"
INBOX = "_inbox"                   # not a valid workflow name, so it never collides with one
FILINGS_PER_CALL = 40
TITLE_WORDS = 5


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


def relative(path):
    return str(path.relative_to(record.ROOT))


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


def home_of(entry):
    """The workflow folder a recorded session lives in, or None before it has one."""
    parts = Path(entry.get("file", "")).parts
    return parts[1] if len(parts) > 3 and parts[0] == "workflows" else None


# --- rendering --------------------------------------------------------------------------------

def fence(text, info=""):
    """A code fence longer than any backtick run inside, so a transcript can never break out of it."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    ticks = "`" * max(3, longest + 1)
    return f"{ticks}{info}\n{text}\n{ticks}"


def session_file(session, home):
    started = local_time(session.started)
    return record.ticket_dir(home) / "sessions" / f"{started:%Y-%m-%d}-{session.session_id[:8]}.md"


def session_title(session):
    return record.headline(session.title or (session.prompts or ["untitled session"])[0])


def existing_summary(path):
    if not path.exists():
        return SUMMARY_PENDING
    found = re.search(r"^## Summary\n\n(.*?)\n\n## Transcript\n", path.read_text(), re.S | re.M)
    return found.group(1).strip() if found else SUMMARY_PENDING


def render(session, home, summary):
    lines = [
        "---",
        f"agent: {session.agent}",
        f"session: {session.session_id}",
        f"cwd: {session.cwd}",
        f"branch: {session.branch or '-'}",
        f"ticket: {home if home and home != INBOX else '-'}",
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

def session_heading(session, title=None):
    _, time_of_day = record.now_parts(local_time(session.started))
    return f"{time_of_day} · session · {title or session_title(session)}"


def session_body(session, path, summary):
    pointer = f"{session.agent} session, {len(session.prompts)} prompts: `{relative(path)}`"
    if summary == SUMMARY_PENDING:
        return pointer
    return f"{summary.split(chr(10) + chr(10))[0]}\n\n{pointer}"


def add_session_entry(ticket, session, path, summary, title=None):
    if not title and summary != SUMMARY_PENDING:
        title = record.headline(summary)
    folder, _ = record.ensure_ticket(ticket)
    context = folder / "context.md"
    date, _ = record.now_parts(local_time(session.started))
    context.write_text(record.add_entry(context.read_text(), date, session_heading(session, title),
                                        session_body(session, path, summary)))
    return context


def is_flo_run(session):
    prompts = session.prompts
    return bool(prompts) and prompts[0].startswith(PROMPT_MARK)


def migrate(state):
    """Moves sessions recorded under the old layout (`sessions/<agent>/`, unfiled ones listed in
    `journal/`) into their workflow's sessions/ folder, or the inbox, and repoints the entries that
    named the old path. Returns (changed, removed) paths. Does nothing once both folders are gone."""
    changed, removed = set(), []
    for entry in state.values():
        old_name = entry.get("file", "")
        if not old_name.startswith("sessions/"):
            continue
        old = record.ROOT / old_name
        new = record.ticket_dir((entry.get("tickets") or [INBOX])[0]) / "sessions" / old.name
        if old.exists():
            new.parent.mkdir(parents=True, exist_ok=True)
            old.rename(new)
            removed.append(old)
        changed.add(new)
        entry["file"] = relative(new)
        entry.pop("journaled", None)
        for ticket in entry.get("tickets", []):
            context = record.ticket_dir(ticket) / "context.md"
            if context.exists() and old_name in context.read_text():
                context.write_text(context.read_text().replace(old_name, entry["file"]))
                changed.add(context)
    for folder in (record.SESSIONS, record.JOURNAL):
        if folder.exists():
            removed += [path for path in folder.rglob("*") if path.is_file()]
            shutil.rmtree(folder)
    return sorted(changed), removed


def hook_transcripts(payload):
    """The transcript a Stop hook is about, as a one-item list, or None when the payload does not
    say (then every transcript is checked, which costs a stat each). Claude sends `transcript_path`;
    Cursor sends `conversation_id`, which names its chat folder."""
    path = payload.get("transcript_path")
    if path:
        return [Path(path).expanduser()]
    chat = payload.get("conversation_id")
    if chat and re.fullmatch(r"[\w-]+", chat):
        found = [p for p in agents.cursor.transcript_paths() if p.stem == chat]
        return found or None
    return None


def sources(only=None):
    """(reader, transcript) pairs: every main transcript on the machine, or just `only`."""
    wanted = None if only is None else {Path(path).resolve() for path in only}
    for reader in agents.ALL:
        for source in reader.transcript_paths():
            if wanted is None or source.resolve() in wanted:
                yield reader, source


def sync(quiet=False, only=None):
    """Copies new or grown sessions into the repo and commits them: every transcript, or just
    `only`. Makes no model calls. Returns the number synced."""
    with record.locked():
        state = load_state()
        changed_paths, removed_paths = migrate(state)
        synced = 0
        for reader, source in sources(only):
            stat = source.stat()
            key = str(source)
            seen = state.get(key, {})
            if seen.get("size") == stat.st_size and seen.get("mtime") == stat.st_mtime:
                continue
            session = reader.read_session(source)
            entry = {"size": stat.st_size, "mtime": stat.st_mtime, **{
                k: seen[k] for k in ("file", "tickets", "title", "summarised_mtime") if k in seen}}
            state[key] = entry
            if not session or not session.prompts or is_flo_run(session):
                continue
            ticket = route(session)
            home = home_of(entry)
            if home in (None, INBOX):
                home = ticket or INBOX       # a rule takes a session out of the inbox
            old = record.ROOT / entry["file"] if "file" in entry else None
            path = session_file(session, home)
            summary = existing_summary(old if old and old.exists() else path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(render(session, home, summary))
            if old and old != path and old.exists():
                old.unlink()
                removed_paths.append(old)
            entry["file"] = relative(path)
            changed_paths.append(path)
            tickets = set(entry.get("tickets", []))
            if ticket and ticket not in tickets:
                changed_paths.append(add_session_entry(ticket, session, path, summary, entry.get("title")))
                entry["tickets"] = sorted(tickets | {ticket})
            synced += 1
        save_state(state)
        if changed_paths or removed_paths:
            record.commit(changed_paths, f"flo sync: {synced} session(s)", removed=removed_paths)
    if synced and not quiet:
        print(f"flo sync: {synced} session(s) recorded")
    return synced


# --- model calls --------------------------------------------------------------------------------

def call_model(prompt, model):
    """One tool-less call through the configured agent. None when it fails or cannot run."""
    agent = agents.named(config.get("agent"))
    if not agent or not getattr(agent, "RUNNABLE", True) or not shutil.which(agent.BINARY):
        return None
    try:
        result = subprocess.run(agent.summary_command(prompt, model), capture_output=True, text=True,
                                timeout=600, cwd=record.ROOT, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return None
    answer = result.stdout.strip()
    return answer if result.returncode == 0 and answer else None


# --- summaries --------------------------------------------------------------------------------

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
    answer = call_model(SUMMARY_PROMPT.format(mark=PROMPT_MARK, words=TITLE_WORDS, transcript=transcript),
                        config.get("summary_model"))
    if not answer:
        return None
    summary, title = split_trailer(answer, "TITLE", None)
    title = " ".join((title or record.headline(summary)).split()[:TITLE_WORDS])
    return (summary, title) if summary else None


def count_try(key, job):
    """Counts one model call against a session before it is made, so a call that keeps failing
    stops after MAX_TRIES. sync() drops the count when the transcript changes."""
    with record.locked():
        current = load_state()
        if key in current:
            current[key][job] = current[key].get(job, 0) + 1
            save_state(current)


def summarise(quiet=False):
    """Summarises finished sessions (idle for IDLE_BEFORE_SUMMARY, changed within SUMMARY_MAX_AGE)
    whose summary is missing or older than their transcript, newest first. Old history is left to
    the brain, which files it from its title. The model call runs outside the lock, so a slow
    summary never blocks an agent's Stop hook."""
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
        path = record.ROOT / entry["file"]
        if not path.exists():
            continue
        count_try(key, "summary_tries")
        result = summarise_text(path.read_text())
        if not result:
            continue
        summary, title = result
        reader = agents.owner_of(key)
        session = reader.read_session(Path(key)) if reader else None
        if not session:
            continue
        with record.locked():
            current = load_state()
            entry = current.setdefault(key, entry)
            path = record.ROOT / entry["file"]          # the brain may have moved it meanwhile
            changed = [path]
            path.write_text(render(session, home_of(entry), summary))
            for ticket in entry.get("tickets", []):
                context = record.ticket_dir(ticket) / "context.md"
                updated = record.replace_entry(context.read_text(), relative(path),
                                               session_heading(session, title),
                                               session_body(session, path, summary))
                if updated:
                    context.write_text(updated)
                    changed.append(context)
            entry["summarised_mtime"], entry["title"] = entry["mtime"], title
            save_state(current)
            record.commit(changed, f"flo sync: summary for {path.name}")
        done += 1
    if done and not quiet:
        print(f"flo sync: {done} summary(ies) written")
    return done


# --- filing the inbox -----------------------------------------------------------------------------

FILING_PROMPT = """{mark}
You file coding-agent chats into workflows: one folder per piece of work. Each chat below needs one.

Put a chat into an existing workflow when it is the same piece of work. Otherwise name a new one:
lowercase kebab-case, at most {words} words, naming the work rather than the tool (for example
`login-redirect-401` or `billing-portal-css-loading`). Give chats about the same new work the same
new name.

Existing workflows, each with its newest entries:
{workflows}

Chats (id · started · cwd · title · summary):
{chats}

Answer with exactly one line per chat and nothing else: `<id> <workflow>`."""


def workflow_digest(name, entries=3):
    headings = [line[4:].strip() for line in (record.ticket_dir(name) / "context.md").read_text().splitlines()
                if line.startswith("### ")][:entries]
    return f"- {name}: " + (" | ".join(record.headline(h, limit=80) for h in headings) or "(empty)")


def chat_digest(key, entry):
    """One line per chat. An old chat that was never summarised goes by its own title."""
    text = (record.ROOT / entry["file"]).read_text()
    header = dict(re.findall(r"^(\w+): (.*)$", text.split("\n---\n", 1)[0], re.M))
    heading = re.search(r"^# (.*)$", text, re.M)
    summary = existing_summary(record.ROOT / entry["file"]).split("\n\n")[0]
    summary = "" if summary == SUMMARY_PENDING else f" · {record.headline(summary, limit=200)}"
    title = entry.get("title") or (heading.group(1) if heading else "untitled")
    return (f"- {key_id(key)} · {header.get('started', '?')[:10]} · {header.get('cwd', '?')} · "
            f"{title}{summary}")


def key_id(key):
    return Path(key).stem[:8]


def parse_filing(answer, ids):
    """{id: workflow} from the brain's answer. A line naming an unknown chat, a malformed name, or a
    new name longer than TITLE_WORDS is dropped, and that chat stays in the inbox for the next run."""
    existing = set(record.ticket_names())
    placements = {}
    for line in answer.splitlines():
        found = re.fullmatch(r"\s*`?(\S{8})\s+`?([^`\s]+)`?\s*", line)
        if not found or found.group(1) not in ids:
            continue
        name = found.group(2)
        if name not in existing:
            name = name.lower()
            if len(name.split("-")) > TITLE_WORDS:
                continue
        if record.NAME.fullmatch(name):
            placements[found.group(1)] = name
    return placements


def inbox_waiting():
    """Inbox sessions ready for the brain: summarised ones, and history too old to be summarised."""
    with record.locked():
        state = load_state()
    now = time.time()
    return sorted((key, entry) for key, entry in state.items()
                  if home_of(entry) == INBOX and (record.ROOT / entry["file"]).exists()
                  and (entry.get("summarised_mtime") == entry["mtime"]
                       or now - entry["mtime"] >= SUMMARY_MAX_AGE)
                  and entry.get("filing_tries", 0) < MAX_TRIES)


def file_inbox(quiet=False):
    """Files every waiting inbox session through the brain model, FILINGS_PER_CALL per call. Only
    `flo sync --daily` and `--backfill` call it. Like a summary, the call runs outside the lock. Returns
    the number filed."""
    waiting = inbox_waiting()
    filed = 0
    for start in range(0, len(waiting), FILINGS_PER_CALL):
        batch = dict(waiting[start:start + FILINGS_PER_CALL])
        for key in batch:
            count_try(key, "filing_tries")
        prompt = FILING_PROMPT.format(
            mark=PROMPT_MARK, words=TITLE_WORDS,
            workflows="\n".join(workflow_digest(name) for name in record.ticket_names()) or "(none yet)",
            chats="\n".join(chat_digest(key, entry) for key, entry in batch.items()))
        answer = call_model(prompt, config.get("brain_model"))
        if not answer:
            break
        placements = parse_filing(answer, {key_id(key) for key in batch})
        with record.locked():
            current = load_state()
            changed, removed, moved = [], [], 0
            for key in batch:
                name, entry = placements.get(key_id(key)), current.get(key, {})
                old = record.ROOT / entry.get("file", "")
                if not name or home_of(entry) != INBOX or not old.is_file():
                    continue
                reader = agents.owner_of(key)
                session = reader.read_session(Path(key)) if reader else None
                if not session:
                    continue
                new = session_file(session, name)
                summary = existing_summary(old)
                record.ensure_ticket(name)
                new.parent.mkdir(parents=True, exist_ok=True)
                new.write_text(render(session, name, summary))
                old.unlink()
                removed.append(old)
                entry["file"] = relative(new)
                changed += [new, add_session_entry(name, session, new, summary, entry.get("title"))]
                entry["tickets"] = sorted(set(entry.get("tickets", [])) | {name})
                moved += 1
            save_state(current)
            if moved:
                record.commit(changed, f"flo sync: filed {moved} inbox session(s)", removed=removed)
        filed += moved
    if filed and not quiet:
        print(f"flo sync: {filed} inbox session(s) filed")
    return filed
