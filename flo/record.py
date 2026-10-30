"""The ticket record: context.md's entry format, the brief built from it, and the lock and commit
every writer goes through.

context.md is newest first at both levels (date sections, entries within a date), and every entry
heading is `### <time> · <verb> · <summary>`. Those headings are the index: `grep -n '^### '` lists
the whole file, which is what lets a brief send the index instead of the file.
"""
import contextlib
import datetime as dt
import fcntl
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / "workflows"
REPOS = ROOT / "repos"
SESSIONS = ROOT / "sessions"
JOURNAL = ROOT / "journal"
STATE = ROOT / ".flo"            # gitignored: lock file, sync state

TICKET_ID = re.compile(r"\b([A-Z][A-Z0-9]{1,15})-(\d+)\b")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")    # any ticket folder name, id or not


def set_root(root):
    """Points every path at another repo. Tests use it to run against a temporary one."""
    global ROOT, WORKFLOWS, REPOS, SESSIONS, JOURNAL, STATE
    ROOT = Path(root)
    WORKFLOWS, REPOS = ROOT / "workflows", ROOT / "repos"
    SESSIONS, JOURNAL, STATE = ROOT / "sessions", ROOT / "journal", ROOT / ".flo"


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


# --- tickets --------------------------------------------------------------------

def ticket_dir(name):
    return WORKFLOWS / name


def ticket_names():
    return sorted(p.name for p in WORKFLOWS.glob("*") if (p / "context.md").exists())


def known_prefixes():
    """Ticket id prefixes worth recognising in free text: the ones existing tickets already use,
    plus FLO_TICKET_PREFIXES. Matching any `[A-Z]+-\\d+` would file chats under UTF-8 and SHA-256."""
    prefixes = {m.group(1) for name in ticket_names() if (m := TICKET_ID.fullmatch(name))}
    prefixes |= {p.strip() for p in os.environ.get("FLO_TICKET_PREFIXES", "").split(",") if p.strip()}
    return prefixes


def ticket_ids_in(text, prefixes=None):
    prefixes = known_prefixes() if prefixes is None else prefixes
    return [m.group(0) for m in TICKET_ID.finditer(text or "") if m.group(1) in prefixes]


def ticket_from_cwd(cwd):
    """The ticket folder containing `cwd`, if any."""
    cwd = Path(cwd).resolve()
    for folder in (cwd, *cwd.parents):
        if folder.parent == WORKFLOWS.resolve() and (folder / "context.md").exists():
            return folder.name
    return None


def git_branch(cwd):
    result = subprocess.run(["git", "-C", str(cwd), "rev-parse", "--abbrev-ref", "HEAD"],
                            capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else ""


def ticket_from_branch(branch):
    """A branch like `PROJ-1234-fix-balance` names its ticket. Any prefix counts here: a branch
    name is deliberate, unlike prose."""
    match = TICKET_ID.search(branch or "")
    return match.group(0) if match else None


def resolve_ticket(cwd):
    """The ticket for work happening in `cwd`: the folder it sits in, else its git branch."""
    return ticket_from_cwd(cwd) or ticket_from_branch(git_branch(cwd))


def ensure_ticket(name, brief=None):
    """Creates the ticket folder if missing. Returns (folder, created)."""
    folder = ticket_dir(name)
    record = folder / "context.md"
    if record.exists():
        return folder, False
    (folder / "logs").mkdir(parents=True, exist_ok=True)
    (folder / "assets").mkdir(exist_ok=True)
    text = f"# {name}\n\n"
    if brief:
        date, time = now_parts()
        text = add_entry(text, date, f"{time} · note · {headline(brief)}", quote(brief))
    record.write_text(text)
    return folder, True


# --- context.md -----------------------------------------------------------------

def add_entry(text, date, heading, body):
    """Inserts one entry, newest first: under today's date section if it exists, else in a new date
    section right below the title."""
    entry = f"### {heading}\n{body}".rstrip()
    date_heading = f"## {date}"
    found = re.search(rf"^{re.escape(date_heading)}[ \t]*$", text, re.M)
    if found:
        return text[:found.end()] + "\n\n" + entry + "\n" + text[found.end():]
    title = re.match(r"^# .*\n\n?", text)
    cut = title.end() if title else 0
    return text[:cut] + date_heading + "\n\n" + entry + "\n\n" + text[cut:]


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


INDEX_RULE = """That index is complete: every entry in context.md has a line in it, newest first, \
and the newest are quoted above in full, so assume those are the relevant ones. Only if the work \
reaches back further, open exactly one entry with `sed -n '<start>,<end>p' context.md`, or one \
session transcript by the path its entry gives. Never read context.md or sessions/ in full."""


def brief(name):
    """What an agent should start a ticket with. Small on purpose: see INDEX_RULE."""
    folder = ticket_dir(name)
    index, newest = history((folder / "context.md").read_text())
    return f"""flo ticket {name} (record: {folder}/context.md)

Every entry, one line each:
---
{index}
---

The newest entries, in full:
---
{newest}
---

{INDEX_RULE}"""


# --- concurrency and git ----------------------------------------------------------

def ensure_state_dir():
    """.flo/ holds machine-local state; its own .gitignore keeps it out of every commit."""
    STATE.mkdir(exist_ok=True)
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
    """Commits exactly `paths`, plus the deletion of `removed` (files flo moved or retired).
    `git commit -- <paths>` ignores whatever else is staged, so a parallel writer's files are never
    swept into this commit. Call it holding the repo lock."""
    git = ["git", "-C", str(ROOT)]
    relative = [str(Path(p).resolve().relative_to(ROOT.resolve())) for p in paths if Path(p).exists()]
    gone = [str(Path(p).resolve().relative_to(ROOT.resolve())) for p in removed if not Path(p).exists()]
    gone = subprocess.run([*git, "ls-files", "-z", "--", *gone], capture_output=True,
                          text=True).stdout.split("\0")[:-1] if gone else []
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
