"""The archive: where sessions live, the derived index over them, and the lock and commit every
writer goes through.

**One session, one folder.** A folder is `workflows/<YYYYMMDD>-<HHMMSS>-<slug>-<sid8>/`, holding
the session's own `session.md`. The date and start time come first so `ls` sorts chronologically;
the slug comes from the session's own title; `sid8` is the first eight characters of the agent's
session id, which makes the name unique without a counter and traceable back to the source transcript.

Nothing groups folders and nothing routes a session anywhere; DESIGN.md ("One session, one
folder") says why.

**Recall is search, not structure.** `workflows/INDEX.md` is one line per session — date, folder,
title, summary — regenerated from the folders on every sync, so it cannot drift. It is a search
index and not context: it grows with every session, so nothing ever prints it whole.
`brief()` greps it and returns the matching lines.

Code and data are separate repos. `roots.code` is the code clone; `roots.read` are the repos
holding workflows/, and `roots.write` is the one this machine records into. Reads resolve across all of them, so a
session recorded on another machine is still found here, and `write` is a single path because two
write roots would either duplicate every session or silently pick one.
"""
import collections
import contextlib
import dataclasses
import datetime as dt
import fcntl
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

CODE = Path(__file__).resolve().parent.parent   # this clone, wherever it was put

INDEX_FILE = "INDEX.md"          # derived, at the root of each repo's workflows/
SESSION_FILE = "session.md"      # the one file a session folder holds
SUMMARY_PENDING = "_Not summarised yet._"
NAME_WORDS = 5                   # words in the slug of a folder name
HEAD_BYTES = 16 * 1024           # enough of a file to hold its frontmatter, title and summary
BRIEF_DAYS = 14                  # how far back a brief with no search term reaches
BRIEF_HITS = 25                  # index lines one brief will print

# A folder flo minted: the date, the start time (folders minted before it was added have none), a
# slug, and the session id's first eight characters. Only the date and the id are ever read back.
FOLDER = re.compile(r"(\d{8})-(?:(\d{6})-)?(.+)-([0-9a-z]{1,8})\Z")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")


# --- roots ----------------------------------------------------------------------------------

_cache = {}


def forget():
    """Drops the index scan. Called whenever a root or a session folder changes."""
    _cache.clear()


CONFIG_FILES = ("config.local.toml", "config.toml")   # machine-local first, then the committed one


def as_paths(value):
    """A config value as a list of paths: a list, or one string that may hold several separated by
    the platform's path separator (what the old `data` key looked like)."""
    if value is None:
        return []
    entries = (value.split(os.pathsep) if isinstance(value, str) else [str(v) for v in value])
    found, seen = [], set()
    for entry in entries:
        if not entry.strip():
            continue
        path = Path(entry.strip()).expanduser().resolve()
        if path not in seen:
            seen.add(path)
            found.append(path)
    return found


def config_roots(root):
    """(read roots, write root, error) as configured, or ([], None, None).

    The current shape is `read = [...]` and `write = "..."`. The old `data` key still works and
    means what it always did: reads span every entry, writes go to the first.

    `write` takes exactly one path. A one-element list is accepted, for symmetry with `read`; two or
    more is a configuration error rather than a silent choice of one, because two write roots would
    either duplicate every session or quietly drop half of them."""
    for name in CONFIG_FILES:
        try:
            with open(Path(root) / name, "rb") as handle:
                values = tomllib.load(handle)
        except (OSError, tomllib.TOMLDecodeError):
            continue
        if "read" in values or "write" in values:
            write = as_paths(values.get("write"))
            error = (f"{name}: write takes one path, got {len(write)}. Two write roots would "
                     f"duplicate every session — put the rest in read = [...]."
                     if len(write) > 1 else None)
            return as_paths(values.get("read")), (write[0] if write else None), error
        if values.get("data"):
            found = as_paths(values["data"])
            return found, (found[0] if found else None), None
    return [], None, None


@dataclasses.dataclass(frozen=True)
class Roots:
    """Where flo reads and writes: one value, replaced whole, so its paths can never disagree.

    `read` always starts with `write`: the write root is readable whether or not it is listed."""
    code: Path                    # the code clone
    read: tuple                   # every data root searched, write root first
    write: Path                   # the one data root this machine records into
    error: str | None = None      # a configuration problem to report before any command runs

    @property
    def workflows(self):
        return self.write / "workflows"

    @property
    def state(self):
        """Machine-local: `.flo/` is gitignored, so a second machine sharing the repo keeps its own."""
        return self.write / ".flo"

    @classmethod
    def of(cls, code, read, write=None, error=None):
        """Roots from explicit paths. `write` defaults to the first of `read`."""
        read = [Path(p).resolve() for p in read]
        write = Path(write).resolve() if write else read[0]
        return cls(Path(code).resolve(), (write, *[r for r in read if r != write]), write, error)

    @classmethod
    def configured(cls, code):
        """Roots as this machine is configured. FLO_DATA overrides config and means the old shape:
        write to the first, read all of them. With nothing configured, data stays in the code clone
        — flo's original single-repo shape, and still what a fresh install does."""
        override = as_paths(os.environ.get("FLO_DATA", ""))
        reads, write, error = (override, None, None) if override else config_roots(code)
        if not reads and not write:
            return cls.of(code, [code], error=error)
        return cls.of(code, reads or [write], write, error)


roots = Roots.configured(CODE)


def set_root(code=None, data=None, write=None):
    """Points flo at a code clone and its data roots: `data` for the read roots, `write` to record
    into one that is not the first; with no `data`, as configured. Returns the Roots it replaced."""
    global roots
    previous = roots
    code = Path(code).resolve() if code is not None else roots.code
    roots = Roots.of(code, data, write) if data else Roots.configured(code)
    forget()
    return previous


@contextlib.contextmanager
def using(code=None, data=None, write=None):
    """set_root() for the length of a block, then back to what was there before."""
    previous = set_root(code, data, write)
    try:
        yield roots
    finally:
        _restore(previous)


def _restore(previous):
    global roots
    roots = previous
    forget()


def repos():
    """Every repo flo commits to, longest path first so a data root inside another is matched before
    its parent."""
    ordered = list(dict.fromkeys([*roots.read, roots.code]))
    return sorted(ordered, key=lambda path: len(str(path)), reverse=True)


def owning_root(path):
    """The repo `path` belongs to, or None when it belongs to none of them."""
    path = Path(path).resolve()
    for root in repos():
        if path == root or root in path.parents:
            return root
    return None


def relative_to_root(path):
    """`path` as its own repo sees it: the string stored in the sync state and in the index."""
    root = owning_root(path)
    return str(Path(path).resolve().relative_to(root)) if root else str(path)


def workflow_dirs():
    """Every workflows/ directory, write root first."""
    return [root / "workflows" for root in roots.read]


def writable(path):
    """Whether flo may rewrite `path`: only the write root is ever modified, so a second root can be
    searched from this machine without this machine editing it."""
    return owning_root(path) == roots.write


def ensure_data_root(root=None):
    """A data root carries its own .gitignore: machine-local state never commits. Written on first
    use, so a bare `git clone` of a data repo is enough to start."""
    root = Path(root or roots.write)
    ignore = root / ".gitignore"
    if not ignore.exists() and root.exists():
        ignore.write_text(".flo/\n.DS_Store\n")
        return ignore
    return None


# --- text helpers ---------------------------------------------------------------

def first_line(text):
    return (text.strip().splitlines() or [""])[0].strip()


def headline(text, fallback="recorded", limit=100):
    """One line that never wraps or stops mid-word, because an index line is read at a glance."""
    line = first_line(text) or fallback
    if len(line) <= limit:
        return line
    return (line[:limit].rsplit(" ", 1)[0] or line[:limit]) + "…"


def quote(text):
    """Every line quoted, so a multi-line prompt still reads as something the human said."""
    return "\n".join(f"> {line}" if line.strip() else ">" for line in text.strip().splitlines())


def now_parts(moment=None):
    moment = (moment or dt.datetime.now().astimezone())
    return moment.strftime("%Y-%m-%d"), moment.strftime("%I:%M %p")


def utc_stamp():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def slugify(text, words=NAME_WORDS):
    """A folder slug from free text: lowercase kebab-case, at most `words` words."""
    parts = [part for part in re.split(r"[^A-Za-z0-9]+", (text or "").lower()) if part]
    return "-".join(parts[:words])


def read_head(path, limit=HEAD_BYTES):
    """The first `limit` bytes of a file, or "". Indexing 400 sessions must not read 45 MB."""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read(limit)
    except OSError:
        return ""


# --- session folders --------------------------------------------------------------

def sid8(session_id):
    """The first eight alphanumeric characters of a session id. Enough to make a folder name unique
    without a counter, and enough to find the source transcript it came from."""
    clean = re.sub(r"[^A-Za-z0-9]", "", str(session_id or "")).lower()
    return clean[:8] or "00000000"


def folder_name(title, started, session_id):
    """`<YYYYMMDD>-<HHMMSS>-<slug>-<sid8>`. Date and local start time first so the folders sort
    chronologically, within a day too; the id last so two sessions about one subject never collide.

    Folders minted before the time was added are `<YYYYMMDD>-<slug>-<sid8>`. They are never renamed
    (a pinned name is kept for good), and everything that reads a name back accepts both."""
    return f"{started:%Y%m%d-%H%M%S}-{slugify(title) or 'session'}-{sid8(session_id)}"


def session_dirs():
    """Every session folder in every data root, write root first."""
    found = []
    for folder in workflow_dirs():
        if folder.is_dir():
            found += sorted(path for path in folder.iterdir()
                            if (path / SESSION_FILE).is_file())
    return found


def session_dir(name):
    """The folder called `name`, wherever it is; a folder that exists nowhere yet belongs to the
    write root."""
    for folder in workflow_dirs():
        if (folder / name / SESSION_FILE).is_file():
            return folder / name
    return roots.workflows / name


def session_exists(name):
    return (session_dir(name) / SESSION_FILE).is_file()


def find_by_id(session_id):
    """The folder already holding this session, found by the id in its name.

    The sync state pins a folder once it is minted, but the state is machine-local and gitignored:
    without this, a lost state or a folder that arrived over git would be re-recorded under a second
    name. The slug can also change under us — an agent's title arrives late, and a summary rewrites
    it — so the id is the only stable part of the name to match on."""
    suffix = f"-{sid8(session_id)}"
    for folder in workflow_dirs():
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob(f"*{suffix}")):
            if (path / SESSION_FILE).is_file():
                return path
    return None


def ensure_session_dir(name):
    """Creates the folder if missing. Returns (folder, created)."""
    folder = session_dir(name)
    if (folder / SESSION_FILE).is_file():
        return folder, False
    ensure_data_root(owning_root(folder) or roots.write)
    folder.mkdir(parents=True, exist_ok=True)
    forget()
    return folder, True


# --- the derived index ------------------------------------------------------------

INDEX_HEAD = """# flo index

_Derived by flo on every sync; edits here are overwritten._

_Search it, never read it whole — `grep -i '<term>' INDEX.md`, or `flo brief <term>`._
"""

FRONT_KEYS = re.compile(r"^(\w+): (.*)$", re.M)


def digest(folder):
    """(date, title, summary) for one session folder, by bounded read: the frontmatter, the title
    and the Summary all sit at the top of a session.md."""
    text = read_head(folder / SESSION_FILE, 8 * 1024)
    front = dict(FRONT_KEYS.findall(text.split("\n---\n", 1)[0])) if text.startswith("---") else {}
    started = front.get("started", "").strip('"')[:10]
    if not started:
        found = FOLDER.match(folder.name)
        started = f"{found.group(1)[:4]}-{found.group(1)[4:6]}-{found.group(1)[6:]}" if found else "?"
    title = found.group(1).strip() if (found := re.search(r"^# (.*)$", text, re.M)) else folder.name
    body = re.search(r"^## Summary\n\n(.*?)(?:\n\n|\Z)", text, re.S | re.M)
    summary = first_line(body.group(1)) if body else ""
    if summary == SUMMARY_PENDING:
        summary = ""     # an index line says nothing by saying "not summarised yet" 53 times
    return started, headline(title, limit=90), headline(summary, fallback="", limit=160)


def index_line(folder):
    started, title, summary = digest(folder)
    return f"- {started} · `{folder.name}` · {title}" + (f" — {summary}" if summary else "")


def index_path(root=None):
    return (Path(root) if root else roots.write) / "workflows" / INDEX_FILE


def write_index(root=None):
    """Regenerates one root's index from its folders, newest first. Derived on every sync, so it
    cannot drift. Returns the path, or None when the root holds no sessions."""
    root = Path(root or roots.write)
    folder = root / "workflows"
    if not folder.is_dir():
        return None
    sessions = sorted((path for path in folder.iterdir() if (path / SESSION_FILE).is_file()),
                      key=lambda path: path.name, reverse=True)
    path = index_path(root)
    if not sessions:
        return None
    rows = "\n".join(index_line(session) for session in sessions)
    path.write_text(f"{INDEX_HEAD}\n{len(sessions)} session(s), newest first:\n\n{rows}\n")
    forget()
    return path


def index_lines():
    """Every index line across every root, newest first. Falls back to reading the folders when a
    root has no index yet, so a brief works before the first sync writes one."""
    if "index" in _cache:
        return _cache["index"]
    found = []
    for root in roots.read:
        path = index_path(root)
        if path.is_file():
            found += [line for line in path.read_text().splitlines() if line.startswith("- ")]
        else:
            found += [index_line(folder) for folder in (root / "workflows").iterdir()
                      if (folder / SESSION_FILE).is_file()] if (root / "workflows").is_dir() else []
    _cache["index"] = sorted(found, reverse=True)
    return _cache["index"]


def search(term, limit=BRIEF_HITS):
    """Index lines matching `term`, newest first: a case-insensitive substring over the whole line,
    so a ticket id, a repo name or one word of a title all find it. Returns (hits, how many more)."""
    needle = (term or "").strip().lower()
    hits = [line for line in index_lines() if needle in line.lower()]
    return hits[:limit], max(0, len(hits) - limit)


def recent(days=BRIEF_DAYS, limit=BRIEF_HITS):
    """Index lines from the last `days` days, newest first."""
    cutoff = (dt.datetime.now().astimezone() - dt.timedelta(days=days)).strftime("%Y-%m-%d")
    hits = [line for line in index_lines() if line[2:12] >= cutoff]
    return hits[:limit], max(0, len(hits) - limit)


# --- the brief --------------------------------------------------------------------

READ_ONE = """Open only the sessions that look relevant. Each folder holds a `session.md` whose \
`## Turns` table lists line ranges: read one turn with `sed -n '<first>,<last>p' <the file>`. \
Never read a session.md or INDEX.md in full — they run to hundreds of thousands of tokens."""

NOTHING = """No session matches. That is a complete answer: nothing about this was recorded. \
Carry on — this session will be the first, and flo records it when it ends."""


def session_brief(name):
    """One session, by its folder name: its own summary and where to read it. The one case where
    there is something more specific to say than a list of lines."""
    folder = session_dir(name)
    text = read_head(folder / SESSION_FILE)
    front = dict(FRONT_KEYS.findall(text.split("\n---\n", 1)[0])) if text.startswith("---") else {}
    body = re.search(r"^## Summary\n\n(.*?)(?=\n## |\n<!-- flo-toc -->|\Z)", text, re.S | re.M)
    head = " · ".join(filter(None, [
        f"flo session {name}", front.get("agent"), front.get("started", "").strip('"')[:16],
        f"cwd {front['cwd']}" if front.get("cwd") else None]))
    return (f"{head}\n(transcript: {folder / SESSION_FILE})\n\n"
            f"---\n{body.group(1).strip() if body else '(not summarised yet)'}\n---\n\n{READ_ONE}")


def brief(term=None, days=BRIEF_DAYS, limit=BRIEF_HITS):
    """What an agent should read before working on something.

    An exact folder name briefs that session. Any other term searches the index. No term at all
    shows the last `days` days, which is what a session starting cold wants."""
    if term and session_exists(term):
        return session_brief(term)
    hits, more = search(term, limit) if term else recent(days, limit)
    what = f"matching '{term}'" if term else f"from the last {days} days"
    if not hits:
        return (f"flo: no session {what}.\n\n{NOTHING}" if term
                else f"flo: nothing recorded in the last {days} days.\n\n{NOTHING}")
    tail = (f"\n… {more} more, find them with: flo brief '{term}'" if more else "")
    return (f"flo: {len(hits)} session(s) {what}, newest first:\n\n---\n"
            + "\n".join(hits) + f"{tail}\n---\n\n{READ_ONE}")


# --- concurrency and git ----------------------------------------------------------

def ensure_state_dir():
    """.flo/ holds machine-local state; its own .gitignore keeps it out of every commit. It lives in
    the write root, so two machines sharing a code clone never share a sync state."""
    roots.state.mkdir(parents=True, exist_ok=True)
    ignore = roots.state / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n")


@contextlib.contextmanager
def locked(name="repo", wait=True):
    """An exclusive lock under .flo/. Every write to a shared file and every commit holds the "repo"
    lock, so two agents finishing together cannot lose a session or collide on index.lock. With
    wait=False it raises BlockingIOError instead of waiting. Not reentrant: never take the same lock
    twice in one process."""
    ensure_state_dir()
    with open(roots.state / f"{name}.lock", "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def commit(paths, message, removed=()):
    """Commits exactly `paths`, plus the deletion of `removed`, in whichever repo owns each: code and
    data are separate repos, and one sync can touch both. `git commit -- <paths>` ignores whatever
    else is staged, so a parallel writer's files are never swept into this commit. Call it holding
    the repo lock."""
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
        # Not checked: `git add` refuses a gitignored path and fails the whole command, which is
        # exactly what happens when flo falls back to recording into the code repo (where
        # `workflows/` is ignored on purpose). Nothing staged then means nothing to commit, which
        # the diff below works out on its own — the file on disk is the record, and the commit is
        # bookkeeping. A real git problem shows up the same way: files kept, nothing committed.
        added = subprocess.run([*git, "add", "--", *relative], capture_output=True, text=True)
        if added.returncode != 0 and "ignored by one of your .gitignore files" not in added.stderr:
            print(f"flo: git add failed in {root}, so nothing was committed there:\n"
                  f"{added.stderr.strip()}", file=sys.stderr)
    if gone:
        removed_ok = subprocess.run([*git, "rm", "-q", "--cached", "--", *gone], capture_output=True,
                                    text=True)
        if removed_ok.returncode != 0:
            gone = []
            print(f"flo: git rm failed in {root}:\n{removed_ok.stderr.strip()}", file=sys.stderr)
    if subprocess.run([*git, "diff", "--cached", "--quiet", "--", *relative, *gone]).returncode == 0:
        return
    done = subprocess.run([*git, "commit", "-q", "--no-verify", "-m", message, "--", *relative,
                           *gone], capture_output=True, text=True)
    if done.returncode != 0:
        report_commit_failure(root, done.stderr)


# What git says when it has no name or email to put on a commit.
NO_IDENTITY = ("Please tell me who you are", "unable to auto-detect email address",
               "empty ident name", "no email was given")


def report_commit_failure(root, stderr):
    """A failed commit never stops flo: the session is already written to disk, and that file is the
    record. This runs inside an agent's Stop hook, so it says what happened and how to fix it in a
    few lines rather than a traceback."""
    print(f"flo: the session is saved in {root}, but git did not commit it.", file=sys.stderr)
    if any(sign in stderr for sign in NO_IDENTITY):
        print("     git has no name or email to commit with. Set them once, then commit what is\n"
              "     waiting:\n"
              '       git config --global user.name "Your Name"\n'
              '       git config --global user.email "you@example.com"\n'
              f'       git -C "{root}" commit -m "flo: catch up"', file=sys.stderr)
    else:
        print(f"     git said:\n{stderr.strip()}", file=sys.stderr)
