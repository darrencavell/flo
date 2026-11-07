"""Capture: copies agent sessions (Claude, Cursor, Codex) into the workflow they belong to, then
summarises and files them. Four passes, cheapest first:

  flo sync              the chat that just ended (the Claude and Cursor Stop hooks). No model calls.
  flo sync --daily      the launchd run, once a day: copy anything missed, Haiku-summarise the chats
                        of the last few days, have the brain file the inbox, and refresh the
                        "where this stands" block of the chats that moved.
  flo sync --backfill   onboarding: copy every chat on the machine and have the brain file the
                        history, from titles only. Never summarises history.

One chat, one folder: a session lives at `workflows/<slug>-<YYYYMMDD>/sessions/`. A rule files it
(cwd, branch, ticket mentioned) and names the folder from the session's own title; one no rule can
file waits in `workflows/_inbox/` until the brain files it under a name it picks. Folders group by
thread, not by nesting, and `workflows/_threads/<thread>.md` is regenerated from them on every sync.

Parallel safe: a session only ever writes its own transcript file, and every shared write (a chat's
context.md, a thread index, the sync state) plus the commit happens under the repo lock.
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
INBOX = record.INBOX               # not a valid chat name, so it never collides with one
FILINGS_PER_CALL = 40
TITLE_WORDS = 5                    # words in a session heading; folder names use record.NAME_WORDS
DIGEST_CHATS = 50                  # recent chats offered to the brain, instead of all of them
RESTATE_PER_RUN = 6                # state-of-play calls per daily pass, newest chats first
RESTATE_MIN_ENTRIES = 3            # below this, a brief sends the whole chat anyway


def state_path():
    """Per data root: `.flo/` is gitignored, so two machines sharing one data repo would each know
    only their own sessions, and the inbox entries that arrived over git could never be filed."""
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


def recorded(path):
    """The path as its own data repo sees it: what goes into the state and into context.md."""
    return record.relative_to_root(path)


def in_data(name):
    return record.DATA / name


# --- routing -------------------------------------------------------------------------------

def route(session):
    """(chat, thread) a session belongs to; either or both may be None.

    In order: its cwd is inside a chat folder, its git branch names a ticket, or the name its
    prompts mention most — a ticket id with a known prefix, or the literal name of an existing chat
    or thread. A chat is one folder; a thread groups folders, so a branch or a bare ticket id names
    a thread and the folder inside it is minted from the session's own title."""
    from_cwd = record.chat_from_cwd(session.cwd) if session.cwd else None
    if from_cwd:
        return from_cwd, record.thread_of(from_cwd)
    from_branch = record.thread_from_branch(session.branch)
    if from_branch:
        return None, from_branch
    prefixes = record.known_prefixes()
    named = [name for name in set(record.chat_names()) | set(record.thread_names())
             if not record.TICKET_ID.fullmatch(name)]
    mentions = collections.Counter()
    for prompt in session.prompts:
        if prompt.startswith(PROMPT_MARK):
            continue
        mentions.update(record.ticket_ids_in(prompt, prefixes))
        mentions.update(name for name in named if re.search(rf"\b{re.escape(name)}\b", prompt))
    if not mentions:
        return None, None
    name = mentions.most_common(1)[0][0]
    if record.chat_exists(name):
        return name, record.thread_of(name)
    return None, name


def mint_chat(session, thread):
    """A folder for a chat a rule placed but no folder names yet: `<title>-<YYYYMMDD>`, per §2e.
    Needs no model call, because the agent has already titled the session. The name is pinned in
    the sync state, so a resumed chat keeps its folder; the collision check ignores a folder that
    already holds this very session, so re-deriving the name after a lost state is idempotent."""
    if not thread:
        return None
    started = local_time(session.started)
    mine = f"{started:%Y-%m-%d}-{session.session_id[:8]}.md"

    def taken(name):
        folder = record.chat_dir(name)
        return (folder / "context.md").exists() and not (folder / "sessions" / mine).exists()

    return record.mint_name(session_title(session) or thread, started, taken)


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


NEEDS_QUOTE = re.compile(r"^$|^[-?:,\[\]{}#&*!|>'\"%@`]|: |:$| #")


def yaml_value(value):
    """A frontmatter scalar a YAML parser accepts. A bare `-` opens a block sequence, so `branch: -`
    makes the whole file invalid and GitHub's preview fails on line 4; anything that could start a
    structure is quoted instead."""
    text = "" if value is None else str(value)
    if NEEDS_QUOTE.search(text):
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return text


def session_file(session, home):
    started = local_time(session.started)
    return record.chat_dir(home) / "sessions" / f"{started:%Y-%m-%d}-{session.session_id[:8]}.md"


def session_title(session):
    return record.headline(session.title or (session.prompts or ["untitled session"])[0])


def existing_summary(path):
    """The summary already in a transcript, so a re-render never loses it. The turn index sits
    between the summary and the transcript, so either can end the section."""
    if not path.exists():
        return SUMMARY_PENDING
    found = re.search(r"^## Summary\n\n(.*?)\n\n(?=## |<!-- flo-toc -->)", path.read_text(),
                      re.S | re.M)
    return found.group(1).strip() if found else SUMMARY_PENDING


TOC_START = "<!-- flo-toc -->"
TOC_END = "<!-- /flo-toc -->"
TOC_LEAD = 7                       # lines of the block before the rows, and 2 after: see toc_block
TURN_HEADING = re.compile(r"^### (.+?) · (\d{4}-\d{2}-\d{2} \d{2}:\d{2})[ \t]*$")


def turn_ranges(lines):
    """(label, first line, last line) per turn, 1-based and inclusive. A turn runs up to the next
    one, so its tool calls, results and thinking all sit inside its range. Only real turn headings
    count: an agent's own `### Decisions` is prose, and the timestamp is what tells them apart."""
    marks = [(i, found.group(1), found.group(2))
             for i, line in enumerate(lines) if (found := TURN_HEADING.match(line))]
    return [(f"{role} · {stamp}", at + 1, marks[index + 1][0] if index + 1 < len(marks) else len(lines))
            for index, (at, role, stamp) in enumerate(marks)]


def toc_block(ranges, offset):
    """The `## Turns` table, with every line number shifted by the block's own length."""
    rows = [f"| {start + offset}–{end + offset} | {label} |" for label, start, end in ranges]
    return [TOC_START, "## Turns", "",
            "_Line ranges in this file. Read one turn with `sed -n '<first>,<last>p' <this file>`,"
            " rather than reading the transcript._", "",
            "| lines | turn |", "| --- | --- |", *rows, TOC_END, ""]


def strip_toc(lines):
    """Drops an existing block, so re-rendering or backfilling twice is a no-op."""
    if TOC_START not in lines or TOC_END not in lines:
        return lines
    start, end = lines.index(TOC_START), lines.index(TOC_END)
    tail = lines[end + 1:]
    return lines[:start] + (tail[1:] if tail and not tail[0].strip() else tail)


def with_toc(lines):
    """Inserts the turn index above `## Transcript`. One implementation, shared by render() and the
    migration that backfills the transcripts already recorded: a 764 KB session is 12,000 lines, and
    an agent should read one 200-line turn out of it, not 190k tokens."""
    lines = strip_toc(list(lines))
    ranges = turn_ranges(lines)
    if not ranges or "## Transcript" not in lines:
        return lines
    at = lines.index("## Transcript")
    block = toc_block(ranges, TOC_LEAD + len(ranges) + 2)
    return lines[:at] + block + lines[at:]


def render(session, home, summary, thread=None):
    lines = [
        "---",
        f"agent: {yaml_value(session.agent)}",
        f"session: {yaml_value(session.session_id)}",
        f"cwd: {yaml_value(session.cwd)}",
        f"branch: {yaml_value(session.branch or '-')}",
        f"chat: {yaml_value(home if home and home != INBOX else '-')}",
        f"thread: {yaml_value(thread or '-')}",
        f"started: {yaml_value(local_time(session.started).isoformat(timespec='seconds'))}",
        f"ended: {yaml_value(local_time(session.ended).isoformat(timespec='seconds'))}",
        f"source: {yaml_value(session.source)}",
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
    # One list entry can hold many lines (a quoted prompt, a fence), so the file's real lines are
    # what the index must count: join first, then number.
    return "\n".join(with_toc("\n".join(lines).rstrip().split("\n"))) + "\n"


# --- writing ----------------------------------------------------------------------------------

def session_heading(session, title=None):
    _, time_of_day = record.now_parts(local_time(session.started))
    return f"{time_of_day} · session · {title or session_title(session)}"


def session_body(session, path, summary):
    pointer = f"{session.agent} session, {len(session.prompts)} prompts: `{recorded(path)}`"
    if summary == SUMMARY_PENDING:
        return pointer
    return f"{summary.split(chr(10) + chr(10))[0]}\n\n{pointer}"


def add_session_entry(chat, session, path, summary, title=None, thread=None):
    if not title and summary != SUMMARY_PENDING:
        title = record.headline(summary)
    folder, _ = record.ensure_chat(chat, thread=thread)
    context = folder / "context.md"
    date, _ = record.now_parts(local_time(session.started))
    context.write_text(record.add_entry(context.read_text(), date, session_heading(session, title),
                                        session_body(session, path, summary)))
    return context


def is_flo_run(session):
    prompts = session.prompts
    return bool(prompts) and prompts[0].startswith(PROMPT_MARK)


# --- reading a transcript flo already wrote ----------------------------------------------------
# Claude Code prunes its own transcripts: 389 of 417 recorded sessions no longer have a source on
# this machine, and none of the ones recorded on the other machine ever will. Filing or re-homing
# one must therefore work from the copy flo already holds, which is the only copy left.

FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.S)


class Recorded:
    """A session read back out of its own transcript. Everything needed to file it, except the
    turns: those stay in the file, because nothing can rebuild them."""
    turns = None

    def __init__(self, **fields):
        self.__dict__.update(fields)


def front_matter(text):
    found = FRONT_MATTER.match(text)
    return {key: value.strip().strip('"')
            for key, value in re.findall(r"^(\w+): (.*)$", found.group(1), re.M)} if found else {}


def recorded_session(path):
    """The session a rendered transcript describes, or None when it is not one."""
    if not path.is_file():
        return None
    text = path.read_text()
    front = front_matter(text)
    if not front.get("session"):
        return None
    heading = re.search(r"^# (.*)$", text, re.M)
    prompts = re.findall(r"^### you · ", text, re.M) or ["?"]
    plain = {key: (None if front.get(key) in (None, "-") else front[key])
             for key in ("cwd", "branch")}
    return Recorded(agent=front.get("agent") or "claude", session_id=front["session"],
                    started=front.get("started", ""), ended=front.get("ended", ""),
                    source=front.get("source") or str(path), prompts=prompts,
                    title=heading.group(1) if heading else None, **plain)


def retarget(text, chat, thread):
    """Repoints a transcript at another chat without re-rendering it. `ticket:` was this key's name
    before chats and threads were separate things."""
    text = re.sub(r"^ticket: ", "chat: ", text, count=1, flags=re.M)
    for key, value in (("chat", chat if chat and chat != INBOX else "-"), ("thread", thread or "-")):
        line = f"{key}: {yaml_value(value)}"
        if re.search(rf"^{key}: ", text, re.M):
            text = re.sub(rf"^{key}: .*$", lambda _: line, text, count=1, flags=re.M)
        else:
            text = re.sub(r"^session: .*$", lambda found: f"{found.group(0)}\n{line}", text,
                          count=1, flags=re.M)
    return text


def migrate(state):
    """Moves sessions recorded under the old layout (`sessions/<agent>/`, unfiled ones listed in
    `journal/`) into their workflow's sessions/ folder, or the inbox, and repoints the entries that
    named the old path. Returns (changed, removed) paths. Does nothing once both folders are gone."""
    changed, removed = set(), []
    for entry in state.values():
        old_name = entry.get("file", "")
        if not old_name.startswith("sessions/"):
            continue
        old = in_data(old_name)
        new = record.chat_dir((entry.get("tickets") or [INBOX])[0]) / "sessions" / old.name
        if old.exists():
            new.parent.mkdir(parents=True, exist_ok=True)
            old.rename(new)
            removed.append(old)
        changed.add(new)
        entry["file"] = recorded(new)
        entry.pop("journaled", None)
        for chat in entry.get("tickets", []):
            context = record.chat_dir(chat) / "context.md"
            if context.exists() and old_name in context.read_text():
                context.write_text(context.read_text().replace(old_name, entry["file"]))
                changed.add(context)
    for folder in (record.SESSIONS, record.JOURNAL):
        if folder.exists():
            removed += [path for path in folder.rglob("*") if path.is_file()]
            shutil.rmtree(folder)
    return sorted(changed), removed


def adopt(state):
    """Registers inbox transcripts the local state does not know, returning them.

    `.flo/` is machine-local, so a transcript that arrived over git — or was moved into the inbox by
    hand — is invisible to the brain until it has a state entry, and can never be filed on this
    machine. That was the orphaned-inbox bug: 11 sessions waiting, 4 of them known. Fixed here, at
    the point where it bites, rather than per machine.

    The entry is keyed by the source the transcript names, whenever that file is still here, so a
    later sync recognises the session rather than recording it a second time. Only when the source
    is gone does the key become synthetic — and then the transcript counts as settled, because
    nothing could summarise it now anyway."""
    known = {entry.get("file") for entry in state.values()}
    found = []
    for path in sorted((record.chat_dir(INBOX) / "sessions").glob("*.md")):
        if recorded(path) in known:
            continue
        session = recorded_session(path)
        if not session:
            continue
        source = Path(session.source) if session.source else None
        live = bool(source and source.is_file())
        stat = (source if live else path).stat()
        state[str(source) if live else f"recorded/{session.session_id}.md"] = {
            "file": recorded(path), "size": stat.st_size, "mtime": stat.st_mtime,
            "summarised_mtime": stat.st_mtime, "title": session_title(session)}
        found.append(path)
    return found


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
    """Copies new or grown sessions into the data repo and commits them: every transcript, or just
    `only`. Makes no model calls. Returns the number synced."""
    with record.locked():
        state = load_state()
        changed_paths, removed_paths = migrate(state)
        changed_paths += [path for path in [record.ensure_data_root()] if path]
        threads, synced = set(), 0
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
            chat, thread = route(session)
            home = home_of(entry)
            if home in (None, INBOX):
                # a rule takes a session out of the inbox, minting its folder if none names it yet
                home = chat or mint_chat(session, thread) or INBOX
            if home != INBOX:
                thread = thread or record.thread_of(home)
            old = in_data(entry["file"]) if "file" in entry else None
            path = session_file(session, home)
            summary = existing_summary(old if old and old.exists() else path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(render(session, home, summary, thread))
            if old and old != path and old.exists():
                old.unlink()
                removed_paths.append(old)
            entry["file"] = recorded(path)
            changed_paths.append(path)
            chats = set(entry.get("tickets", []))
            if home != INBOX:
                if home not in chats:
                    changed_paths.append(
                        add_session_entry(home, session, path, summary, entry.get("title"), thread))
                    entry["tickets"] = sorted(chats | {home})
                threads.add(thread)
            synced += 1
        adopted = adopt(state) if only is None else []
        refreshed, gone = record.refresh_threads(threads)
        save_state(state)
        if changed_paths or removed_paths or refreshed:
            record.commit([*changed_paths, *refreshed], f"flo sync: {synced} session(s)",
                          removed=[*removed_paths, *gone])
    if not quiet:
        if synced:
            print(f"flo sync: {synced} session(s) recorded")
        if adopted:
            print(f"flo sync: {len(adopted)} inbox session(s) adopted from the repo")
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
        path = in_data(entry["file"])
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
            path = in_data(entry["file"])              # the brain may have moved it meanwhile
            home = home_of(entry)
            thread = record.thread_of(home) if home and home != INBOX else None
            changed = [path]
            path.write_text(render(session, home, summary, thread))
            for chat in entry.get("tickets", []):
                context = record.chat_dir(chat) / "context.md"
                updated = record.replace_entry(context.read_text(), recorded(path),
                                               session_heading(session, title),
                                               session_body(session, path, summary))
                if updated:
                    context.write_text(updated)
                    changed.append(context)
            refreshed, gone = record.refresh_threads([thread])
            entry["summarised_mtime"], entry["title"] = entry["mtime"], title
            save_state(current)
            record.commit([*changed, *refreshed], f"flo sync: summary for {path.name}", removed=gone)
        done += 1
    if done and not quiet:
        print(f"flo sync: {done} summary(ies) written")
    return done


# --- the rolling state of play ------------------------------------------------------------------

STATE_PROMPT = """{mark}
Write the "where this stands" block for one piece of work: what an agent picking it up cold needs
before reading anything else.

Output markdown only, no heading, under 120 words: 2 to 5 short bullets covering where the work
stands now, what was decided, and what is open or next. Say the state, not the history — the record
below is already the history. If the work is finished, say so and why.

The record of `{name}`, newest first:
{context}"""


def restate_due(limit=RESTATE_PER_RUN):
    """Chats whose block is missing or older than their newest entry, newest first. Scoped to chats
    touched inside SUMMARY_MAX_AGE and capped per run: the archive is hundreds of folders, and this
    is a model call each. A chat under RESTATE_MIN_ENTRIES entries is skipped, because a brief sends
    the whole of it anyway."""
    now, due = time.time(), []
    for name in record.chat_names():
        path = record.chat_dir(name) / "context.md"
        if record.owning_root(path) != record.DATA:
            continue                                  # never rewrite a data repo this machine reads
        moved = path.stat().st_mtime
        if now - moved > SUMMARY_MAX_AGE:
            continue
        text = path.read_text()
        count = record.entry_count(text)
        if count >= RESTATE_MIN_ENTRIES and count != record.state_of_play(text)[1]:
            due.append((moved, name))
    return [name for _, name in sorted(due, reverse=True)[:limit]]


def restate(quiet=False):
    """Refreshes the `## Where this stands` block of the chats that moved. Only `--daily` calls it.
    The call runs outside the lock, like a summary."""
    done = 0
    for name in restate_due():
        path = record.chat_dir(name) / "context.md"
        index, newest = record.history(path.read_text(), keep=6, budget=20_000)
        answer = call_model(
            STATE_PROMPT.format(mark=PROMPT_MARK, name=name, context=f"{index}\n\n---\n{newest}"),
            config.get("brain_model"))
        if not answer:
            break
        with record.locked():
            path.write_text(record.set_state_of_play(path.read_text(), answer))
            refreshed, gone = record.refresh_threads([record.thread_of(name)])
            record.commit([path, *refreshed], f"flo sync: state of play for {name}", removed=gone)
        done += 1
    if done and not quiet:
        print(f"flo sync: {done} state-of-play block(s) refreshed")
    return done


# --- filing the inbox -----------------------------------------------------------------------------

FILING_PROMPT = """{mark}
You file coding-agent chats. One chat gets one folder — never two chats in one folder — and folders
that belong to the same piece of work are grouped by naming the same thread.

For each chat below, answer with one line:
  `<id> +<name>`            mint a new folder called <name> (flo adds a date suffix)
  `<id> <workflow>`         put it in that existing folder, only when it is literally the same chat
  `<id> +<name> @<thread>`  and group it under that thread
  `<id> <workflow> @<thread>`

Rules:
- `<name>` is lowercase kebab-case, at most {words} words, naming the work rather than the tool
  (for example `login-redirect-401` or `billing-portal-css-loading`).
- Never file a chat into a general-purpose, miscellaneous or catch-all folder, and never mint one.
  A one-off question is not "misc": give it its own specific name for what it actually asked.
- `<thread>` is a ticket id (`PROJ-2039`) or a kebab-case slug for work that keeps coming back
  (`security-audit-findings`). Two chats about the same work get the same `@thread`, each with its
  own `+<name>`. Leave `@` off when the chat stands alone.
- Prefer `+` — a new folder is cheap and a wrong merge is not. Use a bare `<workflow>` only to join
  a folder already listed below.

{workflows}

Chats (id · started · cwd · title · summary):
{chats}

Answer with exactly one line per chat and nothing else."""


def workflow_digest(name, entries=3):
    headings = [line[4:].strip() for line in
                record.read_head(record.chat_dir(name) / "context.md").splitlines()
                if line.startswith("### ")][:entries]
    return f"- {name}: " + (" | ".join(record.headline(h, limit=80) for h in headings) or "(empty)")


def filing_digest(limit=DIGEST_CHATS):
    """What the brain may join: every thread, plus the most recently touched chats.

    Scoped on purpose. Flattening takes the archive past two hundred folders, this digest goes into
    every 09:00 call, and an unscoped one only gets more expensive and vaguer as the archive grows.
    Threads stay complete, because a thread is the thing worth joining."""
    threads = [f"- @{thread}: {len(members)} chat(s), newest {members[0]}"
               for thread, members in sorted(record.thread_map().items()) if members]
    chats = sorted(record.chat_names(), reverse=True,
                   key=lambda name: (record.chat_dir(name) / "context.md").stat().st_mtime)[:limit]
    return ("Threads, join one with @<thread>:\n" + ("\n".join(threads) or "(none yet)")
            + f"\n\nThe {len(chats)} most recent folders, each with its newest entries:\n"
            + ("\n".join(workflow_digest(name) for name in chats) or "(none yet)"))


def chat_digest(key, entry):
    """One line per chat. An old chat that was never summarised goes by its own title."""
    path = in_data(entry["file"])
    text = path.read_text()
    header = {k: v.strip().strip('"') for k, v in
              re.findall(r"^(\w+): (.*)$", text.split("\n---\n", 1)[0], re.M)}
    heading = re.search(r"^# (.*)$", text, re.M)
    summary = existing_summary(path).split("\n\n")[0]
    summary = "" if summary == SUMMARY_PENDING else f" · {record.headline(summary, limit=200)}"
    title = entry.get("title") or (heading.group(1) if heading else "untitled")
    return (f"- {key_id(key)} · {header.get('started', '?')[:10]} · {header.get('cwd', '?')} · "
            f"{title}{summary}")


def key_id(key):
    return Path(key).stem[:8]


FILING_LINE = re.compile(r"\s*`?(\S{8})`?\s+`?(\+?[^`\s@]+)`?(?:\s+@\s*`?([^`\s]+)`?)?\s*")


def parse_filing(answer, ids):
    """{id: (name, mint it, thread)} from the brain's answer.

    A line naming an unknown chat, a malformed name, a new name over NAME_WORDS words, or a bare
    name that is not an existing folder is dropped, and that chat waits for the next run. The `+`
    is what separates deliberate reuse from a name that is merely too generic — which a date suffix
    cannot, because that is a judgement error rather than a collision."""
    existing = set(record.chat_names())
    placements = {}
    for line in answer.splitlines():
        found = FILING_LINE.fullmatch(line)
        if not found or found.group(1) not in ids:
            continue
        name, thread = found.group(2), found.group(3)
        mint = name.startswith("+")
        name = name[1:].lower() if mint else name
        if mint:
            if len(name.split("-")) > record.NAME_WORDS:
                continue
        elif name not in existing:
            continue
        if not record.NAME.fullmatch(name) or (thread and not record.NAME.fullmatch(thread)):
            continue
        placements[found.group(1)] = (name, mint, thread)
    return placements


def inbox_waiting():
    """Inbox sessions ready for the brain: summarised ones, and history too old to be summarised."""
    with record.locked():
        state = load_state()
    now = time.time()
    return sorted((key, entry) for key, entry in state.items()
                  if home_of(entry) == INBOX and in_data(entry["file"]).exists()
                  and (entry.get("summarised_mtime") == entry["mtime"]
                       or now - entry["mtime"] >= SUMMARY_MAX_AGE)
                  and entry.get("filing_tries", 0) < MAX_TRIES)


def file_inbox(quiet=False):
    """Files every waiting inbox session through the brain model, FILINGS_PER_CALL per call. Only
    `flo sync --daily` and `--backfill` call it. Like a summary, the call runs outside the lock.
    Returns the number filed."""
    waiting = inbox_waiting()
    filed = 0
    for start in range(0, len(waiting), FILINGS_PER_CALL):
        batch = dict(waiting[start:start + FILINGS_PER_CALL])
        for key in batch:
            count_try(key, "filing_tries")
        prompt = FILING_PROMPT.format(
            mark=PROMPT_MARK, words=record.NAME_WORDS, workflows=filing_digest(),
            chats="\n".join(chat_digest(key, entry) for key, entry in batch.items()))
        answer = call_model(prompt, config.get("brain_model"))
        if not answer:
            break
        placements = parse_filing(answer, {key_id(key) for key in batch})
        with record.locked():
            current = load_state()
            changed, removed, threads, moved = [], [], set(), 0
            for key in batch:
                placed, entry = placements.get(key_id(key)), current.get(key, {})
                old = in_data(entry.get("file", ""))
                if not placed or home_of(entry) != INBOX or not old.is_file():
                    continue
                reader = agents.owner_of(key)
                session = reader.read_session(Path(key)) if reader else None
                live = session is not None
                session = session or recorded_session(old)
                if not session:
                    continue
                name, mint, thread = placed
                if mint:
                    name = record.mint_name(name, local_time(session.started))
                new = session_file(session, name)
                summary = existing_summary(old)
                record.ensure_chat(name, thread=thread)
                new.parent.mkdir(parents=True, exist_ok=True)
                # With no source left, the transcript flo holds is the only copy: repoint it.
                new.write_text(render(session, name, summary, thread) if live
                               else retarget(old.read_text(), name, thread))
                if new != old:
                    old.unlink()
                    removed.append(old)
                entry["file"] = recorded(new)
                changed += [new, add_session_entry(name, session, new, summary,
                                                   entry.get("title"), thread)]
                entry["tickets"] = sorted(set(entry.get("tickets", [])) | {name})
                threads.add(thread)
                moved += 1
            refreshed, gone = record.refresh_threads(threads)
            save_state(current)
            if moved:
                record.commit([*changed, *refreshed], f"flo sync: filed {moved} inbox session(s)",
                              removed=[*removed, *gone])
        filed += moved
    if filed and not quiet:
        print(f"flo sync: {filed} inbox session(s) filed")
    return filed
