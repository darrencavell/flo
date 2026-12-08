"""Shared fixtures for flo's tests, and what every test module needs before it imports flo: the
time zone pin and the import path. Run the suite with: python3 -m unittest discover -s tests

No `claude -p` calls anywhere: those cost real money and are exercised by hand.
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

# flo renders timestamps, and names folders, in the machine's local time. The fixtures' expected
# output was written at UTC+7, so pin that zone here rather than make every expectation zone-aware:
# the suite then passes on any machine, whatever its TZ.
os.environ["TZ"] = "Etc/GMT-7"
time.tzset()

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from flo import cli, record, sync  # noqa: E402
from flo.agents import antigravity, claude, codex, cursor  # noqa: E402


def make_repo(workflows=True, gitignore=True):
    """A repo in the shape flo expects: a committed .gitignore keeping .flo/ out, as both data
    repos carry."""
    folder = Path(tempfile.mkdtemp()).resolve()
    subprocess.run(["git", "init", "-q", str(folder)], check=True)
    subprocess.run(["git", "-C", str(folder), "config", "user.email", "test@test"], check=True)
    subprocess.run(["git", "-C", str(folder), "config", "user.name", "test"], check=True)
    if gitignore:
        (folder / ".gitignore").write_text(".flo/\nconfig.local.toml\n")
        subprocess.run(["git", "-C", str(folder), "add", ".gitignore"], check=True)
    subprocess.run(["git", "-C", str(folder), "commit", "-q", "--allow-empty", "-m", "init"],
                   check=True)
    if workflows:
        (folder / "workflows").mkdir()
    return folder


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True).stdout


def touch_sessions(root, worker, count):
    """Runs in a child process: write `count` session folders and commit each."""
    record.set_root(root, [root])
    for i in range(count):
        name = f"20261108-worker-{worker}-{i}-{worker}{i:07d}"
        folder, _ = record.ensure_session_dir(name)
        (folder / record.SESSION_FILE).write_text(
            f"---\nsession: w{worker}-{i}\nstarted: 2026-11-08T10:00:00+07:00\n---\n\n"
            f"# worker {worker} entry {i}\n\n## Summary\n\nbody\n\n## Transcript\n\n")
        with record.locked():
            index = record.write_index(root)
            record.commit([folder / record.SESSION_FILE, *([index] if index else [])],
                          f"worker {worker} entry {i}")


def transcript_line(kind, timestamp, content, **extra):
    return json.dumps({"type": kind, "timestamp": timestamp, "cwd": extra.pop("cwd", "/Users/x"),
                       "gitBranch": extra.pop("branch", "HEAD"), "message": {"content": content},
                       **extra})


def command_prompt(name, args=""):
    """A typed slash command as Claude Code records it."""
    return (f"<command-name>/{name}</command-name>\n<command-message>{name}</command-message>\n"
            f"<command-args>{args}</command-args>")


def configured(code):
    """(read roots, write root) as configured for the code clone at `code`."""
    found = record.Roots.configured(code)
    return list(found.read), found.write


class RepoTest(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.enterContext(record.using(self.repo, [self.repo]))
        self.cwd = os.getcwd()

    def tearDown(self):
        os.chdir(self.cwd)
        os.environ.pop("FLO_DATA", None)


class AgentRoots(RepoTest):
    """Points every agent's transcript folder at an empty temporary one."""
    def setUp(self):
        super().setUp()
        self.projects = Path(tempfile.mkdtemp())
        self.saved_roots = (claude.PROJECTS, cursor.PROJECTS, codex.SESSIONS,
                            antigravity.BRAIN, antigravity.SUMMARIES)
        claude.PROJECTS = self.projects
        cursor.PROJECTS = Path(tempfile.mkdtemp())
        codex.SESSIONS = Path(tempfile.mkdtemp())
        antigravity.BRAIN = Path(tempfile.mkdtemp())
        antigravity.SUMMARIES = antigravity.BRAIN / "conversation_summaries.db"
        (self.projects / "-Users-x").mkdir()
        with record.locked():
            record.commit([p for p in [record.ensure_data_root()] if p], "scaffold")

    def tearDown(self):
        (claude.PROJECTS, cursor.PROJECTS, codex.SESSIONS,
         antigravity.BRAIN, antigravity.SUMMARIES) = self.saved_roots
        super().tearDown()

    def write_session(self, name, lines):
        path = self.projects / "-Users-x" / f"{name}.jsonl"
        path.write_text("\n".join(lines) + "\n")
        return path

    def folders(self):
        return sorted(path.name for path in record.session_dirs())

    def only_folder(self):
        found = record.session_dirs()
        self.assertEqual(len(found), 1, f"expected one folder, got {[p.name for p in found]}")
        return found[0]

    def only_session(self):
        return self.only_folder() / record.SESSION_FILE


@contextlib.contextmanager
def mocked_model(answer):
    saved = sync.call_model
    sync.call_model = lambda prompt, model: answer
    try:
        yield
    finally:
        sync.call_model = saved


@contextlib.contextmanager
def mocked_clock(offset):
    """Moves time forward, so a session counts as finished without the test sleeping."""
    saved = sync.time.time
    sync.time.time = lambda: saved() + offset
    try:
        yield
    finally:
        sync.time.time = saved


# --- the command line -------------------------------------------------------------------------

def run_cli(*args):
    out, err = io.StringIO(), io.StringIO()
    code = 0
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            cli.main(list(args))
    except SystemExit as stop:
        code = stop.code or 0
    return out.getvalue(), err.getvalue(), code
