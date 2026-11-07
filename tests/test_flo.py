"""Tests for flo's deterministic parts. No `claude -p` calls: those cost real money and are
exercised by hand. Run: python3 -m unittest discover -s tests
"""
import contextlib
import io
import json
import multiprocessing
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from flo import agents, cli, config, record, runner, sync, terminal  # noqa: E402
from flo.agents import claude, codex, cursor  # noqa: E402


def make_repo(workflows=True, gitignore=True):
    """A repo in the shape flo expects: a committed .gitignore keeping .flo/ out, as both data
    repos carry after the migration."""
    folder = Path(tempfile.mkdtemp()).resolve()
    subprocess.run(["git", "init", "-q", str(folder)], check=True)
    subprocess.run(["git", "-C", str(folder), "config", "user.email", "test@test"], check=True)
    subprocess.run(["git", "-C", str(folder), "config", "user.name", "test"], check=True)
    if gitignore:
        (folder / ".gitignore").write_text(".flo/\nconfig.local.toml\nworkflows/*/trees/\n")
        subprocess.run(["git", "-C", str(folder), "add", ".gitignore"], check=True)
    subprocess.run(["git", "-C", str(folder), "commit", "-q", "--allow-empty", "-m", "init"], check=True)
    if workflows:
        (folder / "workflows").mkdir()
    return folder


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True).stdout


def write_entries(root, worker, count):
    """Runs in a child process: append `count` entries to one shared context.md."""
    record.set_root(root)
    context = record.chat_dir("DEMO-1") / "context.md"
    for i in range(count):
        record.write_entry(context, f"10:00 AM · ask · worker {worker} entry {i}", "body",
                           f"worker {worker} entry {i}")


class RepoTest(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        record.set_root(self.repo, [self.repo])
        self.cwd = os.getcwd()

    def tearDown(self):
        os.chdir(self.cwd)
        os.environ.pop("FLO_DATA", None)


class EntryFormat(unittest.TestCase):
    def test_newest_first_at_both_levels(self):
        text = "# DEMO-1\n\n"
        text = record.add_entry(text, "2026-08-27", "10:10 AM · ask · older day", "first")
        text = record.add_entry(text, "2026-08-28", "09:00 AM · ask · newer day", "second")
        text = record.add_entry(text, "2026-08-28", "11:00 AM · ask · newest", "third")
        self.assertLess(text.index("## 2026-08-28"), text.index("## 2026-08-27"))
        self.assertLess(text.index("newest"), text.index("newer day"))
        self.assertTrue(text.startswith("# DEMO-1"))

    def test_an_entry_lands_below_the_header_not_inside_it(self):
        """The header carries the thread links and the state-of-play block, so a new date section
        must open under it rather than displacing it."""
        text = record.set_links("# chat-20261108\n\n", thread="PROJ-1")
        text = record.add_entry(text, "2026-11-08", "10:00 AM · ask · first", "body")
        text = record.set_state_of_play(text, "Waiting on the vendor.")
        text = record.add_entry(text, "2026-11-09", "09:00 AM · ask · second", "body")
        self.assertLess(text.index("**Thread:**"), text.index("## Where this stands"))
        self.assertLess(text.index("## Where this stands"), text.index("## 2026-11-09"))
        self.assertLess(text.index("## 2026-11-09"), text.index("## 2026-11-08"))
        self.assertEqual(record.state_of_play(text), ("Waiting on the vendor.", 1))

    def test_history_sends_index_and_newest_only(self):
        text = "# DEMO-1\n\n"
        for i in range(5):
            text = record.add_entry(text, "2026-08-28", f"0{i}:00 AM · ask · entry {i}", f"body {i}")
        index, newest = record.history(text, keep=2)
        self.assertEqual(index.count("\n") + 1, 5)
        self.assertIn("body 4", newest)
        self.assertIn("body 3", newest)
        self.assertNotIn("body 2", newest)

    def test_history_caps_the_index(self):
        text = "# DEMO-1\n\n"
        for i in range(50):
            text = record.add_entry(text, "2026-08-28", f"ask · entry {i}", "x")
        index, _ = record.history(text, max_index=40)
        self.assertEqual(sum(1 for line in index.splitlines() if line.startswith("L")), 40)
        self.assertIn("10 older entries", index)

    def test_index_line_numbers_match_the_file(self):
        text = "# DEMO-1\n\n"
        for i in range(4):
            text = record.add_entry(text, "2026-08-28", f"0{i}:00 AM · ask · entry {i}", "body")
        lines = text.splitlines()
        for number, heading in re.findall(r"^L(\d+): (.*)$", record.history(text)[0], re.M):
            self.assertEqual(lines[int(number) - 1], f"### {heading}")

    def test_newest_entry_goes_in_whole_even_over_budget(self):
        text = record.add_entry("# T\n\n", "2026-08-28", "ask · big", "y" * 9000)
        _, newest = record.history(text, budget=100)
        self.assertIn("y" * 9000, newest)

    def test_replace_entry_rewrites_only_the_marked_one(self):
        text = "# T\n\n"
        text = record.add_entry(text, "2026-08-28", "01:00 AM · ask · keep me", "untouched")
        text = record.add_entry(text, "2026-08-28", "02:00 AM · session · old", "sessions/a.md")
        updated = record.replace_entry(text, "sessions/a.md", "02:00 AM · session · new", "summary\n\nsessions/a.md")
        self.assertIn("session · new", updated)
        self.assertNotIn("session · old", updated)
        self.assertIn("keep me\nuntouched", updated)
        self.assertIsNone(record.replace_entry(text, "sessions/missing.md", "h", "b"))

    def test_headline_and_quote(self):
        self.assertEqual(record.headline("a " * 80, limit=10), "a a a a a…")
        self.assertEqual(record.quote("one\n\ntwo"), "> one\n>\n> two")


class Naming(RepoTest):
    def test_slugify_caps_at_name_words(self):
        self.assertEqual(record.slugify("Why does the invoice export POST return 409?"),
                         "why-does-the-invoice-export")
        self.assertEqual(record.slugify("", ), "")

    def test_minted_names_carry_a_date_and_escalate_only_on_collision(self):
        import datetime as dt
        when = dt.datetime(2026, 11, 8, 14, 35).astimezone()
        self.assertEqual(record.mint_name("nvm node xz error", when, taken=lambda n: False),
                         "nvm-node-xz-error-20261108")
        once = {"nvm-node-xz-error-20261108"}
        self.assertEqual(record.mint_name("nvm node xz error", when, taken=once.__contains__),
                         "nvm-node-xz-error-20261108-1435")
        twice = once | {"nvm-node-xz-error-20261108-1435"}
        self.assertEqual(record.mint_name("nvm node xz error", when, taken=twice.__contains__),
                         "nvm-node-xz-error-20261108-1435-2")

    def test_name_words_and_title_words_are_separate(self):
        """One knob fed both the folder limit and session headings; §2e splits them so the folder
        limit can stay where 142 of 158 names already sit."""
        self.assertEqual(record.NAME_WORDS, 5)
        self.assertEqual(sync.TITLE_WORDS, 5)
        self.assertIsNot(record.NAME_WORDS, sync.TITLE_WORDS * 2)

    def test_reserved_names_can_never_be_minted(self):
        for reserved in (record.INBOX, record.THREADS, "_anything"):
            self.assertIsNone(record.NAME.fullmatch(reserved))


class Chats(RepoTest):
    def test_known_prefixes_avoid_false_tickets(self):
        record.ensure_chat("PROJ-1")
        self.assertEqual(record.ticket_ids_in("see PROJ-42 and UTF-8 and SHA-256"), ["PROJ-42"])

    def test_env_adds_prefixes(self):
        os.environ["FLO_TICKET_PREFIXES"] = "OPS"
        try:
            self.assertEqual(record.ticket_ids_in("OPS-7 is down"), ["OPS-7"])
        finally:
            del os.environ["FLO_TICKET_PREFIXES"]

    def test_chat_from_cwd_and_thread_from_branch(self):
        folder, created = record.ensure_chat("DEMO-1", "fix the thing")
        self.assertTrue(created)
        (folder / "logs").mkdir(exist_ok=True)
        self.assertEqual(record.chat_from_cwd(folder / "logs"), "DEMO-1")
        self.assertEqual(record.thread_from_branch("PROJ-1234-sticky-balance"), "PROJ-1234")
        self.assertIsNone(record.thread_from_branch("master"))

    def test_brief_tells_the_agent_not_to_read_everything(self):
        record.ensure_chat("DEMO-1", "fix the thing")
        text = record.brief("DEMO-1")
        self.assertIn("fix the thing", text)
        self.assertIn("Never read context.md or a transcript in full", text)

    def test_brief_sends_the_state_of_play_instead_of_the_newest_entries(self):
        folder, _ = record.ensure_chat("DEMO-1", "fix the thing")
        context = folder / "context.md"
        context.write_text(record.set_state_of_play(context.read_text(),
                                                    "Root cause found; waiting on the vendor."))
        text = record.brief("DEMO-1")
        self.assertIn("Where this stands:", text)
        self.assertIn("waiting on the vendor", text)
        self.assertNotIn("The newest entries, in full", text)
        self.assertIn("where the work stands now", text)


class Threads(RepoTest):
    def chat(self, name, thread=None, note="a note"):
        record.ensure_chat(name, note, thread=thread)
        record.refresh_threads([thread])
        return record.chat_dir(name)

    def test_a_thread_groups_folders_and_derives_its_index(self):
        self.chat("export-409-20261108", "PROJ-2039", "first look")
        self.chat("export-409-retry-20261110", "PROJ-2039", "second look")
        self.assertEqual(set(record.thread_members("PROJ-2039")),
                         {"export-409-20261108", "export-409-retry-20261110"})
        index = record.find_thread_index("PROJ-2039").read_text()
        self.assertIn("2 chat(s)", index)
        self.assertIn("[export-409-20261108](../export-409-20261108/context.md)", index)
        self.assertIn("second look", index)
        self.assertEqual(record.thread_of("export-409-20261108"), "PROJ-2039")

    def test_brief_on_a_thread_is_the_index_not_the_chats(self):
        self.chat("export-409-20261108", "PROJ-2039", "first look")
        self.chat("export-409-retry-20261110", "PROJ-2039", "second look")
        text = record.brief("PROJ-2039")
        self.assertIn("flo thread PROJ-2039 (2 chats", text)
        self.assertIn("export-409-retry-20261110", text)
        self.assertIn("Do not open them all", text)
        self.assertNotIn("Every entry, one line each", text)

    def test_a_thread_of_one_is_briefed_as_that_chat(self):
        """Otherwise every ticket with a single chat would cost two reads to get at its content."""
        self.chat("export-409-20261108", "PROJ-2039", "first look")
        text = record.brief("PROJ-2039")
        self.assertIn("flo chat export-409-20261108", text)
        self.assertIn("first look", text)

    def test_a_folder_named_after_a_ticket_still_briefs_as_itself(self):
        """The 23 ticket-named folders predate threads: they must keep working untouched."""
        record.ensure_chat("PROJ-2039", "the old shape")
        text = record.brief("PROJ-2039")
        self.assertIn("flo chat PROJ-2039", text)
        self.assertIn("the old shape", text)

    def test_a_folder_named_after_a_thread_is_a_member_of_it(self):
        record.ensure_chat("security-audit-findings", "the original folder")
        self.chat("audit-xss-20261108", "security-audit-findings", "a new one")
        self.assertIn("security-audit-findings", record.thread_members("security-audit-findings"))
        self.assertIn("audit-xss-20261108", record.thread_members("security-audit-findings"))

    def test_set_thread_moves_a_chat_and_drops_an_emptied_index(self):
        self.chat("one-20261108", "THREAD-1")
        self.assertTrue(record.find_thread_index("THREAD-1").exists())
        changed, removed = record.set_thread("one-20261108", "THREAD-2")
        self.assertEqual(record.thread_of("one-20261108"), "THREAD-2")
        self.assertEqual([p.name for p in removed], ["THREAD-1.md"])
        self.assertFalse(record.thread_index("THREAD-1").exists())
        self.assertTrue(record.find_thread_index("THREAD-2").exists())
        record.set_thread("one-20261108", "")
        self.assertIsNone(record.thread_of("one-20261108"))

    def test_related_is_written_both_ways(self):
        self.chat("one-20261108")
        self.chat("two-20261108")
        record.add_related("one-20261108", ["two-20261108"])
        for name, other in (("one-20261108", "two-20261108"), ("two-20261108", "one-20261108")):
            text = (record.chat_dir(name) / "context.md").read_text()
            self.assertEqual(record.related_in(text), [other])
            self.assertIn(f"[{other}](../{other}/context.md)", text)

    def test_cli_thread_and_related(self):
        self.chat("one-20261108")
        self.chat("two-20261108")
        self.assertEqual(run_cli("thread", "one-20261108", "PROJ-7")[0], 0)
        self.assertEqual(record.thread_of("one-20261108"), "PROJ-7")
        _, out, _ = run_cli("thread", "one-20261108")
        self.assertIn("thread PROJ-7", out)
        self.assertEqual(run_cli("related", "one-20261108", "two-20261108")[0], 0)
        self.assertEqual(record.related_in(
            (record.chat_dir("two-20261108") / "context.md").read_text()), ["one-20261108"])
        self.assertEqual(run_cli("thread", "one-20261108", "-")[0], 0)
        self.assertIsNone(record.thread_of("one-20261108"))
        self.assertEqual(git(self.repo, "status", "--porcelain").strip(), "")

    def test_cli_thread_refuses_an_unknown_chat(self):
        code, _, err = run_cli("thread", "nope-20261108", "PROJ-7")
        self.assertEqual(code, 1)
        self.assertIn("no chat called", err)


class DataRoots(unittest.TestCase):
    """Code and data in separate repos: the split that lets one code clone serve a work data repo
    on one machine and a personal one on another."""

    def setUp(self):
        self.code = make_repo(workflows=False)
        self.mine = make_repo()
        self.theirs = make_repo()
        self.cwd = os.getcwd()
        record.set_root(self.code, [self.mine, self.theirs])

    def tearDown(self):
        os.chdir(self.cwd)
        os.environ.pop("FLO_DATA", None)
        record.set_root(self.code, [self.code])

    def test_writes_go_to_the_first_root(self):
        record.ensure_chat("fresh-20261108", "a note")
        self.assertTrue((self.mine / "workflows" / "fresh-20261108" / "context.md").exists())
        self.assertEqual(record.STATE, self.mine / ".flo")
        self.assertEqual(sync.state_path().parent, self.mine / ".flo")

    def test_reads_span_every_root(self):
        (self.theirs / "workflows" / "far-20261108").mkdir(parents=True)
        (self.theirs / "workflows" / "far-20261108" / "context.md").write_text("# far-20261108\n\n")
        record.forget()
        self.assertIn("far-20261108", record.chat_names())
        self.assertTrue(record.chat_exists("far-20261108"))
        self.assertEqual(record.chat_dir("far-20261108").parent.parent, self.theirs)
        self.assertIn("flo chat far-20261108", record.brief("far-20261108"))

    def test_commit_splits_paths_between_the_repos_that_own_them(self):
        record.ensure_chat("fresh-20261108", "a note")
        (self.code / "config.toml").write_text('data = "%s"\n' % self.mine)
        with record.locked():
            record.commit([self.code / "config.toml",
                           record.chat_dir("fresh-20261108") / "context.md"], "one call, two repos")
        self.assertIn("config.toml", git(self.code, "show", "--name-only", "--format=", "HEAD"))
        self.assertIn("workflows/fresh-20261108/context.md",
                      git(self.mine, "show", "--name-only", "--format=", "HEAD"))
        self.assertEqual(git(self.mine, "status", "--porcelain").strip(), "")

    def test_a_path_in_no_root_is_skipped_rather_than_crashing(self):
        stray = Path(tempfile.mkdtemp()) / "stray.md"
        stray.write_text("x")
        with record.locked():
            record.commit([stray], "nothing to do")
        self.assertIsNone(record.owning_root(stray))

    def test_flo_data_wins_over_config_toml(self):
        (self.code / "config.toml").write_text('data = "%s"\n' % self.theirs)
        self.assertEqual(record.resolve_data_roots(self.code), [self.theirs])
        os.environ["FLO_DATA"] = f"{self.mine}{os.pathsep}{self.theirs}"
        self.assertEqual(record.resolve_data_roots(self.code), [self.mine, self.theirs])

    def test_no_data_key_keeps_everything_in_the_code_repo(self):
        self.assertEqual(record.resolve_data_roots(self.code), [self.code])

    def test_a_bare_data_clone_gets_its_own_gitignore(self):
        """.flo/ is machine-local, and a data repo cloned without one would commit its sync state."""
        bare = make_repo(gitignore=False)
        record.set_root(self.code, [bare])
        self.assertEqual(record.ensure_data_root(), bare / ".gitignore")
        self.assertIn(".flo/", (bare / ".gitignore").read_text())
        self.assertIsNone(record.ensure_data_root(), "writing it twice would clobber an edit")


class Concurrency(RepoTest):
    def test_parallel_writers_lose_nothing(self):
        record.ensure_chat("DEMO-1")
        record.commit([record.chat_dir("DEMO-1") / "context.md"], "scaffold")
        workers = [multiprocessing.Process(target=write_entries, args=(self.repo, w, 8)) for w in range(4)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
            self.assertEqual(worker.exitcode, 0)
        text = (record.chat_dir("DEMO-1") / "context.md").read_text()
        self.assertEqual(text.count("### "), 32)
        self.assertEqual(git(self.repo, "status", "--porcelain").strip(), "")
        self.assertEqual(git(self.repo, "log", "--oneline").count("worker"), 32)

    def test_commit_takes_only_its_own_paths(self):
        mine, theirs = self.repo / "mine.txt", self.repo / "theirs.txt"
        mine.write_text("a")
        theirs.write_text("b")
        git(self.repo, "add", "theirs.txt")
        with record.locked():
            record.commit([mine], "mine only")
        self.assertEqual(git(self.repo, "show", "--name-only", "--format=", "HEAD").split(), ["mine.txt"])
        self.assertIn("A  theirs.txt", git(self.repo, "status", "--porcelain"))

    def test_change_lock_refuses_a_second_holder(self):
        with record.locked("change-DEMO-1"):
            child = subprocess.run([sys.executable, "-c", (
                "import sys; sys.path.insert(0, %r)\n"
                "from flo import record\nrecord.set_root(%r)\n"
                "try:\n    with record.locked('change-DEMO-1', wait=False): print('got it')\n"
                "except BlockingIOError: print('refused')") % (str(Path(__file__).parent.parent), str(self.repo))],
                capture_output=True, text=True)
        self.assertEqual(child.stdout.strip(), "refused")


def transcript_line(kind, timestamp, content, **extra):
    return json.dumps({"type": kind, "timestamp": timestamp, "cwd": extra.pop("cwd", "/Users/x"),
                       "gitBranch": extra.pop("branch", "HEAD"), "message": {"content": content}, **extra})


class AgentRoots(RepoTest):
    """Points every agent's transcript folder at an empty temporary one."""
    def setUp(self):
        super().setUp()
        self.projects = Path(tempfile.mkdtemp())
        self.saved_roots = claude.PROJECTS, cursor.PROJECTS, codex.SESSIONS
        claude.PROJECTS = self.projects
        cursor.PROJECTS = Path(tempfile.mkdtemp())
        codex.SESSIONS = Path(tempfile.mkdtemp())
        (self.projects / "-Users-x").mkdir()
        record.ensure_chat("PROJ-1")
        with record.locked():
            record.commit([record.chat_dir("PROJ-1") / "context.md",
                           *[p for p in [record.ensure_data_root()] if p]], "scaffold")

    def tearDown(self):
        claude.PROJECTS, cursor.PROJECTS, codex.SESSIONS = self.saved_roots
        super().tearDown()

    def write_session(self, name, lines):
        path = self.projects / "-Users-x" / f"{name}.jsonl"
        path.write_text("\n".join(lines) + "\n")
        return path

    def only_session(self, chat):
        found = list((record.chat_dir(chat) / "sessions").glob("*.md"))
        self.assertEqual(len(found), 1, f"{chat}: {found}")
        return found[0]

    def on(self, timestamp):
        """The local date a UTC timestamp falls on, which is what names a minted folder."""
        return f"{sync.local_time(timestamp):%Y%m%d}"


class Frontmatter(AgentRoots):
    def test_a_placeholder_is_quoted_so_the_yaml_stays_valid(self):
        """`branch: -` opens a YAML block sequence, so GitHub's preview failed on line 4 for 397 of
        417 transcripts."""
        self.write_session("aaaaaaaa-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", "something vague", branch="")])
        sync.sync(quiet=True)
        text = self.only_session(record.INBOX).read_text()
        front = text.split("---\n")[1]
        self.assertIn('branch: "-"', front)
        self.assertIn('chat: "-"', front)
        self.assertIn('thread: "-"', front)
        self.assertNotIn("branch: -\n", front)
        for line in front.splitlines():
            key, _, value = line.partition(": ")
            self.assertFalse(value.strip() == "-", line)

    def test_real_values_are_left_bare(self):
        self.assertEqual(sync.yaml_value("PROJ-9"), "PROJ-9")
        self.assertEqual(sync.yaml_value("/Users/x/repo"), "/Users/x/repo")
        self.assertEqual(sync.yaml_value("2026-11-08T10:00:00+07:00"), "2026-11-08T10:00:00+07:00")
        self.assertEqual(sync.yaml_value("-"), '"-"')
        self.assertEqual(sync.yaml_value(""), '""')
        self.assertEqual(sync.yaml_value("feature: new"), '"feature: new"')
        self.assertEqual(sync.yaml_value('say "hi"'), 'say "hi"',
                         "a quote inside a plain scalar needs no escaping")
        self.assertEqual(sync.yaml_value('"quoted"'), '"\\"quoted\\""')
        self.assertEqual(sync.yaml_value("*star"), '"*star"')

    def test_the_digest_reads_a_quoted_header_back(self):
        self.write_session("bbbbbbbb-2222", [
            transcript_line("user", "2026-10-18T03:00:00Z", "something vague", branch="")])
        sync.sync(quiet=True)
        key = next(iter(sync.load_state()))
        line = sync.chat_digest(key, sync.load_state()[key])
        self.assertIn("· 2026-10-18 · /Users/x ·", line)


class Toc(AgentRoots):
    def long_session(self, name="cccccccc-3333"):
        return self.write_session(name, [
            transcript_line("user", "2026-10-18T03:00:00Z", "why does PROJ-1 return 409?"),
            transcript_line("assistant", "2026-10-18T03:01:00Z", [
                {"type": "text", "text": "Looking.\n\n### Decisions\n\nnot a turn heading"},
                {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "x\n" * 40}}]),
            transcript_line("user", "2026-10-18T03:02:00Z", [
                {"type": "tool_result", "tool_use_id": "t1", "content": "out\n" * 40}]),
            transcript_line("user", "2026-10-18T03:03:00Z", "and the retry?"),
            transcript_line("assistant", "2026-10-18T03:04:00Z", [{"type": "text", "text": "Done."}]),
        ])

    def rows(self, text):
        return [(int(a), int(b), label)
                for a, b, label in re.findall(r"^\| (\d+)–(\d+) \| (.*?) \|$", text, re.M)]

    def test_every_range_starts_on_its_turn_and_stops_before_the_next(self):
        self.long_session()
        sync.sync(quiet=True)
        text = self.only_session("PROJ-1").read_text()
        lines = text.splitlines()
        rows = self.rows(text)
        self.assertEqual([label for _, _, label in rows],
                         ["you · 2026-10-18 10:00", "claude · 2026-10-18 10:01",
                          "you · 2026-10-18 10:03", "claude · 2026-10-18 10:04"])
        for start, end, label in rows:
            self.assertEqual(lines[start - 1], f"### {label}")
            self.assertLessEqual(end, len(lines))
            inside = lines[start:end]
            self.assertFalse([line for line in inside if sync.TURN_HEADING.match(line)],
                             f"{label} swallowed another turn")
        self.assertEqual(rows[0][0] - 1, lines.index("### you · 2026-10-18 10:00"))
        self.assertEqual([r[0] for r in rows[1:]], [r[1] + 1 for r in rows[:-1]])
        self.assertEqual(rows[-1][1], len(lines))

    def test_a_range_sliced_out_is_that_turn_and_its_tool_output(self):
        self.long_session()
        sync.sync(quiet=True)
        path = self.only_session("PROJ-1")
        start, end, _ = self.rows(path.read_text())[1]
        cut = subprocess.run(["sed", "-n", f"{start},{end}p", str(path)],
                             capture_output=True, text=True).stdout
        self.assertTrue(cut.startswith("### claude · 2026-10-18 10:01"))
        self.assertIn("**call** `Bash`", cut)
        self.assertIn("### Decisions", cut, "an agent's own heading stays inside its turn")
        self.assertNotIn("### you · 2026-10-18 10:03", cut)

    def test_the_block_sits_above_the_transcript_and_is_idempotent(self):
        self.long_session()
        sync.sync(quiet=True)
        text = self.only_session("PROJ-1").read_text()
        self.assertLess(text.index("## Summary"), text.index("## Turns"))
        self.assertLess(text.index("## Turns"), text.index("## Transcript"))
        lines = text.splitlines()
        self.assertEqual(sync.with_toc(lines), lines, "re-rendering must not stack a second block")
        self.assertNotIn(sync.TOC_START, "\n".join(sync.strip_toc(lines)))

    def test_a_session_with_no_turns_gets_no_block(self):
        lines = ["---", "---", "", "# t", "", "## Summary", "", "x", "", "## Transcript", ""]
        self.assertEqual(sync.with_toc(lines), lines)

    def test_the_summary_is_still_found_with_a_block_in_the_way(self):
        self.long_session()
        sync.sync(quiet=True)
        path = self.only_session("PROJ-1")
        self.assertEqual(sync.existing_summary(path), sync.SUMMARY_PENDING)
        path.write_text(path.read_text().replace(sync.SUMMARY_PENDING, "It was a header mismatch."))
        self.assertEqual(sync.existing_summary(path), "It was a header mismatch.")


class Sync(AgentRoots):
    def test_session_is_rendered_routed_and_committed(self):
        self.write_session("aaaaaaaa-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", "<system-reminder>noise</system-reminder>"),
            transcript_line("user", "2026-10-18T03:00:01Z", "why does PROJ-9 return 409?"),
            transcript_line("assistant", "2026-10-18T03:00:02Z", [
                {"type": "text", "text": "Looking."},
                {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "echo ```"}}]),
            transcript_line("user", "2026-10-18T03:00:03Z", [
                {"type": "tool_result", "tool_use_id": "t1", "content": "```\nout"}]),
            json.dumps({"type": "ai-title", "aiTitle": "409 on invoice export POST"}),
        ])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(sync.sync(), 1)
        chat = f"409-on-invoice-export-post-{self.on('2026-10-18T03:00:01Z')}"
        text = self.only_session(chat).read_text()
        self.assertIn("> why does PROJ-9 return 409?", text)
        self.assertNotIn("noise", text)
        self.assertIn("````\n```\nout\n````", text)
        self.assertIn(f"chat: {chat}", text)
        self.assertIn("thread: PROJ-9", text)
        context = (record.chat_dir(chat) / "context.md").read_text()
        self.assertIn("· session · 409 on invoice export POST", context)
        self.assertIn(f"workflows/{chat}/sessions/", context)
        self.assertEqual(record.thread_members("PROJ-9"), [chat])
        self.assertIn(chat, record.find_thread_index("PROJ-9").read_text())
        self.assertEqual(git(self.repo, "status", "--porcelain").strip(), "")
        self.assertEqual(sync.sync(quiet=True), 0, "an unchanged transcript is skipped")

    def test_unroutable_session_waits_in_the_inbox(self):
        self.write_session("bbbbbbbb-2222", [
            transcript_line("user", "2026-10-18T05:00:00Z", "adjust my dotfiles, UTF-8 please")])
        sync.sync(quiet=True)
        self.assertIn("adjust my dotfiles", self.only_session(record.INBOX).read_text())
        self.assertFalse(record.chat_dir("UTF-8").exists())
        self.assertNotIn(record.INBOX, record.chat_names())
        self.assertNotIn(record.THREADS, record.chat_names())

    def test_a_rule_takes_a_session_out_of_the_inbox(self):
        path = self.write_session("bbbbbbbb-3333", [
            transcript_line("user", "2026-10-18T05:00:00Z", "something vague")])
        sync.sync(quiet=True)
        with open(path, "a") as handle:
            handle.write(transcript_line("user", "2026-10-18T05:10:00Z", "it is PROJ-1 after all") + "\n")
        sync.sync(quiet=True)
        self.assertEqual(list((record.chat_dir(record.INBOX) / "sessions").glob("*.md")), [])
        self.only_session("PROJ-1")
        self.assertEqual(git(self.repo, "status", "--porcelain").strip(), "")

    def test_a_branch_names_the_thread_and_the_folder_is_minted_from_the_title(self):
        self.write_session("cccccccc-3333", [
            transcript_line("user", "2026-10-18T06:00:00Z", "fix the sticky summary card",
                            branch="PROJ-77-fix")])
        sync.sync(quiet=True)
        chat = f"fix-the-sticky-summary-card-{self.on('2026-10-18T06:00:00Z')}"
        self.assertIn("· session ·", (record.chat_dir(chat) / "context.md").read_text())
        self.assertEqual(record.thread_of(chat), "PROJ-77")
        self.assertEqual(record.thread_members("PROJ-77"), [chat])

    def test_an_existing_folder_name_in_a_prompt_routes_to_that_folder(self):
        record.ensure_chat("summary-card-non-sticky")
        self.write_session("dddddddd-4444", [
            transcript_line("user", "2026-10-18T07:00:00Z", "back on summary-card-non-sticky")])
        sync.sync(quiet=True)
        self.assertIn("· session ·",
                      (record.chat_dir("summary-card-non-sticky") / "context.md").read_text())

    def test_a_resumed_session_keeps_its_minted_folder(self):
        path = self.write_session("eeeeeeee-4444", [
            transcript_line("user", "2026-10-18T06:00:00Z", "fix the sticky summary card",
                            branch="PROJ-77-fix")])
        sync.sync(quiet=True)
        before = record.chat_names()
        with open(path, "a") as handle:
            handle.write(transcript_line("user", "2026-10-18T06:30:00Z", "one more thing",
                                         branch="PROJ-77-fix") + "\n")
        sync.sync(quiet=True)
        self.assertEqual(record.chat_names(), before, "a grown transcript must not mint a second folder")
        self.assertEqual(git(self.repo, "status", "--porcelain").strip(), "")

    def test_flo_own_runs_are_skipped(self):
        self.write_session("eeeeeeee-5555", [
            transcript_line("user", "2026-10-18T08:00:00Z", f"{runner.PROMPT_MARK}\nflo ticket PROJ-1")])
        self.assertEqual(sync.sync(quiet=True), 0)

    def test_summary_survives_a_rerender_and_updates_the_heading(self):
        path = self.write_session("ffffffff-6666", [
            transcript_line("user", "2026-10-18T09:00:00Z", "PROJ-1 check the balance")])
        sync.sync(quiet=True)
        state = sync.load_state()
        state[str(path)]["mtime"] -= 3600
        sync.save_state(state)
        real = sync.summarise_text
        sync.summarise_text = lambda transcript: ("Balance is cached for 5 min.\n\n**Decisions** none",
                                                  "balance cache window")
        try:
            self.assertEqual(sync.summarise(quiet=True), 1)
        finally:
            sync.summarise_text = real
        session_md = self.only_session("PROJ-1").read_text()
        self.assertIn("## Summary\n\nBalance is cached", session_md)
        context = (record.chat_dir("PROJ-1") / "context.md").read_text()
        self.assertIn("· session · balance cache window", context)
        with open(path, "a") as handle:
            handle.write(transcript_line("user", "2026-10-18T09:05:00Z", "one more thing") + "\n")
        sync.sync(quiet=True)
        self.assertIn("Balance is cached", self.only_session("PROJ-1").read_text())


class Filing(AgentRoots):
    """The inbox, summarised, then filed by the brain model (stubbed: no real model calls)."""
    def setUp(self):
        super().setUp()
        self.real_call = sync.call_model
        self.calls = []

    def tearDown(self):
        sync.call_model = self.real_call
        super().tearDown()

    def inbox_session(self, name, prompt, title):
        path = self.write_session(name, [transcript_line("user", "2026-10-18T05:00:00Z", prompt)])
        sync.sync(quiet=True)
        state = sync.load_state()
        state[str(path)].update(title=title, summarised_mtime=state[str(path)]["mtime"])
        sync.save_state(state)
        return path

    def answer(self, text):
        def call(prompt, model):
            self.calls.append((prompt, model))
            return text
        sync.call_model = call

    def test_summary_asks_for_a_short_title(self):
        self.answer("Fixed it.\n\nTITLE: whitelist 401 on staging gateway today")
        self.assertEqual(sync.summarise_text("transcript"), ("Fixed it.", "whitelist 401 on staging gateway"))
        self.assertEqual(self.calls[0][1], "haiku")

    def test_the_prompt_forbids_a_catch_all_and_asks_for_the_plus_protocol(self):
        self.inbox_session("aaaaaaaa-0001", "a one-off question", "a one-off")
        self.answer("")
        sync.file_inbox(quiet=True)
        prompt = self.calls[0][0]
        self.assertIn("Never file a chat into a general-purpose, miscellaneous or catch-all", prompt)
        self.assertIn("`<id> +<name>`", prompt)
        self.assertIn("@<thread>", prompt)
        self.assertIn("- PROJ-1:", prompt)

    def test_brain_mints_one_folder_per_chat_and_groups_them_by_thread(self):
        self.inbox_session("aaaaaaaa-0001", "why does the whitelist return 401", "whitelist 401")
        self.inbox_session("bbbbbbbb-0002", "same 401 again", "whitelist 401 again")
        self.inbox_session("cccccccc-0003", "the balance is wrong", "balance")
        self.answer("aaaaaaaa +login-redirect-401 @login-redirect-401\n"
                    "bbbbbbbb +login-redirect-retry @login-redirect-401\n"
                    "cccccccc PROJ-1")
        self.assertEqual(sync.file_inbox(quiet=True), 3)
        self.assertEqual(self.calls[0][1], "opus")
        day = self.on("2026-10-18T05:00:00Z")
        first, second = f"login-redirect-401-{day}", f"login-redirect-retry-{day}"
        self.only_session(first)
        self.only_session(second)
        self.assertEqual(set(record.thread_members("login-redirect-401")), {first, second})
        self.assertIn("· session · whitelist 401 again",
                      (record.chat_dir(second) / "context.md").read_text())
        self.assertIn("· session · balance", (record.chat_dir("PROJ-1") / "context.md").read_text())
        self.assertIn(first, record.find_thread_index("login-redirect-401").read_text())
        self.assertEqual(list((record.chat_dir(record.INBOX) / "sessions").glob("*.md")), [])
        self.assertEqual(git(self.repo, "status", "--porcelain").strip(), "")

    def test_two_chats_minting_the_same_name_still_get_their_own_folder(self):
        """One chat, one folder: the thread is what groups them, not the folder name."""
        self.inbox_session("aaaaaaaa-0001", "the whitelist 401", "whitelist 401")
        self.inbox_session("bbbbbbbb-0002", "the whitelist 401 again", "whitelist 401 again")
        self.answer("aaaaaaaa +login-redirect-401 @w401\nbbbbbbbb +login-redirect-401 @w401")
        self.assertEqual(sync.file_inbox(quiet=True), 2)
        self.assertEqual(len(record.thread_members("w401")), 2)
        for name in record.thread_members("w401"):
            self.assertTrue(name.startswith("login-redirect-401-"))
            self.only_session(name)

    def test_bad_answers_leave_the_session_in_the_inbox(self):
        self.inbox_session("dddddddd-0004", "something", "something")
        self.answer("dddddddd +this-name-has-far-too-many-words\nzzzzzzzz other")
        self.assertEqual(sync.file_inbox(quiet=True), 0)
        self.answer("dddddddd a-folder-that-does-not-exist")
        self.assertEqual(sync.file_inbox(quiet=True), 0, "a bare name must name an existing folder")
        self.answer("")
        self.assertEqual(sync.file_inbox(quiet=True), 0)
        self.assertEqual(len(list((record.chat_dir(record.INBOX) / "sessions").glob("*.md"))), 1)

    def test_parse_filing_reads_every_shape_of_answer(self):
        record.ensure_chat("already-here-20261018")
        ids = {"aaaaaaaa", "bbbbbbbb", "cccccccc", "dddddddd"}
        parsed = sync.parse_filing(
            "aaaaaaaa +new-work\n"
            "bbbbbbbb already-here-20261018 @PROJ-3\n"
            "`cccccccc` `+other-work` @`PROJ-3`\n"
            "dddddddd +Mixed-Case\n"
            "eeeeeeee +unknown-chat\n"
            "garbage line\n", ids)
        self.assertEqual(parsed["aaaaaaaa"], ("new-work", True, None))
        self.assertEqual(parsed["bbbbbbbb"], ("already-here-20261018", False, "PROJ-3"))
        self.assertEqual(parsed["cccccccc"], ("other-work", True, "PROJ-3"))
        self.assertEqual(parsed["dddddddd"], ("mixed-case", True, None))
        self.assertNotIn("eeeeeeee", parsed)

    def test_the_digest_is_scoped_rather_than_listing_every_folder(self):
        for i in range(sync.DIGEST_CHATS + 10):
            record.ensure_chat(f"chat-{i:03d}-20261018", "note")
        record.ensure_chat("threaded-20261018", "note", thread="PROJ-9")
        record.refresh_threads(["PROJ-9"])
        digest = sync.filing_digest()
        listed = [line for line in digest.splitlines() if line.startswith("- ") and ":" in line]
        self.assertLessEqual(len([line for line in listed if not line.startswith("- @")]),
                             sync.DIGEST_CHATS)
        self.assertIn("- @PROJ-9: 1 chat(s)", digest, "threads stay complete")

    def age(self, path, seconds):
        """Backdates the transcript itself, so every later sync agrees on its age."""
        moment = path.stat().st_mtime - seconds
        os.utime(path, (moment, moment))
        sync.sync(quiet=True)

    def test_old_history_costs_no_summary_but_is_filed_from_its_title(self):
        path = self.write_session("abababab-0006", [
            transcript_line("user", "2026-09-01T05:00:00Z", "why is the dashboard css not loading")])
        sync.sync(quiet=True)
        self.age(path, sync.SUMMARY_MAX_AGE + 60)
        self.answer("abababab +dashboard-css-loading")
        self.assertEqual(sync.summarise(quiet=True), 0)
        self.assertEqual(self.calls, [], "history is never sent to the summary model")
        self.assertEqual(sync.file_inbox(quiet=True), 1)
        self.assertIn("· why is the dashboard css not loading", self.calls[0][0])
        chat = f"dashboard-css-loading-{self.on('2026-09-01T05:00:00Z')}"
        self.assertIn("· session · why is the dashboard css not loading",
                      (record.chat_dir(chat) / "context.md").read_text())

    def test_failing_calls_stop_until_the_transcript_changes(self):
        path = self.write_session("cdcdcdcd-0007", [transcript_line("user", "2026-10-18T05:00:00Z", "hi")])
        sync.sync(quiet=True)
        self.age(path, 3600)
        self.answer("")
        for _ in range(sync.MAX_TRIES + 2):
            sync.summarise(quiet=True)
        self.assertEqual(len(self.calls), sync.MAX_TRIES)
        with open(path, "a") as handle:
            handle.write(transcript_line("user", "2026-10-18T05:10:00Z", "more") + "\n")
        sync.sync(quiet=True)
        self.age(path, 3600)
        sync.summarise(quiet=True)
        self.assertEqual(len(self.calls), sync.MAX_TRIES + 1, "a changed transcript gets a fresh try")

    def test_a_failing_brain_stops_after_max_tries(self):
        self.inbox_session("efefefef-0008", "something", "something")
        self.answer("nonsense")
        for _ in range(sync.MAX_TRIES + 2):
            sync.file_inbox(quiet=True)
        self.assertEqual(len(self.calls), sync.MAX_TRIES)

    def test_a_stop_hook_records_only_its_own_chat(self):
        mine = self.write_session("a1a1a1a1-0009", [transcript_line("user", "2026-10-18T05:00:00Z", "mine")])
        self.write_session("b2b2b2b2-0010", [transcript_line("user", "2026-10-18T05:00:00Z", "other")])
        self.answer("unused")
        stdin = io.StringIO(json.dumps({"transcript_path": str(mine), "hook_event_name": "Stop"}))
        stdin.isatty = lambda: False
        real_stdin, sys.stdin = sys.stdin, stdin
        try:
            self.assertEqual(run_cli("sync", "--quiet")[0], 0)
        finally:
            sys.stdin = real_stdin
        self.assertEqual(list(sync.load_state()), [str(mine)])
        self.assertEqual(self.calls, [], "flo sync never calls a model")

    def test_cursor_hook_names_its_chat_by_conversation_id(self):
        folder = cursor.PROJECTS / "Users-x" / "agent-transcripts" / "c0ffee"
        folder.mkdir(parents=True)
        (folder / "c0ffee.jsonl").write_text("{}\n")
        self.assertEqual(sync.hook_transcripts({"conversation_id": "c0ffee"}), [folder / "c0ffee.jsonl"])
        self.assertIsNone(sync.hook_transcripts({"conversation_id": "missing"}))
        self.assertIsNone(sync.hook_transcripts({}))

    def test_daily_summarises_then_files_then_restates(self):
        path = self.write_session("c3c3c3c3-0011", [transcript_line("user", "2026-10-18T05:00:00Z", "hi")])
        sync.sync(quiet=True)
        self.age(path, 3600)
        answers = iter(["Did a thing.\n\nTITLE: the thing", "c3c3c3c3 +the-thing"])
        sync.call_model = lambda prompt, model: (self.calls.append(model), next(answers))[1]
        self.assertEqual(run_cli("sync", "--daily", "--quiet")[0], 0)
        self.assertEqual(self.calls, ["haiku", "opus"], "a one-entry chat needs no state of play")
        chat = f"the-thing-{self.on('2026-10-18T05:00:00Z')}"
        self.assertIn("· session · the thing", (record.chat_dir(chat) / "context.md").read_text())

    def test_backfill_files_history_after_a_yes(self):
        path = self.write_session("d4d4d4d4-0012", [transcript_line("user", "2026-09-01T05:00:00Z", "old")])
        sync.sync(quiet=True)
        self.age(path, sync.SUMMARY_MAX_AGE + 60)
        self.answer("d4d4d4d4 +old-work")
        code, out, _ = run_cli("sync", "--backfill", "--yes")
        self.assertEqual(code, 0)
        self.assertEqual([model for _, model in self.calls], ["opus"], "history is never summarised")
        self.assertTrue((record.chat_dir(f"old-work-{self.on('2026-09-01T05:00:00Z')}")
                         / "context.md").exists())

    def test_an_inbox_transcript_with_no_source_is_adopted_and_filed(self):
        """Claude Code prunes its transcripts and the other machine's never arrive, so the copy in
        the repo is the only one. It must still be filable: that was the orphaned-inbox bug."""
        path = self.inbox_session("fafafafa-0013", "why is the css not loading", "css not loading")
        state_before = sync.load_state()
        sync.save_state({})                       # a fresh machine: the repo arrived, the state did not
        path.unlink()                             # and the agent pruned its own source
        sync.sync(quiet=True)
        state = sync.load_state()
        self.assertEqual(len(state), 1)
        key, entry = next(iter(state.items()))
        self.assertTrue(key.startswith("recorded/"), key)
        self.assertEqual(entry["title"], "why is the css not loading",
                         "with the state gone, the title comes back from the transcript itself")
        self.assertEqual(sync.home_of(entry), record.INBOX)
        self.assertEqual(len(sync.inbox_waiting()), 1)
        self.answer("fafafafa +dashboard-css-loading")
        self.assertEqual(sync.file_inbox(quiet=True), 1)
        chat = f"dashboard-css-loading-{self.on('2026-10-18T05:00:00Z')}"
        moved = self.only_session(chat)
        self.assertIn("why is the css not loading", moved.read_text())
        self.assertIn(f"chat: {chat}", moved.read_text())
        self.assertIn("· session · why is the css not loading",
                      (record.chat_dir(chat) / "context.md").read_text())
        self.assertEqual(list((record.chat_dir(record.INBOX) / "sessions").glob("*.md")), [])
        self.assertEqual(git(self.repo, "status", "--porcelain").strip(), "")
        self.assertIn(str(path), state_before)

    def test_adopting_is_idempotent(self):
        self.inbox_session("fbfbfbfb-0014", "something", "something")
        sync.sync(quiet=True)
        before = sync.load_state()
        sync.sync(quiet=True)
        self.assertEqual(sync.load_state(), before, "a second sync must not adopt it again")

    def test_adopting_a_session_whose_source_is_still_here_reuses_its_key(self):
        """Otherwise the next sync would read the live source, not recognise the session, and record
        a second copy of it."""
        path = self.inbox_session("fcfcfcfc-0015", "something", "something")
        sync.save_state({})
        sync.sync(quiet=True)
        self.assertEqual(list(sync.load_state()), [str(path)])
        self.assertEqual(len(list((record.chat_dir(record.INBOX) / "sessions").glob("*.md"))), 1)
        sync.sync(quiet=True)
        self.assertEqual(len(list((record.chat_dir(record.INBOX) / "sessions").glob("*.md"))), 1)

    def test_retarget_rewrites_the_header_without_touching_the_turns(self):
        text = ("---\nagent: claude\nsession: abc\nticket: old-chat\n---\n\n# t\n\n"
                "## Transcript\n\n### you · 2026-10-18 10:00\n\n> keep me\n")
        out = sync.retarget(text, "new-chat-20261018", "PROJ-1")
        self.assertIn("chat: new-chat-20261018", out)
        self.assertIn("thread: PROJ-1", out)
        self.assertNotIn("ticket:", out)
        self.assertIn("> keep me", out)
        self.assertIn('thread: "-"', sync.retarget(text, record.INBOX, None))
        self.assertIn('chat: "-"', sync.retarget(text, record.INBOX, None))

    def test_unsummarised_sessions_wait_for_their_summary(self):
        self.write_session("eeeeeeee-0005", [transcript_line("user", "2026-10-18T05:00:00Z", "hi")])
        sync.sync(quiet=True)
        self.answer("eeeeeeee somewhere")
        self.assertEqual(sync.file_inbox(quiet=True), 0)
        self.assertEqual(self.calls, [])


class StateOfPlay(AgentRoots):
    def setUp(self):
        super().setUp()
        self.real_call = sync.call_model
        self.calls = []
        sync.call_model = lambda prompt, model: (self.calls.append((prompt, model)),
                                                 "- Root cause found.\n- Waiting on the vendor.")[1]

    def tearDown(self):
        sync.call_model = self.real_call
        super().tearDown()

    def chat_with(self, name, entries):
        folder, _ = record.ensure_chat(name, "the brief")
        context = folder / "context.md"
        for i in range(entries):
            context.write_text(record.add_entry(context.read_text(), "2026-11-08",
                                                f"0{i}:00 AM · ask · entry {i}", "body"))
        record.commit([context], "scaffold")
        return context

    def test_only_chats_past_the_threshold_and_out_of_date_are_due(self):
        self.chat_with("small-20261108", 1)
        context = self.chat_with("big-20261108", 4)
        self.assertEqual(sync.restate_due(), ["big-20261108"])
        context.write_text(record.set_state_of_play(context.read_text(), "all current"))
        self.assertEqual(sync.restate_due(), [], "a current block is not refreshed again")
        context.write_text(record.add_entry(context.read_text(), "2026-11-09",
                                            "10:00 AM · ask · newer", "body"))
        self.assertEqual(sync.restate_due(), ["big-20261108"], "a new entry makes it stale")

    def test_restate_writes_the_block_and_commits_it(self):
        self.chat_with("big-20261108", 4)
        self.assertEqual(sync.restate(quiet=True), 1)
        text = (record.chat_dir("big-20261108") / "context.md").read_text()
        self.assertIn("## Where this stands", text)
        self.assertIn("Waiting on the vendor", text)
        self.assertEqual(record.state_of_play(text)[1], 5)
        self.assertEqual(self.calls[0][1], "opus")
        self.assertIn("The record of `big-20261108`", self.calls[0][0])
        self.assertEqual(git(self.repo, "status", "--porcelain").strip(), "")
        self.assertEqual(sync.restate(quiet=True), 0)

    def test_the_cap_holds(self):
        for i in range(sync.RESTATE_PER_RUN + 3):
            self.chat_with(f"chat-{i:02d}-20261108", 4)
        self.assertEqual(len(sync.restate_due()), sync.RESTATE_PER_RUN)


class Migration(AgentRoots):
    def test_old_layout_moves_into_workflows(self):
        path = self.write_session("ffffffff-7777", [
            transcript_line("user", "2026-10-18T05:00:00Z", "PROJ-1 old chat")])
        loose = self.write_session("99999999-8888", [
            transcript_line("user", "2026-10-18T06:00:00Z", "unfiled old chat")])
        old_ticketed = self.repo / "sessions" / "claude" / "2026-10" / "2026-10-18-ffffffff.md"
        old_loose = self.repo / "sessions" / "claude" / "2026-10" / "2026-10-18-99999999.md"
        journal = self.repo / "journal" / "2026-10-18.md"
        for file in (old_ticketed, old_loose, journal):
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("old\n")
        context = record.chat_dir("PROJ-1") / "context.md"
        context.write_text(record.add_entry(context.read_text(), "2026-10-18", "session · old",
                                            f"`{old_ticketed.relative_to(self.repo)}`"))
        record.commit([old_ticketed, old_loose, journal, context], "old layout")
        sync.save_state({
            str(path): {"file": str(old_ticketed.relative_to(self.repo)), "tickets": ["PROJ-1"],
                        "size": path.stat().st_size, "mtime": path.stat().st_mtime},
            str(loose): {"file": str(old_loose.relative_to(self.repo)), "journaled": True,
                         "size": loose.stat().st_size, "mtime": loose.stat().st_mtime}})
        sync.sync(quiet=True)
        self.assertFalse((self.repo / "sessions").exists())
        self.assertFalse((self.repo / "journal").exists())
        moved = record.chat_dir("PROJ-1") / "sessions" / old_ticketed.name
        self.assertEqual(moved.read_text(), "old\n")
        self.assertIn(str(moved.relative_to(self.repo)), context.read_text())
        self.assertTrue((record.chat_dir(record.INBOX) / "sessions" / old_loose.name).exists())
        self.assertNotIn("journaled", sync.load_state()[str(loose)])
        self.assertEqual(git(self.repo, "status", "--porcelain").strip(), "")


def run_cli(*args):
    """(exit code, stdout, stderr) of `flo <args>`, run in-process."""
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            cli.main(list(args))
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


class Cursor(AgentRoots):
    def write_chat(self, workspace, chat, records):
        folder = cursor.PROJECTS / workspace / "agent-transcripts" / chat
        folder.mkdir(parents=True)
        (folder / f"{chat}.jsonl").write_text("\n".join(json.dumps(r) for r in records) + "\n")
        return folder / f"{chat}.jsonl"

    def test_reads_the_real_transcript_shape(self):
        path = self.write_chat("Users-x", "c1", [
            {"role": "user", "message": {"content": [{"type": "text", "text":
                "<timestamp>Sunday, Oct 18, 2026, 1:05 AM (UTC+7)</timestamp>\n"
                "<user_query>\nexplore PROJ-2041 routes\n</user_query>"}]}},
            {"role": "assistant", "message": {"content": [
                {"type": "text", "text": "Looking."},
                {"type": "tool_use", "name": "Shell", "input": {"command": "ls"}}]}},
            {"type": "turn_ended", "status": "success"}])
        session = cursor.read_session(path)
        self.assertEqual(session.prompts, ["explore PROJ-2041 routes"])
        self.assertEqual(session.started, "2026-10-18T01:05:00+07:00")
        self.assertEqual([t.role for t in session.turns], ["you", "agent", "call"])

    def test_cursor_chat_is_synced_and_routed(self):
        self.write_chat("Users-x", "c2", [{"role": "user", "message": {"content": [{"type": "text",
            "text": "<user_query>why does PROJ-9 fail</user_query>"}]}}])
        sync.sync(quiet=True)
        self.assertEqual(record.thread_members("PROJ-9"), record.thread_members("PROJ-9"))
        members = record.thread_members("PROJ-9")
        self.assertEqual(len(members), 1)
        self.assertIn("cursor session", (record.chat_dir(members[0]) / "context.md").read_text())

    def test_flo_own_cursor_runs_are_skipped(self):
        self.write_chat("Users-x", "c3", [{"role": "user", "message": {"content": [{"type": "text",
            "text": f"<user_query>\n{runner.PROMPT_MARK}\nflo ticket PROJ-1</user_query>"}]}}])
        self.assertEqual(sync.sync(quiet=True), 0)

    def test_decode_workspace_rebuilds_dots_and_dashes(self):
        root = Path(tempfile.mkdtemp()).resolve()
        (root / "Users" / "alice.smith" / "Documents" / "billing-portal").mkdir(parents=True)
        decoded = cursor.decode_workspace("Users-alice-smith-Documents-billing-portal", str(root))
        self.assertEqual(decoded, str(root / "Users" / "alice.smith" / "Documents" / "billing-portal"))
        self.assertEqual(cursor.decode_workspace("no-such-path", str(root)), f"{root}no/such/path")

    def test_stream_lines_buffer_thinking_and_show_tool_results(self):
        state = {}
        self.assertEqual(cursor.stream_lines({"type": "thinking", "subtype": "delta", "text": "hm"}, state), [])
        self.assertEqual(cursor.stream_lines({"type": "thinking", "subtype": "completed"}, state),
                         [("think", "hm")])
        started = cursor.stream_lines({"type": "tool_call", "subtype": "started", "tool_call": {
            "readToolCall": {"args": {"path": "x"}}}}, state)
        self.assertEqual(started[0][0], "call")
        self.assertTrue(started[0][1].startswith("read\n"))
        failed = cursor.stream_lines({"type": "tool_call", "subtype": "completed", "tool_call": {
            "readToolCall": {"args": {}, "result": {"error": {"errorMessage": "File not found"}}}}}, state)
        self.assertEqual(failed[0][0], "error")
        self.assertIn("File not found", failed[0][1])

    def test_read_only_and_write_commands(self):
        read = cursor.run_command("p", False, None, None, ["/a", "/b"])
        self.assertIn("ask", read)
        self.assertNotIn("--force", read)
        self.assertEqual(read.count("--add-dir"), 2)
        self.assertIn("--force", cursor.run_command("p", True, "gpt-5", "sid", []))


class Codex(AgentRoots):
    def test_reads_rollout_format(self):
        day = codex.SESSIONS / "2026" / "10" / "18"
        day.mkdir(parents=True)
        lines = [
            {"timestamp": "2026-10-18T03:00:00Z", "type": "session_meta", "payload": {
                "id": "0199-aaaa", "cwd": "/Users/x/repo", "git": {"branch": "PROJ-42-fix"}}},
            {"timestamp": "2026-10-18T03:00:01Z", "type": "response_item", "payload": {
                "type": "message", "role": "user",
                "content": [{"type": "input_text", "text": "<environment_context>x</environment_context>"}]}},
            {"timestamp": "2026-10-18T03:00:02Z", "type": "response_item", "payload": {
                "type": "message", "role": "user", "content": [{"type": "input_text", "text": "fix it"}]}},
            {"timestamp": "2026-10-18T03:00:03Z", "type": "response_item", "payload": {
                "type": "function_call", "name": "shell", "arguments": "{\"command\": [\"ls\"]}"}},
            {"timestamp": "2026-10-18T03:00:04Z", "type": "response_item", "payload": {
                "type": "function_call_output", "output": "{\"output\": \"README.md\"}"}},
            {"timestamp": "2026-10-18T03:00:05Z", "type": "response_item", "payload": {
                "type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "done"}]}},
        ]
        (day / "rollout-2026-10-18T03-00-00-0199-aaaa.jsonl").write_text(
            "\n".join(json.dumps(line) for line in lines) + "\n")
        sync.sync(quiet=True)
        session = codex.read_session(next(day.glob("*.jsonl")))
        self.assertEqual((session.session_id, session.branch), ("0199-aaaa", "PROJ-42-fix"))
        self.assertEqual([t.role for t in session.turns], ["you", "call", "result", "agent"])
        self.assertEqual(session.turns[2].text, "README.md")
        members = record.thread_members("PROJ-42")
        self.assertEqual(len(members), 1)
        self.assertIn("codex session", (record.chat_dir(members[0]) / "context.md").read_text())


class AgentChoice(RepoTest):
    def tearDown(self):
        for name in config.ENVIRONMENT.values():
            os.environ.pop(name, None)
        super().tearDown()

    def run_capturing(self, *args):
        """Runs `flo <args>` with the agent call replaced, returning (agent, model) it would use."""
        seen = {}

        def fake(agent, prompt, cwd, write, add_dirs, trace, model, on_answer, assets):
            seen.update(agent=agent.NAME, model=model, dirs=add_dirs)
            return "answer\nSUMMARY: fine", None

        real = runner.run_until_answered
        runner.run_until_answered = fake
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                cli.main(list(args))
        finally:
            runner.run_until_answered = real
        self.dirs = seen["dirs"]
        return seen["agent"], seen["model"]

    def test_defaults_flags_and_switching(self):
        record.ensure_chat("DEMO-1")
        self.assertEqual(self.run_capturing("DEMO-1", "q"), ("claude", "sonnet"))
        self.assertEqual(self.run_capturing("-m", "opus", "DEMO-1", "q"), ("claude", "opus"))
        self.assertEqual(self.run_capturing("-a", "cursor", "DEMO-1", "q"), ("cursor", None),
                         "switching agent for one run does not carry a claude model name over")
        self.assertEqual(self.run_capturing("-a", "cursor", "-m", "gpt-5", "DEMO-1", "q"), ("cursor", "gpt-5"))
        os.environ["FLO_AGENT"] = "cursor"
        self.assertEqual(self.run_capturing("DEMO-1", "q"), ("cursor", None))

    def test_the_call_can_reach_the_code_repo_and_every_data_root(self):
        record.ensure_chat("DEMO-1")
        self.run_capturing("DEMO-1", "q")
        self.assertIn(str(record.ROOT), self.dirs)
        for root in record.DATA_ROOTS:
            self.assertIn(str(root), self.dirs)

    def test_codex_is_capture_only(self):
        code, _, err = run_cli("config", "agent", "codex")
        self.assertEqual(code, 1)
        self.assertIn("recorded", err)
        code, _, err = run_cli("-a", "nope", "DEMO-1", "q")
        self.assertIn("unknown agent", err)


class Cli(RepoTest):

    def test_help_everywhere(self):
        for args in (["help"], ["--help"], ["new", "--help"], ["brief", "-h"], ["help", "sync"],
                     ["help", "thread"], ["help", "related"]):
            code, out, _ = run_cli(*args)
            self.assertEqual(code, 0)
            self.assertIn("usage", out)
            self.assertIn("flo", out)

    def test_new_rejects_flags_and_scaffolds(self):
        code, _, err = run_cli("new", "--bogus")
        self.assertEqual(code, 1)
        self.assertIn("unknown option", err)
        self.assertFalse(record.chat_dir("--bogus").exists())
        code, out, _ = run_cli("new", "DEMO-2", "fix the thing")
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), str(record.chat_dir("DEMO-2")))
        self.assertIn("flo new DEMO-2", git(self.repo, "log", "--oneline"))

    def test_retired_verbs_point_at_the_one_command(self):
        code, _, err = run_cli("ask", "x")
        self.assertEqual(code, 1)
        self.assertIn('flo "<question>"', err)

    def test_run_outside_a_chat_says_how_to_fix_it(self):
        os.chdir(tempfile.mkdtemp())
        code, _, err = run_cli("what is this")
        self.assertEqual(code, 1)
        self.assertIn("nothing named here", err)

    def test_brief_hook_is_silent_outside_a_chat(self):
        os.chdir(tempfile.mkdtemp())
        sys.stdin = io.StringIO("{}")
        try:
            code, out, _ = run_cli("brief", "--hook")
        finally:
            sys.stdin = sys.__stdin__
        self.assertEqual((code, out), (0, ""))

    def test_brief_hook_injects_inside_a_chat(self):
        folder, _ = record.ensure_chat("DEMO-3", "the brief")
        sys.stdin = io.StringIO(json.dumps({"cwd": str(folder)}))
        try:
            _, out, _ = run_cli("brief", "--hook")
        finally:
            sys.stdin = sys.__stdin__
        self.assertIn("the brief", json.loads(out)["hookSpecificOutput"]["additionalContext"])


class Names(RepoTest):
    def test_first_word_is_a_name_only_when_it_looks_like_one(self):
        record.ensure_chat("scratchpad")
        self.assertTrue(cli.looks_like_name("billing-portal-migration-create-invoice-pdf-export"))
        self.assertTrue(cli.looks_like_name("PROJ-2041"))
        self.assertTrue(cli.looks_like_name("v2_spike"))
        self.assertTrue(cli.looks_like_name("scratchpad"), "an existing plain-word chat counts")
        self.assertFalse(cli.looks_like_name("why"), "a plain word starts a question")
        self.assertFalse(cli.looks_like_name("what is non-sticky?"), "a quoted question is text")
        self.assertFalse(cli.looks_like_name("../escape"))
        self.assertFalse(cli.looks_like_name("sync"))
        self.assertFalse(cli.looks_like_name("thread"))

    def test_new_accepts_any_name_and_refuses_bad_ones(self):
        code, out, _ = run_cli("new", "billing-portal-migration", "start here")
        self.assertEqual(code, 0)
        self.assertTrue((record.chat_dir("billing-portal-migration") / "context.md").exists())
        for bad in ("../escape", "sync", "has space", "_inbox", "_threads"):
            code, _, err = run_cli("new", bad)
            self.assertEqual(code, 1, bad)

    def test_a_bare_ticket_id_opens_a_minted_folder_in_its_thread(self):
        name, thread = cli.chat_for_run("PROJ-9999")
        self.assertEqual(thread, "PROJ-9999")
        self.assertTrue(name.startswith("proj-9999-"))
        record.ensure_chat(name, thread=thread)
        record.refresh_threads([thread])
        self.assertEqual(cli.chat_for_run("PROJ-9999"), (name, "PROJ-9999"),
                         "a second run continues the thread's newest chat")

    def test_a_name_the_user_types_is_used_as_typed(self):
        self.assertEqual(cli.chat_for_run("my-spike"), ("my-spike", None))


class Config(RepoTest):
    def tearDown(self):
        os.environ.pop("FLO_MODEL", None)
        super().tearDown()

    def test_precedence_flag_env_file_default(self):
        self.assertEqual(config.get("model"), "sonnet")
        self.assertEqual(config.get("summary_model"), "haiku")
        with contextlib.redirect_stdout(io.StringIO()):
            cli.main(["config", "model", "opus"])
        self.assertEqual(config.get("model"), "opus")
        self.assertIn('model = "opus"', (self.repo / "config.toml").read_text())
        self.assertIn("flo config: model = opus", git(self.repo, "log", "--oneline"))
        os.environ["FLO_MODEL"] = "haiku"
        self.assertEqual(config.get("model"), "haiku")
        self.assertEqual(config.get("model", "sonnet"), "sonnet", "the -m flag wins over everything")

    def test_config_shows_sources_and_rejects_unknown_keys(self):
        code, out, _ = run_cli("config")
        self.assertIn("agent = claude   (default)", out)
        self.assertIn("model = sonnet   (claude default)", out)
        self.assertIn(f"data = {self.repo}", out)
        code, _, err = run_cli("config", "colour", "blue")
        self.assertEqual(code, 1)

    def test_data_is_machine_local_and_never_committed(self):
        """Which data repo a machine writes to is a property of the machine: the office Mac writes
        to flo-work and this one to flo-personal, so a committed value would fight between them."""
        other = make_repo()
        with contextlib.redirect_stdout(io.StringIO()):
            cli.main(["config", "data", str(other)])
        local = self.repo / "config.local.toml"
        self.assertIn(f'data = "{other}"', local.read_text())
        self.assertFalse((self.repo / "config.toml").exists(), "data must not reach config.toml")
        self.assertEqual(git(self.repo, "log", "--oneline").count("flo config"), 0)
        self.assertIn("config.local.toml", (self.repo / ".gitignore").read_text())
        self.assertEqual(git(self.repo, "status", "--porcelain").strip(), "",
                         "the local file is ignored, so it leaves the tree clean")
        self.assertEqual(record.resolve_data_roots(self.repo), [other])
        self.assertEqual(config.lookup("data")[1], "config.local.toml")

    def test_several_roots_and_clearing_them(self):
        first, second = make_repo(), make_repo()
        with contextlib.redirect_stdout(io.StringIO()):
            cli.main(["config", "data", f"{first}{os.pathsep}{second}"])
        self.assertEqual(record.resolve_data_roots(self.repo), [first, second])
        _, out, _ = run_cli("config", "data")
        self.assertEqual(out.strip(), f"{self.repo}")      # the live roots of this process
        with contextlib.redirect_stdout(io.StringIO()):
            cli.main(["config", "data", ""])
        self.assertFalse((self.repo / "config.local.toml").exists())
        self.assertEqual(record.resolve_data_roots(self.repo), [self.repo])

    def test_a_bad_data_path_is_refused(self):
        code, _, err = run_cli("config", "data", "/no/such/place")
        self.assertEqual(code, 1)
        self.assertIn("no such directory", err)

    def test_committed_and_local_settings_coexist(self):
        other = make_repo()
        with contextlib.redirect_stdout(io.StringIO()):
            cli.main(["config", "data", str(other)])
            cli.main(["config", "model", "opus"])
        self.assertIn(f'data = "{other}"', (self.repo / "config.local.toml").read_text())
        committed = (self.repo / "config.toml").read_text()
        self.assertIn('model = "opus"', committed)
        self.assertNotIn("data", committed)
        self.assertEqual(config.get("model"), "opus")
        self.assertEqual(record.resolve_data_roots(self.repo), [other])

    def test_a_committed_data_default_still_works_but_local_wins(self):
        committed, local = make_repo(), make_repo()
        (self.repo / "config.toml").write_text(f'data = "{committed}"\n')
        self.assertEqual(record.resolve_data_roots(self.repo), [committed])
        (self.repo / "config.local.toml").write_text(f'data = "{local}"\n')
        self.assertEqual(record.resolve_data_roots(self.repo), [local])
        os.environ["FLO_DATA"] = str(committed)
        self.assertEqual(record.resolve_data_roots(self.repo), [committed], "the env wins over both")


class Display(unittest.TestCase):
    def test_stream_lines_roles_and_full_arguments(self):
        state = {}
        lines = claude.stream_lines({"type": "assistant", "message": {"content": [
            {"type": "thinking", "thinking": "hmm"},
            {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "x" * 300}}]}}, state)
        self.assertEqual(lines[0], ("think", "hmm"))
        self.assertIn("x" * 300, lines[1][1])
        result = claude.stream_lines({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "boom", "is_error": True}]}}, state)
        self.assertEqual(result[0][0], "error")
        self.assertTrue(result[0][1].startswith("Bash"))

    def test_split_trailer(self):
        self.assertEqual(runner.split_trailer("body\nSUMMARY: found it", "SUMMARY", "fb"), ("body", "found it"))
        self.assertEqual(runner.split_trailer("body only", "SUMMARY", "fb"), ("body only", "fb"))

    def test_trace_gets_full_text_even_when_terminal_clips(self):
        terminal.VERBOSE = False
        try:
            trace = io.StringIO()
            with contextlib.redirect_stderr(io.StringIO()) as echo:
                terminal.log_line("\n".join(f"line {i}" for i in range(200)), trace, role="agent")
            self.assertIn("line 199", trace.getvalue())
            self.assertIn("FLO_VERBOSE=0", echo.getvalue())
        finally:
            terminal.VERBOSE = True


if __name__ == "__main__":
    unittest.main()
