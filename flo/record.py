"""The chat record: context.md's entry format, the brief built from it, the thread that groups
chats, and the lock and commit every writer goes through.

context.md is newest first at both levels (date sections, entries within a date), and every entry
heading is `### <time> · <verb> · <summary>`. Those headings are the index: `grep -n '^### '` lists
the whole file, which is what lets a brief send the index instead of the file.

Above the first date section sits the header: the title, the `**Thread:**` and `**Related:**` links
that group this chat with others, and the rolling `## Where this stands` block. Entries go below it.

One chat lives in one folder. Folders group by link, not by nesting: a chat names its thread, and
`workflows/_threads/<thread>.md` is a derived index of that thread's chats, regenerated on sync so
it cannot drift.

Code and data are separate repos. ROOT is the code clone; DATA_ROOTS are the repos holding
workflows/, the first of which is where new work is written. Reads resolve across all of them, so a
chat recorded on another machine still briefs here.
"""
import collections
import contextlib
import datetime as dt
import fcntl
import os
import re
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

INBOX = "_inbox"                 # not a valid name, so no chat can ever collide with it
THREADS = "_threads"             # likewise: derived thread indexes live here
NAME_WORDS = 5                   # words in a folder name; session headings use sync.TITLE_WORDS
HEAD_BYTES = 16 * 1024           # enough of a context.md to hold its header and newest heading

TICKET_ID = re.compile(r"\b([A-Z][A-Z0-9]{1,15})-(\d+)\b")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")    # any chat or thread name, id or not


# --- roots ----------------------------------------------------------------------------------

_cache = {}


def forget():
    """Drops the thread scan. Called whenever a root, a folder or a Thread: line changes."""
    _cache.clear()


CONFIG_FILES = ("config.local.toml", "config.toml")   # machine-local first, then the committed one


def config_data_roots(root):
    """The `data` key: one path or a list. `config.local.toml` is gitignored and wins, because which
    data repo a machine writes to is a property of the machine — the office Mac writes to flo-work
    and this one to flo-personal, so a committed value would fight between them.

    Read here rather than through config.py, which imports this module."""
    for name in CONFIG_FILES:
        try:
            with open(Path(root) / name, "rb") as handle:
                value = tomllib.load(handle).get("data")
        except (OSError, tomllib.TOMLDecodeError):
            continue
        if value:
            return [str(entry) for entry in
                    (value.split(os.pathsep) if isinstance(value, str) else value)]
    return []


def resolve_data_roots(root):
    """Where workflows/ live, in order: FLO_DATA, else the `data` key, else the code clone itself
    (one repo, flo's original shape)."""
    found = [p for p in os.environ.get("FLO_DATA", "").split(os.pathsep) if p.strip()]
    found = found or config_data_roots(root)
    roots, seen = [], set()
    for entry in found:
        path = Path(entry.strip()).expanduser().resolve()
        if path not in seen:
            seen.add(path)
            roots.append(path)
    return roots or [Path(root).resolve()]


def set_root(root=None, data=None):
    """Points flo at a code clone and its data roots. Called once on import; tests call it again to
    run against temporary repos, and pass `data` to run with more than one."""
    global ROOT, DATA, DATA_ROOTS, WORKFLOWS, SESSIONS, JOURNAL, STATE
    if root is not None:
        ROOT = Path(root).resolve()
    DATA_ROOTS = [Path(p).resolve() for p in data] if data else resolve_data_roots(ROOT)
    DATA = DATA_ROOTS[0]
    WORKFLOWS = DATA / "workflows"
    SESSIONS, JOURNAL, STATE = DATA / "sessions", DATA / "journal", DATA / ".flo"
    forget()


set_root()


def repos():
    """Every repo flo commits to, longest path first so a data root inside another is matched
    before its parent."""
    ordered = list(dict.fromkeys([*DATA_ROOTS, ROOT]))
    return sorted(ordered, key=lambda path: len(str(path)), reverse=True)


def owning_root(path):
    """The repo `path` belongs to, or None when it belongs to none of them."""
    path = Path(path).resolve()
    for root in repos():
        if path == root or root in path.parents:
            return root
    return None


def relative_to_root(path):
    """`path` as its own repo sees it: the string stored in sync state and in context.md pointers."""
    root = owning_root(path)
    return str(Path(path).resolve().relative_to(root)) if root else str(path)


def workflow_dirs():
    """Every workflows/ directory, write root first."""
    return [root / "workflows" for root in DATA_ROOTS]


def ensure_data_root(root=None):
    """A data root carries its own .gitignore: machine-local state and clip scratch never commit.
    Written on first use, so a bare `git clone` of a data repo is enough to start."""
    root = Path(root or DATA)
    ignore = root / ".gitignore"
    if not ignore.exists() and root.exists():
        ignore.write_text(".flo/\nworkflows/*/trees/\nworkflows/*/.flo-clip\n.DS_Store\n")
        return ignore
    return None


# --- text helpers ---------------------------------------------------------------

def first_line(text):
    return (text.strip().splitlines() or [""])[0].strip()


def headline(text, fallback="recorded", limit=100):
    """One line that never wraps or stops mid-word, because a heading is an index line."""
    line = first_line(text) or fallback
    if len(line) <= limit:
        return line
    return (line[:limit].rsplit(" ", 1)[0] or line[:limit]) + "…"


def quote(text):
    """Every line quoted, so a multi-line question still reads as something the human said."""
    return "\n".join(f"> {line}" if line.strip() else ">" for line in text.strip().splitlines())


def now_parts(moment=None):
    moment = (moment or dt.datetime.now().astimezone())
    return moment.strftime("%Y-%m-%d"), moment.strftime("%I:%M %p")


def utc_stamp():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def slugify(text, words=NAME_WORDS):
    """A folder name from free text: lowercase kebab-case, at most `words` words."""
    parts = [part for part in re.split(r"[^A-Za-z0-9]+", (text or "").lower()) if part]
    return "-".join(parts[:words])


def read_head(path, limit=HEAD_BYTES):
    """The first `limit` bytes of a file, or "". Scanning 200 headers must not read 45 MB."""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read(limit)
    except OSError:
        return ""


# --- chats ----------------------------------------------------------------------

def chat_dir(name):
    """The folder for one chat. Resolved across every data root, so a chat recorded on the other
    machine is found where it is; a chat that exists nowhere yet belongs to the write root."""
    for folder in workflow_dirs():
        if (folder / name / "context.md").exists():
            return folder / name
    return WORKFLOWS / name


def chat_names():
    """Every chat in every data root. `_inbox` and `_threads` hold no context.md, so neither is
    ever listed, and NAME forbids a leading underscore, so neither can be minted."""
    names = set()
    for folder in workflow_dirs():
        names |= {path.name for path in folder.glob("*") if (path / "context.md").exists()}
    return sorted(names)


def chat_exists(name):
    return (chat_dir(name) / "context.md").exists()


def mint_name(text, when=None, taken=None):
    """A newly minted folder name: `<slug>-<YYYYMMDD>`, escalating to `-HHMM` only when that day's
    name is already taken. Not every name carries a time: always-on uniqueness would add characters
    to every name typed into `flo brief`, and the thread link already carries the grouping."""
    when = when or dt.datetime.now().astimezone()
    taken = chat_exists if taken is None else taken
    stem = slugify(text) or "chat"
    candidates = [f"{stem}-{when:%Y%m%d}", f"{stem}-{when:%Y%m%d}-{when:%H%M}"]
    candidates += [f"{candidates[1]}-{n}" for n in range(2, 100)]
    return next((name for name in candidates if not taken(name)), f"{candidates[1]}-{os.getpid()}")


def ensure_chat(name, brief=None, thread=None):
    """Creates the chat folder if missing. Returns (folder, created)."""
    folder = chat_dir(name)
    record = folder / "context.md"
    if record.exists():
        text = record.read_text()
        if thread and not thread_in(text):
            record.write_text(set_links(text, thread=thread))
            forget()
        return folder, False
    ensure_data_root(owning_root(folder) or DATA)
    (folder / "logs").mkdir(parents=True, exist_ok=True)
    (folder / "assets").mkdir(exist_ok=True)
    text = f"# {name}\n\n"
    if thread:
        text = set_links(text, thread=thread)
    if brief:
        date, time = now_parts()
        text = add_entry(text, date, f"{time} · note · {headline(brief)}", quote(brief))
    record.write_text(text)
    forget()
    return folder, True


def chat_from_cwd(cwd):
    """The chat folder containing `cwd`, if any."""
    cwd = Path(cwd).resolve()
    roots = {folder.resolve() for folder in workflow_dirs()}
    for folder in (cwd, *cwd.parents):
        if folder.parent in roots and (folder / "context.md").exists():
            return folder.name
    return None


def git_branch(cwd):
    result = subprocess.run(["git", "-C", str(cwd), "rev-parse", "--abbrev-ref", "HEAD"],
                            capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else ""


def thread_from_branch(branch):
    """A branch like `PROJ-1234-fix-balance` names its thread. Any prefix counts here: a branch
    name is deliberate, unlike prose."""
    match = TICKET_ID.search(branch or "")
    return match.group(0) if match else None


def resolve_target(cwd):
    """What work in `cwd` is about: the chat folder it sits in, else the thread its branch names."""
    return chat_from_cwd(cwd) or thread_from_branch(git_branch(cwd))


def known_prefixes():
    """Ticket id prefixes worth recognising in free text: the ones existing threads and chats
    already use, plus FLO_TICKET_PREFIXES. Matching any `[A-Z]+-\\d+` would file chats under UTF-8
    and SHA-256."""
    names = set(thread_names()) | set(chat_names())
    prefixes = {m.group(1) for name in names if (m := TICKET_ID.fullmatch(name))}
    prefixes |= {p.strip() for p in os.environ.get("FLO_TICKET_PREFIXES", "").split(",") if p.strip()}
    return prefixes


def ticket_ids_in(text, prefixes=None):
    prefixes = known_prefixes() if prefixes is None else prefixes
    return [m.group(0) for m in TICKET_ID.finditer(text or "") if m.group(1) in prefixes]


# --- threads --------------------------------------------------------------------

THREAD_LINE = re.compile(r"^\*\*Thread:\*\*[ \t]*\[([^\]]+)\][^\n]*\n?", re.M)
RELATED_LINE = re.compile(r"^\*\*Related:\*\*[ \t]*([^\n]*)\n?", re.M)
LINK_NAME = re.compile(r"\[([^\]]+)\]")


def thread_in(text):
    found = THREAD_LINE.search(text or "")
    return found.group(1).strip() if found else None


def related_in(text):
    found = RELATED_LINE.search(text or "")
    return LINK_NAME.findall(found.group(1)) if found else []


def set_links(text, thread=None, related=None):
    """Rewrites a context.md's `**Thread:**` and `**Related:**` lines, keeping the rest. None leaves
    a field alone; "" or [] removes it. Links are relative, so they work when browsing on GitHub."""
    thread = thread_in(text) if thread is None else thread
    related = related_in(text) if related is None else related
    text = RELATED_LINE.sub("", THREAD_LINE.sub("", text))
    lines = []
    if thread:
        lines.append(f"**Thread:** [{thread}](../{THREADS}/{thread}.md)")
    if related:
        lines.append("**Related:** " + ", ".join(
            f"[{name}](../{name}/context.md)" for name in sorted(set(related))))
    title = re.match(r"^#[^\n]*\n", text)
    cut = title.end() if title else 0
    tail = text[cut:].lstrip("\n")
    block = "\n" + "\n".join(lines) + "\n" if lines else ""
    return text[:cut] + block + ("\n" + tail if tail else "")


def thread_of(name):
    """The thread a chat belongs to: its `**Thread:**` link, else its own name when a thread index
    is filed under it (the ticket folders that predate threads)."""
    record = chat_dir(name) / "context.md"
    found = thread_in(read_head(record)) if record.exists() else None
    return found or (name if find_thread_index(name).exists() else None)


def thread_names():
    return sorted(thread_map())


def thread_map():
    """{thread: [chat, ...]} across every data root, members newest-modified first.

    Built from one bounded read per context.md: 200 headers, not 45 MB. A folder named after a
    thread is its own member, so the ticket folders that predate threads keep briefing."""
    if "threads" in _cache:
        return _cache["threads"]
    found = collections.defaultdict(list)
    for folder in workflow_dirs():
        for path in folder.glob("*/context.md"):
            name = path.parent.name
            thread = thread_in(read_head(path))
            if thread:
                found[thread].append((path.stat().st_mtime, name))
        for path in (folder / THREADS).glob("*.md"):
            found.setdefault(path.stem, [])
    for thread in list(found):
        if chat_exists(thread) and thread not in [name for _, name in found[thread]]:
            found[thread].append(((chat_dir(thread) / "context.md").stat().st_mtime, thread))
    _cache["threads"] = {thread: [name for _, name in sorted(members, reverse=True)]
                         for thread, members in found.items()}
    return _cache["threads"]


def thread_members(thread):
    return thread_map().get(thread, [])


def is_thread(name):
    """A ticket id always names a thread; any other name does only once chats point at it. So
    `flo PROJ-9999 "..."` opens a thread, and `flo my-spike "..."` opens a chat."""
    return bool(TICKET_ID.fullmatch(name)) or name in thread_map()


def thread_index(thread, root=None):
    return (Path(root) if root else DATA) / "workflows" / THREADS / f"{thread}.md"


def find_thread_index(thread):
    """A thread's index where it actually is: a work thread's index lives in the work data repo,
    even when briefing it from the machine that only reads that repo."""
    for folder in workflow_dirs():
        path = folder / THREADS / f"{thread}.md"
        if path.exists():
            return path
    members = thread_members(thread)
    root = owning_root(chat_dir(members[0])) if members else None
    return thread_index(thread, root)


def chat_summary(name):
    """One line for a thread index: the chat's newest entry heading, which sits just below the
    header, so a bounded read finds it."""
    text = read_head(chat_dir(name) / "context.md")
    found = re.search(r"^### (.*)$", text, re.M)
    return headline(found.group(1), limit=90) if found else "(no entries yet)"


def write_thread_index(thread):
    """Regenerates `workflows/_threads/<thread>.md`, returning (written, removed). Derived on every
    sync, so it cannot drift: a brief on a thread costs the same whether it holds two chats or
    twenty. A thread whose last chat left loses its index rather than keeping an empty one."""
    members = thread_members(thread)
    path = find_thread_index(thread)
    if not members:
        if path.exists():
            path.unlink()
            forget()
            return None, path
        return None, None
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = "\n".join(f"- [{name}](../{name}/context.md) — {chat_summary(name)}" for name in members)
    path.write_text(f"# {thread}\n\n_Derived by flo on every sync; edits here are overwritten._\n\n"
                    f"{len(members)} chat(s), newest first:\n\n{rows}\n")
    return path, None


def refresh_threads(threads):
    """Regenerates the indexes of every thread named, as (changed, removed) path lists."""
    changed, removed = [], []
    for thread in dict.fromkeys(name for name in threads if name):
        written, gone = write_thread_index(thread)
        changed += [written] if written else []
        removed += [gone] if gone else []
    return changed, removed


def set_thread(name, thread):
    """Points a chat at a thread (or clears it with ""), regenerating both threads' indexes.
    Returns (changed, removed) paths to commit."""
    record = chat_dir(name) / "context.md"
    was = thread_in(record.read_text())
    record.write_text(set_links(record.read_text(), thread=thread or ""))
    forget()
    changed, removed = refresh_threads([was, thread])
    return [record, *changed], removed


def add_related(name, others):
    """Cross-references chats both ways, so either one found first leads to the other."""
    changed = []
    for first, second in [(name, other) for other in others] + [(other, name) for other in others]:
        record = chat_dir(first) / "context.md"
        if not record.exists() or first == second:
            continue
        text = record.read_text()
        links = related_in(text)
        if second not in links:
            record.write_text(set_links(text, related=[*links, second]))
            changed.append(record)
    return changed


# --- context.md -----------------------------------------------------------------

DATE_SECTION = re.compile(r"^## \d{4}-\d{2}-\d{2}[ \t]*$", re.M)
STATE_HEADING = "## Where this stands"
STATE_MARK = re.compile(r"^<!-- flo-state: entries=(\d+) -->[ \t]*\n?", re.M)


def split_header(text):
    """(header, date sections). The header is the title, the thread links and the state-of-play
    block: everything above the first date section, which is where a new entry goes."""
    found = DATE_SECTION.search(text)
    return (text[:found.start()], text[found.start():]) if found else (text, "")


def entry_count(text):
    return sum(1 for line in text.splitlines() if line.startswith("### "))


def add_entry(text, date, heading, body):
    """Inserts one entry, newest first: under today's date section if it exists, else in a new date
    section right below the header."""
    entry = f"### {heading}\n{body}".rstrip()
    date_heading = f"## {date}"
    found = re.search(rf"^{re.escape(date_heading)}[ \t]*$", text, re.M)
    if found:
        return text[:found.end()] + "\n\n" + entry + "\n" + text[found.end():]
    header, sections = split_header(text)
    return header.rstrip("\n") + "\n\n" + date_heading + "\n\n" + entry + "\n\n" + sections


def replace_entry(text, marker, heading, body):
    """Rewrites the entry whose body contains `marker` (a session path). Only used on `session`
    entries flo wrote itself, when their summary arrives. Returns None if no entry has the marker."""
    lines = text.splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if line.startswith("### ")]
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(lines)
        while end > start + 1 and (lines[end - 1].startswith("## ") or not lines[end - 1].strip()):
            end -= 1
        if marker in "".join(lines[start:end]):
            entry = f"### {heading}\n{body}".rstrip() + "\n"
            return "".join(lines[:start]) + entry + "".join(lines[end:])
    return None


def state_of_play(text):
    """(the block, how many entries it was written from). (None, 0) when there is none yet."""
    found = re.search(rf"^{re.escape(STATE_HEADING)}[ \t]*\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    if not found:
        return None, 0
    mark = STATE_MARK.search(found.group(1))
    body = STATE_MARK.sub("", found.group(1)).strip()
    return (body or None), int(mark.group(1)) if mark else 0


def set_state_of_play(text, body):
    """Writes the rolling "where this stands" block into the header, stamped with the entry count it
    was written from, so the next sync knows whether it is still current."""
    stale = re.compile(rf"^{re.escape(STATE_HEADING)}[ \t]*\n.*?(?=^## |\Z)", re.S | re.M)
    text = stale.sub("", text)
    header, sections = split_header(text)
    block = (f"{STATE_HEADING}\n<!-- flo-state: entries={entry_count(text)} -->\n\n"
             f"{body.strip()}\n\n")
    return header.rstrip("\n") + "\n\n" + block + sections


def history(text, keep=2, budget=4000, max_index=40):
    """(index, newest) for a brief.

    `index` is one numbered line per entry, newest first, capped at `max_index` lines with a count
    of the rest, so an agent can expand one entry by line range instead of reading the file.
    `newest` is the top of the file verbatim: the newest `keep` entries, capped at `budget` bytes,
    except that the newest entry always goes in whole (a cut answer is worse than none)."""
    lines = text.splitlines()
    marks = [(i + 1, line[4:].strip()) for i, line in enumerate(lines) if line.startswith("### ")]
    if not marks:
        return "(nothing recorded yet)", text.strip()
    index = "\n".join(f"L{number}: {heading}" for number, heading in marks[:max_index])
    if len(marks) > max_index:
        index += (f"\n… {len(marks) - max_index} older entries, find them with "
                  f"`grep -n '^### ' context.md`")
    ends = [number - 1 for number, _ in marks[1:]] + [len(lines)]
    cut = ends[0]
    for i in range(1, min(keep, len(marks))):
        if len("\n".join(lines[:ends[i]])) > budget:
            break
        cut = ends[i]
    return index, "\n".join(lines[:cut]).strip()


READ_ONE = """Only if the work reaches back further, open exactly one entry with \
`sed -n '<start>,<end>p' context.md`, or one session transcript by the path its entry gives — every \
transcript carries a `## Turns` table of line ranges, so read one turn with `sed -n` too. Never \
read context.md or a transcript in full."""

NEWEST_RULE = ("That index is complete: every entry in context.md has a line in it, newest first, "
               "and the newest are quoted above in full, so assume those are the relevant "
               f"ones. {READ_ONE}")

STANDS_RULE = ("That index is complete: every entry in context.md has a line in it, newest first, "
               "and the block above is where the work stands now, so start from it rather than "
               f"from the oldest entry. {READ_ONE}")

THREAD_RULE = """Open the one chat that looks relevant and read its context.md the same way: its \
index first. Do not open them all."""


def chat_brief(name):
    """What an agent should start a chat with. Small on purpose: see NEWEST_RULE."""
    folder = chat_dir(name)
    text = (folder / "context.md").read_text()
    index, newest = history(text)
    stands, _ = state_of_play(text)
    thread = thread_of(name)
    lines = [f"flo chat {name} (record: {folder}/context.md)"]
    if thread:
        others = [member for member in thread_members(thread) if member != name]
        lines.append(f"thread {thread}: {len(others)} other chat(s), index: "
                     f"{find_thread_index(thread)}")
    related = related_in(text)
    if related:
        lines.append(f"related: {', '.join(related)}")
    body = [f"""
Every entry, one line each:
---
{index}
---
"""]
    if stands:
        body.append(f"""Where this stands:
---
{stands}
---
""")
    else:
        body.append(f"""The newest entries, in full:
---
{newest}
---
""")
    rule = STANDS_RULE if stands else NEWEST_RULE
    return "\n".join(lines) + "\n" + "\n".join(body) + "\n" + rule


def thread_brief(thread):
    """A brief on a thread: its derived index, which lists every chat with a one-line summary. Flat
    however many chats the thread accrues. A thread of one is briefed as that chat."""
    members = thread_members(thread)
    if len(members) == 1:
        return chat_brief(members[0])
    if not members:
        return f"flo thread {thread}: no chats in it yet."
    path = find_thread_index(thread)
    if not path.exists():
        write_thread_index(thread)
    return (f"flo thread {thread} ({len(members)} chats, index: {path})\n\n---\n"
            f"{path.read_text().strip()}\n---\n\n{THREAD_RULE}")


def brief(name):
    """The brief for whatever `name` is: one chat, or a thread of them."""
    if is_thread(name) and not (chat_exists(name) and thread_of(name) != name):
        return thread_brief(name)
    return chat_brief(name)


def has_record(name):
    return chat_exists(name) or bool(thread_members(name))


# --- concurrency and git ----------------------------------------------------------

def ensure_state_dir():
    """.flo/ holds machine-local state; its own .gitignore keeps it out of every commit. It lives in
    the write data root, so two machines sharing a code clone never share a sync state."""
    STATE.mkdir(parents=True, exist_ok=True)
    ignore = STATE / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n")


@contextlib.contextmanager
def locked(name="repo", wait=True):
    """An exclusive lock under .flo/. Every write to a shared file and every commit holds the
    "repo" lock, so two agents finishing together cannot lose an entry or collide on index.lock.
    With wait=False it raises BlockingIOError instead of waiting. Not reentrant: never take the
    same lock twice in one process."""
    ensure_state_dir()
    with open(STATE / f"{name}.lock", "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def write_entry(record, heading, body, message, extra_paths=()):
    """Adds one entry to `record` and commits it with `extra_paths`, all under the repo lock. The
    file is re-read inside the lock, so an entry a parallel writer just added is kept."""
    date, _ = now_parts()
    with locked():
        record.write_text(add_entry(record.read_text(), date, heading, body))
        commit([record, *extra_paths], message)


def commit(paths, message, removed=()):
    """Commits exactly `paths`, plus the deletion of `removed` (files flo moved or retired), in
    whichever repo owns each: code and data are separate repos, and one sync can touch both.
    `git commit -- <paths>` ignores whatever else is staged, so a parallel writer's files are never
    swept into this commit. Call it holding the repo lock."""
    groups = collections.defaultdict(lambda: ([], []))
    for path in paths:
        if Path(path).exists() and (root := owning_root(path)):
            groups[root][0].append(relative_to_root(path))
    for path in removed:
        if not Path(path).exists() and (root := owning_root(path)):
            groups[root][1].append(relative_to_root(path))
    for root in sorted(groups):
        commit_in(root, *groups[root], message)


def commit_in(root, relative, removed, message):
    if not (root / ".git").exists():
        return
    git = ["git", "-C", str(root)]
    gone = subprocess.run([*git, "ls-files", "-z", "--", *removed], capture_output=True,
                          text=True).stdout.split("\0")[:-1] if removed else []
    if not relative and not gone:
        return
    if relative:
        subprocess.run([*git, "add", "--", *relative], check=True)
    if gone:
        subprocess.run([*git, "rm", "-q", "--cached", "--", *gone], check=True)
    if subprocess.run([*git, "diff", "--cached", "--quiet", "--", *relative, *gone]).returncode == 0:
        return
    subprocess.run([*git, "commit", "-q", "--no-verify", "-m", message, "--", *relative, *gone],
                   check=True)


def assets_in(text, folder):
    """The assets/ files a question references, committed with it so the reference never dangles."""
    return [folder / m for m in re.findall(r"assets/[\w.\-]+", text) if (folder / m).exists()]
