"""Capture: copies agent sessions (Claude, Cursor, Codex, Antigravity) into the archive, then summarises them.
Three passes, cheapest first:

  flo sync              the session that just ended (the Claude and Cursor Stop hooks). No model
                        calls at all.
  flo sync --daily      the launchd run, once a day: copy anything a hook missed (Codex has none),
                        and Haiku-summarise the finished sessions of the last few days.
  flo sync --backfill   onboarding: copy every session on the machine. Never summarises history.

**One session, one folder.** A session lands at `workflows/<YYYYMMDD>-<HHMMSS>-<slug>-<sid8>/session.md`,
named from its own title and id. Nothing is routed and nothing is grouped: there is no rule to guess
wrong and so nothing that can be filed in the wrong place. `workflows/INDEX.md` is regenerated from
the folders afterwards and is how anything is found again.

The folder name is pinned in the sync state at first sight. The slug comes from the session's title,
which arrives late and is rewritten when the summary lands, so recomputing it every pass would leave
a trail of orphaned folders.

Parallel safe: a session only ever writes its own transcript, and the index, the sync state and the
commit all happen under the repo lock.
"""
import datetime as dt
import json
import re
import shlex
import subprocess
import time
from pathlib import Path

from . import agents, config, record, redact

MAX_TEXT_BYTES = 64 * 1024         # per prompt, reply or thought
MAX_RESULT_BYTES = 16 * 1024       # per tool output or written file: results were 58% of the archive
RESULT_LINES = 15                  # lines of tool output shown before the rest folds away
TURN_LINES = 300                   # past this, the agent's next call opens a new turn to read alone
IDLE_BEFORE_SUMMARY = 30 * 60      # seconds without new turns before a session counts as finished
SUMMARY_MAX_AGE = 3 * 24 * 3600    # older history is never summarised; resuming it makes it new
MAX_TRIES = 3                      # model calls per session and job, until its transcript changes
SUMMARY_INPUT_CHARS = 150_000      # the rendered transcript is cut from the middle past this
TITLE_WORDS = 7                    # words in the title line of a session.md
PROMPT_MARK = "[flo]"              # flo's own calls start with it, and flo never records itself

# `workflows/<chat>/sessions/<file>.md` — the shape before one session got one folder.
OLD_LAYOUT = re.compile(r"^workflows/[^/]+/sessions/")


def state_path():
    """Per data root: `.flo/` is gitignored, so the state is machine-local and a second machine
    sharing a data repo keeps its own."""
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
    """The path as its own data repo sees it: what goes into the state."""
    return record.relative_to_root(path)


def in_data(name):
    """A recorded relative path back to a real file, resolved across every root: the path is stored
    as its own repo sees it, so the same string can name a file in either one."""
    for root in record.READ_ROOTS:
        if (root / name).exists():
            return root / name
    return record.WRITE / name


def split_trailer(text, key, fallback):
    """Splits a trailing `KEY: value` line off the model's output. Returns (body, value), with
    `fallback` as the value when the line is missing, so nothing depends on the contract holding."""
    found = re.search(rf"(?:^|\n){key}:\s*(.+?)\s*\Z", text, re.S)
    if not found:
        return text.strip(), fallback
    return text[:found.start()].strip(), " ".join(found.group(1).split())


# --- where a session goes ----------------------------------------------------------------------

def folder_for(session, entry):
    """The folder a session records into, decided once and then kept.

    In order: the folder the state already pins, a folder already carrying this session's id (so a
    lost state or a folder that arrived over git is recognised rather than duplicated), else a fresh
    `<YYYYMMDD>-<HHMMSS>-<slug>-<sid8>`."""
    pinned = entry.get("folder")
    if pinned:
        return pinned
    found = record.find_by_id(session.session_id)
    if found:
        return found.name
    return record.folder_name(session_title(session), local_time(session.started),
                              session.session_id)


def is_flo_run(session):
    prompts = session.prompts
    return bool(prompts) and prompts[0].startswith(PROMPT_MARK)


def needs_migration(state):
    """Whether this data root still holds the pre-flat layout, which `flo migrate` converts. Syncing
    over it would record every session a second time under a new folder.

    Only entries whose file is still *there* count. An entry naming a path that no longer exists is
    not an un-migrated archive, it is a stale state — see `adopt_migrated()`."""
    return any(OLD_LAYOUT.match(entry.get("file", "")) and in_data(entry["file"]).is_file()
               for entry in state.values())


OLD_FILE_ID = re.compile(r"-([0-9a-zA-Z]{8})\.md$")


def adopt_migrated(state):
    """Repoints state entries left from the old layout whose files are gone, returning how many.

    `.flo/` is machine-local and gitignored, so a machine that *pulls* a migration done elsewhere
    still has a state full of `workflows/<chat>/sessions/<date>-<sid8>.md` paths. Those files no
    longer exist, but the sessions do — under a folder whose name ends in the same `sid8`. Without
    this the second machine would be stuck: sync would see the old layout and refuse, and
    `flo migrate` would correctly report that there is nothing left to convert.

    An entry that matches nothing loses its file and is recorded again from its source, which is the
    right outcome: a session the migration dropped as noise, or one that never arrived over git."""
    moved = 0
    for entry in state.values():
        old = entry.get("file", "")
        if not OLD_LAYOUT.match(old) or in_data(old).is_file():
            continue
        found = OLD_FILE_ID.search(old)
        folder = record.find_by_id(found.group(1)) if found else None
        if folder:
            entry["folder"], entry["file"] = folder.name, recorded(folder / record.SESSION_FILE)
            moved += 1
        else:
            # Nothing matches, so forget the whole entry's bookkeeping — size and mtime included,
            # or the main loop would skip it as unchanged and it would never be written anywhere.
            for key in ("file", "folder", "size", "mtime", "summarised_mtime"):
                entry.pop(key, None)
        entry.pop("tickets", None)
    return moved


# --- rendering --------------------------------------------------------------------------------

def fence(text, info=""):
    """A code fence longer than any backtick run inside, so a transcript can never break out of it."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    ticks = "`" * max(3, longest + 1)
    return f"{ticks}{info}\n{text}\n{ticks}"


def cap(text, limit, source):
    if len(text.encode()) <= limit:
        return text
    return (text.encode()[:limit].decode(errors="ignore")
            + f"\n[cut at {limit // 1024} KB, full text in {source}]")


def inline(text, limit=300):
    """A one-line code span that no backtick inside can close."""
    text = " ".join(str(text).split())
    text = text if len(text) <= limit else text[:limit] + "…"
    ticks = "`" * (max((len(run) for run in re.findall(r"`+", text)), default=0) + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{ticks}{pad}{text}{pad}{ticks}"


def folded(text, info=""):
    """The first RESULT_LINES lines in a fence, and the rest folded away beneath them."""
    lines = text.split("\n")
    shown = [fence("\n".join(lines[:RESULT_LINES]), info), ""]
    rest = lines[RESULT_LINES:]
    if not rest:
        return shown
    return shown + [f"<details><summary>{len(rest)} more lines</summary>", "",
                    fence("\n".join(rest), info), "", "</details>", ""]


# Keys an agent adds to steer its own harness, which say nothing about what the call did.
NOISE_KEYS = frozenset({"WaitMsBeforeAsync", "toolSummary", "BypassSandbox", "timeout",
                        "block_until_ms", "notify_on_output", "request_smart_mode_approval",
                        "smart_mode_block_reason"})
SHELL_TOOLS = frozenset({"Bash", "Shell", "run_command", "shell", "exec_command"})
READ_TOOLS = frozenset({"Read", "ReadFile", "read_file", "view_file"})
WRITE_TOOLS = frozenset({"Write", "write_file", "write_to_file"})
EDIT_TOOLS = frozenset({"Edit", "MultiEdit", "StrReplace", "edit_file", "replace_file_content"})
SEARCH_TOOLS = frozenset({"Grep", "Glob", "grep_search", "find_by_name"})
AGENT_TOOLS = frozenset({"Agent", "Task"})


def first(arguments, *keys):
    return next((arguments[key] for key in keys if arguments.get(key) not in (None, "", [])), None)


def call_lines(name, arguments, source):
    """A tool call the way a chat shows it: one header naming what it acted on, then a body only
    where there is something to read (a command, a diff, written content)."""
    if isinstance(arguments, str):
        info = "diff" if name == "apply_patch" else ""
        return [f"**{name}**", "", fence(cap(arguments, MAX_RESULT_BYTES, source), info), ""]
    arguments = arguments if isinstance(arguments, dict) else {}
    path = first(arguments, "file_path", "path", "Path", "AbsolutePath", "target_file")
    command = first(arguments, "command", "CommandLine", "cmd")
    if name in SHELL_TOOLS and command:
        if isinstance(command, list):
            command = (command[2] if len(command) == 3 and command[1] in ("-c", "-lc")
                       else shlex.join(str(part) for part in command))
        workdir = first(arguments, "workdir", "working_directory", "Cwd")
        about = first(arguments, "description", "toolSummary")
        header = " · ".join(filter(None, [f"**{name}**", about and " ".join(str(about).split()),
                                          workdir and f"in {inline(workdir)}"]))
        return [header, "", fence(str(command), "sh"), ""]
    if name in READ_TOOLS and path:
        start = first(arguments, "offset", "StartLine")
        end = first(arguments, "EndLine") or (start and arguments.get("limit")
                                              and int(start) + int(arguments["limit"]) - 1)
        where = f" · lines {start}–{end}" if start and end else f" · from line {start}" if start else ""
        return [f"**{name}** {inline(path)}{where}", ""]
    content = first(arguments, "content", "Content", "contents", "CodeContent")
    if name in WRITE_TOOLS and path and content is not None:
        suffix = Path(str(path)).suffix[1:]
        info = suffix if suffix.isalnum() and len(suffix) <= 10 else ""
        return [f"**{name}** {inline(path)}", "", *folded(cap(str(content), MAX_RESULT_BYTES, source), info)]
    edits = arguments.get("edits") if isinstance(arguments.get("edits"), list) else [arguments]
    pairs = [(first(edit, "old_string", "Target", "TargetContent", "old_str"),
              first(edit, "new_string", "Replacement", "ReplacementContent", "new_str"))
             for edit in edits if isinstance(edit, dict)]
    if name in EDIT_TOOLS and path and any(old or new for old, new in pairs):
        diff = "\n@@\n".join("\n".join([*(f"-{line}" for line in str(old).split("\n") if old),
                                         *(f"+{line}" for line in str(new).split("\n") if new)])
                              for old, new in pairs)
        every = " · all occurrences" if arguments.get("replace_all") else ""
        return [f"**{name}** {inline(path)}{every}", "",
                fence(cap(diff, MAX_RESULT_BYTES, source), "diff"), ""]
    pattern = first(arguments, "pattern", "Pattern", "Query", "query", "glob_pattern")
    if name in SEARCH_TOOLS and pattern:
        where = first(arguments, "path", "SearchPath", "SearchDirectory", "target_directory")
        return [f"**{name}** {inline(pattern)}" + (f" in {inline(where)}" if where else ""), ""]
    if name == "Skill" and arguments.get("skill"):
        extra = f" · {' '.join(str(arguments['args']).split())}" if arguments.get("args") else ""
        return [f"**Skill** {inline(arguments['skill'])}{extra}", ""]
    if name in AGENT_TOOLS:
        about = [str(arguments[key]) for key in ("subagent_type", "description") if arguments.get(key)]
        prompt = str(arguments.get("prompt") or "")
        return [" · ".join([f"**{name}**", *about]), "",
                *(folded(cap(prompt, MAX_RESULT_BYTES, source)) if prompt.strip() else [])]
    if name.startswith("mcp__") and name.count("__") >= 2:
        name = ".".join(name.split("__", 2)[1:])
    elif name == "CallMcpTool" and arguments.get("toolName"):
        name = f"{arguments.get('server') or 'mcp'}.{arguments['toolName']}"
        arguments = arguments.get("arguments") if isinstance(arguments.get("arguments"), dict) else {}
    kept = {key: value for key, value in arguments.items() if key not in NOISE_KEYS}
    if not kept:
        return [f"**{name}**", ""]
    compact = json.dumps(kept, ensure_ascii=False)
    if len(compact) <= 160:
        return [f"**{name}** {inline(compact)}", ""]
    whole = json.dumps(kept, indent=1, ensure_ascii=False)
    return [f"**{name}**", "", fence(cap(whole, MAX_RESULT_BYTES, source), "json"), ""]


def result_lines(text, label, source):
    """Tool output: a label only when it is an error or cannot sit beside its call."""
    text = cap(text, MAX_RESULT_BYTES, source)
    head = [f"**{label}**", ""] if label else []
    return head + (["_(no output)_", ""] if not text.strip() else folded(text))


NEEDS_QUOTE = re.compile(r"^$|^[-?:,\[\]{}#&*!|>'\"%@`]|: |:$| #")


def yaml_value(value):
    """A frontmatter scalar a YAML parser accepts. A bare `-` opens a block sequence, so `branch: -`
    makes the whole file invalid and GitHub's preview fails on line 4; anything that could start a
    structure is quoted instead."""
    text = "" if value is None else str(value)
    if NEEDS_QUOTE.search(text):
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return text


def session_file(folder):
    return record.session_dir(folder) / record.SESSION_FILE


def session_title(session):
    """The session's own title, else its first prompt. Scrubbed, because this string becomes a
    folder name and a committed heading, and a first prompt is raw text off the terminal."""
    raw = session.title or (session.prompts or ["untitled session"])[0]
    return record.headline(redact.scrub(raw))


def existing_summary(path):
    """The summary already in a transcript, so a re-render never loses it. The turn index sits
    between the summary and the transcript, so either can end the section."""
    if not Path(path).exists():
        return record.SUMMARY_PENDING
    found = re.search(r"^## Summary\n\n(.*?)\n\n(?=## |<!-- flo-toc -->)", Path(path).read_text(),
                      re.S | re.M)
    return found.group(1).strip() if found else record.SUMMARY_PENDING


TOC_START = "<!-- flo-toc -->"
TOC_END = "<!-- /flo-toc -->"
TOC_LEAD = 7                       # the block's own lines above the first row
TURN_HEADING = re.compile(r"^### (you|[a-z-]+) · (\d{4}-\d{2}-\d{2} \d{2}:\d{2})$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def fenced_lines(lines):
    """Indexes of the lines inside a code fence, or None when a fence never closes."""
    inside, opener = set(), None
    for index, line in enumerate(lines):
        found = FENCE.match(line)
        if opener is None:
            opener = found.group(1) if found else None
            continue
        inside.add(index)
        run = found.group(1) if found else ""
        if run[:1] == opener[0] and len(run) >= len(opener) and not line[found.end():].strip():
            opener = None
    return inside if opener is None else None


def turn_ranges(lines):
    """(label, first line, last line) per turn, 1-based and inclusive. A turn runs up to the next
    one, so its tool calls, results and thinking all sit inside its range. Only real turn headings
    count: an agent's own `### Decisions` is prose, and the timestamp is what tells them apart. A
    heading inside a fence is tool output (flo's own sessions `sed` session files), unless a fence
    never closes: then every heading counts, rather than losing every turn after it."""
    inside = fenced_lines(lines) or set()
    marks = [(i, found.group(1), found.group(2)) for i, line in enumerate(lines)
             if i not in inside and (found := TURN_HEADING.match(line))]
    return [(f"{role} · {stamp}", at + 1, marks[index + 1][0] if index + 1 < len(marks) else len(lines))
            for index, (at, role, stamp) in enumerate(marks)]


def toc_block(ranges, offset):
    """The `## Turns` table, with every line number shifted by the block's own length."""
    rows = [f"| {start + offset}–{end + offset} | {label} |" for label, start, end in ranges]
    return [TOC_START, "## Turns", "",
            "_Line ranges in this file. Read one turn with `sed -n '<first>,<last>p' <this file>`,"
            " rather than reading the transcript. List a turn's tool calls first with"
            " `awk 'NR>=<first> && NR<=<last> && /^\\*\\*/ {print NR\": \"$0}' <this file>`._", "",
            "| lines | turn |", "| --- | --- |", *rows, TOC_END, ""]


def strip_toc(lines):
    """Drops an existing block, so re-rendering or backfilling twice is a no-op."""
    if TOC_START not in lines or TOC_END not in lines:
        return lines
    start, end = lines.index(TOC_START), lines.index(TOC_END)
    tail = lines[end + 1:]
    return lines[:start] + (tail[1:] if tail and not tail[0].strip() else tail)


def with_toc(lines):
    """Inserts the turn index above `## Transcript`. A 764 KB session is 12,000 lines, and an agent
    should read one 200-line turn out of it, not 190k tokens."""
    lines = strip_toc(list(lines))
    ranges = turn_ranges(lines)
    if not ranges or "## Transcript" not in lines:
        return lines
    at = lines.index("## Transcript")
    block = toc_block(ranges, TOC_LEAD + len(ranges) + 2)
    return lines[:at] + block + lines[at:]


def render(session, summary, title=None):
    lines = [
        "---",
        f"agent: {yaml_value(session.agent)}",
        f"session: {yaml_value(session.session_id)}",
        f"cwd: {yaml_value(session.cwd)}",
        f"branch: {yaml_value(session.branch or '-')}",
        f"started: {yaml_value(local_time(session.started).isoformat(timespec='seconds'))}",
        f"ended: {yaml_value(local_time(session.ended).isoformat(timespec='seconds'))}",
        f"source: {yaml_value(session.source)}",
        "---",
        "",
        f"# {title or session_title(session)}",
        "",
        "## Summary",
        "",
        summary,
        "",
        "## Transcript",
        "",
    ]
    # A result is written beside the call it answers, so parallel calls do not read as N calls and
    # then N results. An agent that gives no ids keeps transcript order.
    answers = {turn.call_id: turn for turn in session.turns
               if turn.role in ("result", "error") and turn.call_id}
    asked = {turn.call_id for turn in session.turns if turn.role == "call" and turn.call_id}
    section, since = None, 0
    for turn in session.turns:
        if turn.role in ("result", "error") and turn.call_id in asked:
            continue
        stamp = local_time(turn.timestamp).strftime("%Y-%m-%d %H:%M")
        if turn.role == "you":
            lines += [f"### you · {stamp}", "", record.quote(cap(turn.text, MAX_TEXT_BYTES, session.source)), ""]
            section = "you"
            continue
        # agy rarely writes between calls, so without a split one turn held 12,000 lines.
        too_long = (turn.role == "call" and section == "agent"
                    and "\n".join(lines[since:]).count("\n") > TURN_LINES)
        if turn.role == "agent" or section != "agent" or too_long:
            since = len(lines)
            lines += [f"### {session.agent} · {stamp}", ""]
            section = "agent"
        if turn.role == "agent":
            lines += [cap(turn.text, MAX_TEXT_BYTES, session.source), ""]
        elif turn.role == "think":
            lines += ["<details><summary>thinking</summary>", "",
                      cap(turn.text, MAX_TEXT_BYTES, session.source), "", "</details>", ""]
        elif turn.role == "call":
            lines += call_lines(turn.text, turn.arguments, session.source)
            answer = answers.get(turn.call_id) if turn.call_id else None
            if answer:
                lines += result_lines(answer.text, "error" if answer.role == "error" else None,
                                      session.source)
        else:
            lines += result_lines(turn.text, turn.role, session.source)
    # One list entry can hold many lines (a quoted prompt, a fence), so the file's real lines are
    # what the index must count: join first, then number. Redaction runs before the index is built,
    # because collapsing a key block changes how many lines there are to count.
    body = redact.scrub("\n".join(lines).rstrip())
    return "\n".join(with_toc(body.split("\n"))) + "\n"


# --- reading a transcript flo already wrote ----------------------------------------------------
# Claude Code prunes its own transcripts: 389 of 417 recorded sessions no longer have a source on
# this machine, and none recorded on the other machine ever will. Re-rendering one must therefore
# work from the copy flo already holds, which is the only copy left.

FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.S)


class Recorded:
    """A session read back out of its own transcript. Everything except the turns: those stay in the
    file, because nothing can rebuild them."""
    turns = None

    def __init__(self, **fields):
        self.__dict__.update(fields)


def front_matter(text):
    found = FRONT_MATTER.match(text)
    return {key: value.strip().strip('"')
            for key, value in re.findall(r"^(\w+): (.*)$", found.group(1), re.M)} if found else {}


def recorded_session(path):
    """The session a rendered transcript describes, or None when it is not one."""
    path = Path(path)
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


def hook_transcripts(payload):
    """The transcript a Stop hook is about, as a one-item list, or None when the payload does not
    say (then every transcript is checked, which costs a stat each). Claude sends `transcript_path`,
    agy `transcriptPath`; Cursor sends `conversation_id`, which names its chat folder."""
    path = payload.get("transcript_path") or payload.get("transcriptPath")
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
    """Copies new or grown sessions into the write root and commits them: every transcript, or just
    `only`. Makes no model calls. Returns the number synced."""
    with record.locked():
        state = load_state()
        if needs_migration(state):
            if not quiet:
                print("flo sync: this archive still has the old one-folder-per-chat layout. "
                      "Convert it first with: flo migrate")
            return 0
        adopted = adopt_migrated(state)
        if adopted and not quiet:
            print(f"flo sync: {adopted} session(s) repointed after a migration done elsewhere")
        changed_paths, removed_paths, synced = [], [], 0
        changed_paths += [path for path in [record.ensure_data_root()] if path]
        for reader, source in sources(only):
            stat = source.stat()
            key = str(source)
            seen = state.get(key, {})
            if seen.get("size") == stat.st_size and seen.get("mtime") == stat.st_mtime:
                continue
            session = reader.read_session(source)
            entry = {"size": stat.st_size, "mtime": stat.st_mtime, **{
                k: seen[k] for k in ("file", "folder", "title", "summarised_mtime") if k in seen}}
            state[key] = entry
            if not session or not session.prompts or is_flo_run(session):
                continue
            folder = folder_for(session, entry)
            path = session_file(folder)
            if not record.writable(path):
                continue              # a session recorded by the other machine: read it, never edit
            summary = existing_summary(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(render(session, summary, entry.get("title")))
            entry["folder"], entry["file"] = folder, recorded(path)
            changed_paths.append(path)
            synced += 1
        record.forget()
        index = record.write_index()
        if changed_paths or removed_paths:
            record.commit([*changed_paths, *([index] if index else [])],
                          f"flo sync: {synced} session(s)", removed=removed_paths)
        save_state(state)
    if not quiet:
        if synced:
            print(f"flo sync: {synced} session(s) recorded")
        if record.WRITE == record.ROOT:
            # The unconfigured fallback. Harmless on a deliberate single-repo install, an accident
            # on a split one: config.local.toml is gitignored, so a fresh clone of the code has no
            # data root and records transcripts into the code clone itself.
            print(f"flo sync: recording into the code repo ({record.ROOT}), because no data root "
                  f"is configured. Set one with: flo config write <path>")
    return synced


# --- model calls --------------------------------------------------------------------------------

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
                   else recorded_session(path))
        if not session:
            continue
        with record.locked():
            current = load_state()
            entry = current.setdefault(key, entry)
            path = in_data(entry["file"])
            if session.turns is None:
                # The source is gone, so the turns cannot be re-rendered: patch the file in place.
                path.write_text(replace_summary(path.read_text(), summary, title))
            else:
                path.write_text(render(session, summary, title))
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


def replace_summary(text, summary, title):
    """Swaps the summary and title of a transcript flo already wrote, leaving the turns alone. Used
    when the source transcript is gone, so re-rendering is impossible."""
    text = re.sub(r"^# .*$", lambda _: f"# {title}", text, count=1, flags=re.M)
    text = re.sub(r"(^## Summary\n\n)(.*?)(\n\n(?=## |<!-- flo-toc -->))",
                  lambda found: found.group(1) + summary.strip() + found.group(3),
                  text, count=1, flags=re.S | re.M)
    # The summary sits above the turns, so a longer one moves every range.
    return "\n".join(with_toc(text.rstrip("\n").split("\n"))) + "\n"
