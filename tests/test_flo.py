"""Tests for flo's deterministic parts. No `claude -p` calls: those cost real money and are
exercised by hand. Run: python3 -m unittest discover -s tests
"""
import contextlib
import io
import json
import multiprocessing
import os
import re
import sqlite3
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
from flo import agents, cli, config, migrate, record, redact, sync  # noqa: E402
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


class RepoTest(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        record.set_root(self.repo, [self.repo])
        self.cwd = os.getcwd()

    def tearDown(self):
        os.chdir(self.cwd)
        os.environ.pop("FLO_DATA", None)
        record.ROOT_ERROR = None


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


# --- naming -----------------------------------------------------------------------------------

class Naming(RepoTest):
    def test_slugify_caps_at_name_words(self):
        self.assertEqual(record.slugify("Why does the invoice export POST return 409?"),
                         "why-does-the-invoice-export")
        self.assertEqual(record.slugify("  --  "), "")

    def test_sid8_is_the_stable_part_of_a_name(self):
        self.assertEqual(record.sid8("00000000-0000-0000-0000-000000000000"), "00000000")
        self.assertEqual(record.sid8("0199-aaaa"), "0199aaaa")
        self.assertEqual(record.sid8(""), "00000000")
        self.assertEqual(record.sid8(None), "00000000")

    def test_folder_name_puts_the_date_first_and_the_id_last(self):
        name = record.folder_name("Redaction and flat folders",
                                  sync.local_time("2026-11-09T10:00:00+07:00"), "a3f9c1b2-dead")
        self.assertEqual(name, "20261109-100000-redaction-and-flat-folders-a3f9c1b2")
        found = record.FOLDER.match(name)
        self.assertEqual((found.group(1), found.group(2), found.group(3), found.group(4)),
                         ("20261109", "100000", "redaction-and-flat-folders", "a3f9c1b2"))

    def test_a_folder_minted_before_the_time_was_added_still_parses(self):
        found = record.FOLDER.match("20261109-redaction-and-flat-folders-a3f9c1b2")
        self.assertEqual((found.group(1), found.group(2), found.group(3), found.group(4)),
                         ("20261109", None, "redaction-and-flat-folders", "a3f9c1b2"))

    def test_an_untitled_session_still_gets_a_name(self):
        name = record.folder_name("", sync.local_time("2026-11-09T10:00:00+07:00"), "abcdefgh")
        self.assertEqual(name, "20261109-100000-session-abcdefgh")

    def test_folders_sort_chronologically(self):
        """Date-first is the point of the rename: `ls` is a timeline."""
        when = sync.local_time("2026-11-09T10:00:00+07:00")
        names = [record.folder_name("b topic", when, "11111111"),
                 record.folder_name("a topic", sync.local_time("2026-12-01T10:00:00+07:00"),
                                    "22222222")]
        self.assertEqual(sorted(names)[-1][:8], "20261201")

    def test_folders_on_one_day_sort_by_start_time(self):
        late = record.folder_name("a topic", sync.local_time("2026-11-09T21:05:09+07:00"), "11111111")
        early = record.folder_name("z topic", sync.local_time("2026-11-09T08:30:00+07:00"), "22222222")
        self.assertEqual(sorted([late, early]), [early, late])
        self.assertEqual(early, "20261109-083000-z-topic-22222222")


# --- read and write roots ---------------------------------------------------------------------

class Roots(unittest.TestCase):
    """Code and data in separate repos, and one machine recording into exactly one of them."""

    def setUp(self):
        self.code = make_repo(workflows=False)
        self.mine = make_repo()
        self.theirs = make_repo()
        self.cwd = os.getcwd()
        record.set_root(self.code, [self.mine, self.theirs])

    def tearDown(self):
        os.chdir(self.cwd)
        os.environ.pop("FLO_DATA", None)
        record.ROOT_ERROR = None
        record.set_root(self.code, [self.code])

    def test_writes_go_to_the_write_root(self):
        record.ensure_session_dir("20261108-fresh-aaaaaaaa")
        self.assertTrue((self.mine / "workflows" / "20261108-fresh-aaaaaaaa").is_dir())
        self.assertEqual(record.STATE, self.mine / ".flo")
        self.assertEqual(sync.state_path().parent, self.mine / ".flo")

    def test_write_need_not_be_listed_in_read(self):
        """`write` is always readable: listing it is optional, never required."""
        record.set_root(self.code, [self.theirs], write=self.mine)
        self.assertEqual(record.WRITE, self.mine)
        self.assertEqual(record.READ_ROOTS, [self.mine, self.theirs])

    def test_reads_span_every_root(self):
        folder = self.theirs / "workflows" / "20261108-far-away-bbbbbbbb"
        folder.mkdir(parents=True)
        (folder / record.SESSION_FILE).write_text(
            "---\nsession: b\nstarted: 2026-11-08T10:00:00+07:00\n---\n\n# Far away\n\n"
            "## Summary\n\nIt was a header mismatch.\n\n## Transcript\n\n")
        record.forget()
        self.assertIn("20261108-far-away-bbbbbbbb", [p.name for p in record.session_dirs()])
        self.assertTrue(record.session_exists("20261108-far-away-bbbbbbbb"))
        self.assertEqual(record.session_dir("20261108-far-away-bbbbbbbb").parent.parent,
                         self.theirs)
        self.assertIn("Far away", record.brief("far-away"))

    def test_a_second_root_is_read_only(self):
        """restate() used to guard this by hand; now one predicate covers every writer."""
        mine = self.mine / "workflows" / "20261108-mine-cccccccc" / record.SESSION_FILE
        theirs = self.theirs / "workflows" / "20261108-theirs-dddddddd" / record.SESSION_FILE
        self.assertTrue(record.writable(mine))
        self.assertFalse(record.writable(theirs))

    def test_new_read_write_keys(self):
        (self.code / "config.local.toml").write_text(
            f'read = ["{self.mine}", "{self.theirs}"]\nwrite = "{self.mine}"\n')
        self.assertEqual(record.resolve_roots(self.code), ([self.mine, self.theirs], self.mine))

    def test_write_is_prepended_to_read_when_omitted(self):
        (self.code / "config.local.toml").write_text(
            f'read = ["{self.theirs}"]\nwrite = "{self.mine}"\n')
        self.assertEqual(record.resolve_roots(self.code), ([self.mine, self.theirs], self.mine))

    def test_two_write_roots_are_a_configuration_error(self):
        """Two would either duplicate every session or silently drop half of them."""
        (self.code / "config.local.toml").write_text(
            f'read = ["{self.mine}"]\nwrite = ["{self.mine}", "{self.theirs}"]\n')
        record.ROOT_ERROR = None
        record.resolve_roots(self.code)
        self.assertIn("write takes one path", record.ROOT_ERROR)

    def test_the_old_data_key_still_means_what_it_meant(self):
        (self.code / "config.local.toml").write_text(
            f'data = "{self.mine}{os.pathsep}{self.theirs}"\n')
        self.assertEqual(record.resolve_roots(self.code), ([self.mine, self.theirs], self.mine))

    def test_flo_data_wins_over_the_config_file(self):
        (self.code / "config.local.toml").write_text(f'write = "{self.theirs}"\n')
        self.assertEqual(record.resolve_roots(self.code), ([self.theirs], self.theirs))
        os.environ["FLO_DATA"] = f"{self.mine}{os.pathsep}{self.theirs}"
        self.assertEqual(record.resolve_roots(self.code), ([self.mine, self.theirs], self.mine))

    def test_nothing_configured_keeps_everything_in_the_code_repo(self):
        self.assertEqual(record.resolve_roots(self.code), ([self.code], self.code))

    def test_recording_where_workflows_is_gitignored_keeps_the_files_and_does_not_crash(self):
        """`git add` refuses an ignored path and fails the whole command. The code repo ignores
        workflows/ on purpose, so the fallback must keep the file and skip the commit, not blow up
        a Stop hook."""
        (self.code / ".gitignore").write_text(".flo/\nconfig.local.toml\nworkflows/\n")
        git(self.code, "add", ".gitignore")
        git(self.code, "commit", "-q", "-m", "ignore workflows")
        record.set_root(self.code, [self.code])
        folder, _ = record.ensure_session_dir("20261108-fallback-aaaaaaaa")
        path = folder / record.SESSION_FILE
        path.write_text("# fallback\n")
        with record.locked():
            record.commit([path], "should not be committed")
        self.assertTrue(path.is_file(), "the file on disk is the record")
        self.assertNotIn("workflows", git(self.code, "log", "--name-only", "--format="))

    def test_recording_into_the_code_repo_says_so(self):
        """config.local.toml is gitignored, so a fresh clone of the code has no data root and
        silently records transcripts into the code clone. That has to be visible."""
        record.set_root(self.code, [self.code])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            sync.sync()
        self.assertIn("no data root", out.getvalue())
        self.assertIn(str(self.code), out.getvalue())

    def test_a_configured_root_says_nothing_about_it(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            sync.sync()
        self.assertNotIn("no data root", out.getvalue())

    def test_commit_splits_paths_between_the_repos_that_own_them(self):
        folder, _ = record.ensure_session_dir("20261108-fresh-eeeeeeee")
        (folder / record.SESSION_FILE).write_text("# fresh\n")
        (self.code / "config.toml").write_text('agent = "claude"\n')
        with record.locked():
            record.commit([self.code / "config.toml", folder / record.SESSION_FILE],
                          "one call, two repos")
        self.assertIn("config.toml", git(self.code, "show", "--name-only", "--format=", "HEAD"))
        self.assertIn("workflows/20261108-fresh-eeeeeeee/session.md",
                      git(self.mine, "show", "--name-only", "--format=", "HEAD"))
        self.assertEqual(git(self.mine, "status", "--porcelain").strip(), "")

    def test_a_path_in_no_root_is_skipped_rather_than_crashing(self):
        stray = Path(tempfile.mkdtemp()) / "stray.md"
        stray.write_text("x")
        with record.locked():
            record.commit([stray], "nothing to do")
        self.assertIsNone(record.owning_root(stray))

    def test_a_bare_data_clone_gets_its_own_gitignore(self):
        """.flo/ is machine-local, and a data repo cloned without one would commit its sync state."""
        bare = make_repo(gitignore=False)
        record.set_root(self.code, [bare])
        self.assertEqual(record.ensure_data_root(), bare / ".gitignore")
        self.assertIn(".flo/", (bare / ".gitignore").read_text())
        self.assertIsNone(record.ensure_data_root(), "writing it twice would clobber an edit")


# --- frontmatter ------------------------------------------------------------------------------

class Frontmatter(AgentRoots):
    def test_a_placeholder_is_quoted_so_the_yaml_stays_valid(self):
        """`branch: -` opens a YAML block sequence, so GitHub's preview failed on line 4 for 397 of
        417 transcripts."""
        self.write_session("aaaaaaaa-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", "something vague", branch="")])
        sync.sync(quiet=True)
        for line in self.only_session().read_text().split("\n---\n")[0].splitlines():
            if ": " in line:
                _, _, value = line.partition(": ")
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

    def test_the_routing_keys_are_gone(self):
        """`chat:` and `thread:` described a grouping that no longer exists."""
        self.write_session("aaaaaaaa-2222", [
            transcript_line("user", "2026-10-18T03:00:00Z", "why does it fail?")])
        sync.sync(quiet=True)
        front = self.only_session().read_text().split("\n---\n")[0]
        self.assertNotIn("chat:", front)
        self.assertNotIn("thread:", front)
        self.assertIn("session:", front)
        self.assertIn("source:", front)

    def test_the_digest_reads_a_quoted_header_back(self):
        self.write_session("bbbbbbbb-2222", [
            transcript_line("user", "2026-10-18T03:00:00Z", "something vague", branch="")])
        sync.sync(quiet=True)
        started, title, _ = record.digest(self.only_folder())
        self.assertEqual(started, "2026-10-18")
        self.assertEqual(title, "something vague")


# --- the turn index ---------------------------------------------------------------------------

class Toc(AgentRoots):
    def long_session(self, name="cccccccc-3333"):
        return self.write_session(name, [
            transcript_line("user", "2026-10-18T03:00:00Z", "why does the POST return 409?"),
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
        text = self.only_session().read_text()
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
        self.assertEqual([r[0] for r in rows[1:]], [r[1] + 1 for r in rows[:-1]])
        self.assertEqual(rows[-1][1], len(lines))

    def test_a_range_sliced_out_is_that_turn_and_its_tool_output(self):
        self.long_session()
        sync.sync(quiet=True)
        path = self.only_session()
        start, end, _ = self.rows(path.read_text())[1]
        cut = subprocess.run(["sed", "-n", f"{start},{end}p", str(path)],
                             capture_output=True, text=True).stdout
        self.assertTrue(cut.startswith("### claude · 2026-10-18 10:01"))
        self.assertIn("**Bash**", cut)
        self.assertIn("### Decisions", cut, "an agent's own heading stays inside its turn")
        self.assertNotIn("### you · 2026-10-18 10:03", cut)

    def test_the_block_sits_above_the_transcript_and_is_idempotent(self):
        self.long_session()
        sync.sync(quiet=True)
        text = self.only_session().read_text()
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
        path = self.only_session()
        self.assertEqual(sync.existing_summary(path), record.SUMMARY_PENDING)
        path.write_text(path.read_text().replace(record.SUMMARY_PENDING, "It was a header mismatch."))
        self.assertEqual(sync.existing_summary(path), "It was a header mismatch.")


    def test_a_turn_heading_inside_tool_output_does_not_split_the_turn(self):
        """A `sed -n` of a session.md is ordinary tool output in flo's own sessions."""
        lines = ["## Transcript", "", "### you · 2026-10-18 10:00", "", "> show it", "",
                 "### claude · 2026-10-18 10:01", "", "```", "### you · 2026-10-18 10:03", "```"]
        self.assertEqual([label for label, _, _ in sync.turn_ranges(lines)],
                         ["you · 2026-10-18 10:00", "claude · 2026-10-18 10:01"])

    def test_an_unbalanced_fence_falls_back_to_counting_every_heading(self):
        lines = ["### you · 2026-10-18 10:00", "", "```", "half a fence", "",
                 "### claude · 2026-10-18 10:01", "", "Done."]
        self.assertEqual(len(sync.turn_ranges(lines)), 2)


class Rendering(AgentRoots):
    def render(self, records):
        path = self.write_session("aaaaaaaa-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", "go"), *records])
        return sync.render(claude.read_session(path), "s")

    def calls(self, *calls, at="2026-10-18T03:00:01Z"):
        return transcript_line("assistant", at, [
            {"type": "tool_use", "id": call_id, "name": name, "input": arguments}
            for call_id, name, arguments in calls])

    def results(self, *results, at="2026-10-18T03:00:02Z", error=False):
        return transcript_line("user", at, [
            {"type": "tool_result", "tool_use_id": call_id, "content": text, "is_error": error}
            for call_id, text in results])

    def assertInOrder(self, text, *parts):
        at = -1
        for part in parts:
            found = text.find(part, at + 1)
            self.assertGreater(found, at, f"{part!r} missing or out of order")
            at = found

    def test_parallel_calls_each_render_beside_their_own_result(self):
        text = self.render([
            self.calls(("t1", "Bash", {"command": "a", "description": "one"}),
                       ("t2", "Bash", {"command": "b", "description": "two"})),
            self.results(("t2", "out-2")), self.results(("t1", "out-1"))])
        self.assertInOrder(text, "**Bash** · one", "out-1", "**Bash** · two", "out-2")

    def test_bash_shows_description_and_command_not_json(self):
        text = self.render([self.calls(("t1", "Bash", {"command": "ls -la", "description":
                                                        "List files", "timeout": 5000}))])
        self.assertIn("**Bash** · List files\n\n```sh\nls -la\n```", text)
        self.assertNotIn('"command"', text)
        self.assertNotIn("5000", text)

    def test_noise_keys_never_reach_the_file(self):
        session = agents.Session("antigravity", "766ce72d-fa99", Path("/x.jsonl"), turns=[
            agents.Turn("you", "go", "2026-10-18T03:00:00Z"),
            agents.Turn("call", "run_command", "2026-10-18T03:00:01Z", "1:0", {
                "CommandLine": "git status", "WaitMsBeforeAsync": 10000, "BypassSandbox": True,
                "toolSummary": "Check the tree"})])
        text = sync.render(session, "s")
        self.assertIn("**run_command** · Check the tree\n\n```sh\ngit status\n```", text)
        for noise in ("WaitMsBeforeAsync", "BypassSandbox", "toolSummary", "10000"):
            self.assertNotIn(noise, text)

    def test_each_known_tool_gets_its_one_line_header(self):
        text = self.render([self.calls(
            ("t1", "Read", {"file_path": "app/x.rb", "offset": 225, "limit": 36}),
            ("t2", "Grep", {"pattern": "def handle", "path": "app/lib"}),
            ("t3", "Skill", {"skill": "superpowers:writing-plans"}),
            ("t4", "Agent", {"subagent_type": "Explore", "description": "Find the retry",
                             "prompt": "look for retries"}),
            ("t5", "mcp__gitlab__get_merge_request", {"merge_request_iid": 2702}),
            ("t6", "Write", {"file_path": "notes/plan.md", "content": "# Plan"}))])
        for header in ("**Read** `app/x.rb` · lines 225–260", "**Grep** `def handle` in `app/lib`",
                       "**Skill** `superpowers:writing-plans`", "**Agent** · Explore · Find the retry",
                       '**gitlab.get_merge_request** `{"merge_request_iid": 2702}`',
                       "**Write** `notes/plan.md`\n\n```md\n# Plan\n```"):
            self.assertIn(header, text)

    def test_an_edit_renders_as_a_diff(self):
        text = self.render([self.calls(("t1", "Edit", {
            "file_path": "a.rb", "old_string": "x = 1\ny = 2", "new_string": "x = 3"}))])
        self.assertIn("**Edit** `a.rb`\n\n```diff\n-x = 1\n-y = 2\n+x = 3\n```", text)

    def test_a_long_result_shows_fifteen_lines_and_folds_the_rest(self):
        output = "\n".join(f"line {n}" for n in range(1, 41))
        text = self.render([self.calls(("t1", "Bash", {"command": "seq"})),
                            self.results(("t1", output))])
        self.assertInOrder(text, "line 15\n```", "<details><summary>25 more lines</summary>",
                           "line 16\n", "line 40\n```", "</details>")

    def test_only_tool_output_is_cut_at_the_result_cap(self):
        prompt = "p" * 20_000
        path = self.write_session("aaaaaaaa-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", prompt),
            self.calls(("t1", "Bash", {"command": "cat big"})),
            self.results(("t1", "o" * 20_000))])
        text = sync.render(claude.read_session(path), "s")
        self.assertIn(prompt, text)
        self.assertIn("[cut at 16 KB, full text in", text)
        self.assertNotIn("o" * 17_000, text)

    def test_an_error_result_is_marked(self):
        text = self.render([self.calls(("t1", "Bash", {"command": "false"})),
                            self.results(("t1", "exit 1"), error=True)])
        self.assertInOrder(text, "**Bash**", "**error**", "exit 1")

    def test_an_empty_result_is_one_line(self):
        text = self.render([self.calls(("t1", "Bash", {"command": "true"})),
                            self.results(("t1", ""))])
        self.assertIn("_(no output)_", text)

    def test_an_unknown_tool_falls_back_to_compact_json(self):
        text = self.render([self.calls(("t1", "Frobnicate", {"level": 3, "WaitMsBeforeAsync": 9}))])
        self.assertIn('**Frobnicate** `{"level": 3}`', text)

    def test_calls_without_ids_render_in_order_unpaired(self):
        session = agents.Session("codex", "0199-aaaa", Path("/x.jsonl"), turns=[
            agents.Turn("you", "go", "2026-10-18T03:00:00Z"),
            agents.Turn("call", "shell", "2026-10-18T03:00:01Z", "", {"command": ["ls"]}),
            agents.Turn("call", "shell", "2026-10-18T03:00:01Z", "", {"command": ["pwd"]}),
            agents.Turn("result", "README.md", "2026-10-18T03:00:02Z"),
            agents.Turn("result", "/Users/x", "2026-10-18T03:00:02Z")])
        self.assertInOrder(sync.render(session, "s"), "```sh\nls\n```", "```sh\npwd\n```",
                           "**result**", "README.md", "**result**", "/Users/x")

    def test_tool_calls_before_any_reply_get_the_agent_heading(self):
        text = self.render([self.calls(("t1", "Bash", {"command": "ls"})),
                            self.results(("t1", "README.md")),
                            transcript_line("assistant", "2026-10-18T03:00:03Z",
                                            [{"type": "text", "text": "Done."}])])
        lines = text.split("\n")
        rows = sync.turn_ranges(lines)
        self.assertEqual([label for label, _, _ in rows][:2],
                         ["you · 2026-10-18 10:00", "claude · 2026-10-18 10:00"])
        you = "\n".join(lines[rows[0][1] - 1:rows[0][2]])
        self.assertNotIn("**Bash**", you)
        self.assertInOrder(text, "### claude · 2026-10-18 10:00", "**Bash**", "Done.")

    def test_a_long_run_of_calls_without_a_reply_splits_into_readable_turns(self):
        """agy rarely writes between calls, so one unsplit turn held 12,000 lines."""
        output = "\n".join(f"line {n}" for n in range(40))
        records = []
        for n in range(30):
            records += [self.calls((f"t{n}", "Bash", {"command": f"step {n}"})),
                        self.results((f"t{n}", output))]
        text = self.render(records)
        lines = text.split("\n")
        rows = sync.turn_ranges(lines)
        self.assertGreater(len(rows), 3)
        for _, start, end in rows:
            self.assertLessEqual(end - start, sync.TURN_LINES + 60)
        for _, start, _ in rows[2:]:
            self.assertTrue(lines[start + 1].startswith("**Bash**"), "a split lands on a call")

    def test_the_turn_table_says_how_to_list_one_turns_calls(self):
        self.render([self.calls(("t1", "Bash", {"command": "ls"}))])
        text = sync.render(claude.read_session(self.projects / "-Users-x" / "aaaaaaaa-1111.jsonl"), "s")
        self.assertIn("awk 'NR>=<first> && NR<=<last> && /^\\*\\*/ {print NR\": \"$0}'", text)

    def test_backticks_in_commands_paths_and_output_stay_contained(self):
        text = self.render([
            self.calls(("t1", "Bash", {"command": "echo '```'"}), ("t2", "Read", {"file_path": "a`b.md"})),
            self.results(("t1", "```\n### you · 2026-10-18 10:09\n```"), ("t2", "x")),
            transcript_line("assistant", "2026-10-18T03:00:03Z", [{"type": "text", "text": "Done."}])])
        self.assertIn("**Read** ``a`b.md``", text)
        labels = [label for label, _, _ in sync.turn_ranges(text.split("\n"))]
        self.assertEqual(labels, ["you · 2026-10-18 10:00", "claude · 2026-10-18 10:00",
                                  "claude · 2026-10-18 10:00"])

    def test_old_and_new_formats_both_read_back(self):
        old = ("---\nagent: claude\nsession: aaaaaaaa-1111\nstarted: 2026-10-18T10:00:00+07:00\n---\n\n"
               "# t\n\n## Summary\n\nOld summary.\n\n## Transcript\n\n### you · 2026-10-18 10:00\n\n"
               "> go\n\n### claude · 2026-10-18 10:01\n\n**call** `Bash`\n\n```json\n{\n \"command\": \"ls\"\n}\n```\n\n"
               "**result**\n\n```\nREADME.md\n```\n")
        text = self.render([self.calls(("t1", "Bash", {"command": "ls"})), self.results(("t1", "x"))])
        for body, summary in ((old, "Old summary."), (text, "s")):
            path = Path(tempfile.mkdtemp()) / "session.md"
            path.write_text("\n".join(sync.with_toc(body.split("\n"))))
            self.assertEqual(sync.existing_summary(path), summary)
            self.assertEqual(sync.recorded_session(path).prompts, ["### you · "])
            self.assertEqual(list(migrate.prompts_in(path.read_text())), ["go"])


# --- capture ----------------------------------------------------------------------------------

class Sync(AgentRoots):
    def test_a_session_becomes_one_folder_named_after_itself(self):
        self.write_session("aaaaaaaa-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z",
                            "<system-reminder>noise</system-reminder>"),
            transcript_line("user", "2026-10-18T03:00:01Z", "why does the export POST return 409?"),
            transcript_line("assistant", "2026-10-18T03:00:02Z", [
                {"type": "text", "text": "Looking."},
                {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}]),
        ])
        self.assertEqual(sync.sync(quiet=True), 1)
        folder = self.only_folder()
        self.assertEqual(folder.name, "20261018-100001-why-does-the-export-post-aaaaaaaa")
        text = (folder / record.SESSION_FILE).read_text()
        self.assertIn("# why does the export POST return 409?", text)
        self.assertIn("**Bash**", text)
        self.assertNotIn("system-reminder", text)
        self.assertIn("workflows/20261018-100001-why-does-the-export-post-aaaaaaaa/session.md",
                      git(self.repo, "show", "--name-only", "--format=", "HEAD"))

    def test_nothing_is_routed_so_nothing_needs_an_inbox(self):
        """The old design had three routing rules and a fallback folder for when all three missed.
        A session with no cwd, no branch and no ticket id is now just a session."""
        self.write_session("bbbbbbbb-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", "what is a monad?", cwd="", branch="")])
        sync.sync(quiet=True)
        self.assertEqual(self.folders(), ["20261018-100000-what-is-a-monad-bbbbbbbb"])
        self.assertFalse((self.repo / "workflows" / "_inbox").exists())
        self.assertFalse((self.repo / "workflows" / "_threads").exists())

    def test_two_sessions_about_one_thing_get_a_folder_each(self):
        for name, stamp in (("aaaaaaaa-1111", "03:00:00"), ("bbbbbbbb-2222", "04:00:00")):
            self.write_session(name, [transcript_line(
                "user", f"2026-10-18T{stamp}Z", "PROJ-2041 invoice pdf exports")])
        sync.sync(quiet=True)
        self.assertEqual(self.folders(),
                         ["20261018-100000-proj-2041-invoice-pdf-exports-aaaaaaaa",
                          "20261018-110000-proj-2041-invoice-pdf-exports-bbbbbbbb"])

    def test_a_resumed_session_keeps_its_folder_even_when_the_title_changes(self):
        """The slug comes from a title that arrives late and is rewritten by the summary, so the
        folder has to be pinned or every improvement would orphan a folder."""
        path = self.write_session("aaaaaaaa-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", "first question")])
        sync.sync(quiet=True)
        first = self.only_folder().name
        path.write_text(path.read_text() + transcript_line(
            "assistant", "2026-10-18T03:05:00Z", [{"type": "text", "text": "more"}]) + "\n"
            + json.dumps({"type": "ai-title", "aiTitle": "A much better title"}) + "\n")
        sync.sync(quiet=True)
        self.assertEqual(self.folders(), [first], "a resumed session must not fork a second folder")

    def test_a_lost_sync_state_does_not_duplicate_a_folder(self):
        """`.flo/` is gitignored, so a folder that arrived over git has no state entry here."""
        self.write_session("aaaaaaaa-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", "first question")])
        sync.sync(quiet=True)
        first = self.only_folder().name
        sync.state_path().unlink()
        sync.sync(quiet=True)
        self.assertEqual(self.folders(), [first])
        self.assertEqual(record.find_by_id("aaaaaaaa-1111").name, first)

    def test_flo_own_runs_are_skipped(self):
        self.write_session("dddddddd-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", f"{sync.PROMPT_MARK}\ndo the thing")])
        self.assertEqual(sync.sync(quiet=True), 0)
        self.assertEqual(self.folders(), [])

    def test_a_session_recorded_by_the_other_machine_is_never_rewritten(self):
        theirs = make_repo()
        record.set_root(self.repo, [self.repo, theirs])
        folder = theirs / "workflows" / "20261018-theirs-aaaaaaaa"
        folder.mkdir(parents=True)
        (folder / record.SESSION_FILE).write_text(
            "---\nsession: aaaaaaaa-1111\nstarted: 2026-10-18T10:00:00+07:00\n---\n\n"
            "# theirs\n\n## Summary\n\nTheirs.\n\n## Transcript\n\n")
        git(theirs, "add", "-A")
        git(theirs, "commit", "-q", "-m", "recorded over there")
        record.forget()
        self.write_session("aaaaaaaa-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", "mine now")])
        sync.sync(quiet=True)
        self.assertIn("# theirs", (folder / record.SESSION_FILE).read_text())
        self.assertEqual(git(theirs, "status", "--porcelain").strip(), "")

    def test_a_state_left_over_from_a_migration_done_elsewhere_self_heals(self):
        """`.flo/` is gitignored, so the other machine pulls the migration but keeps a state full of
        old paths. Without this it would be stuck: sync refuses, and migrate has nothing to do."""
        source = self.write_session("aaaaaaaa-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", "a question")])
        sync.sync(quiet=True)
        folder = self.only_folder().name
        stat = source.stat()
        sync.save_state({str(source): {
            "file": "workflows/a-chat-20261018/sessions/2026-10-18-aaaaaaaa.md",
            "size": stat.st_size, "mtime": stat.st_mtime, "summarised_mtime": stat.st_mtime}})
        self.assertFalse(sync.needs_migration(sync.load_state()),
                         "a path that no longer exists is a stale state, not an old archive")
        self.assertEqual(sync.sync(quiet=True), 0, "nothing to record: the session is already here")
        entry = sync.load_state()[str(source)]
        self.assertEqual(entry["folder"], folder)
        self.assertEqual(entry["file"], f"workflows/{folder}/session.md")
        self.assertEqual(self.folders(), [folder], "and no second copy of it")

    def test_an_unmatchable_stale_entry_is_recorded_again(self):
        source = self.write_session("bbbbbbbb-2222", [
            transcript_line("user", "2026-10-18T03:00:00Z", "a question")])
        stat = source.stat()
        sync.save_state({str(source): {
            "file": "workflows/gone-20261018/sessions/2026-10-18-ffffffff.md",
            "size": stat.st_size, "mtime": stat.st_mtime}})
        self.assertEqual(sync.sync(quiet=True), 1)
        self.assertEqual(self.folders(), ["20261018-100000-a-question-bbbbbbbb"])

    def test_an_archive_that_really_is_un_migrated_still_stops(self):
        folder = self.repo / "workflows" / "a-chat-20261018" / "sessions"
        folder.mkdir(parents=True)
        (folder / "2026-10-18-aaaaaaaa.md").write_text("---\nsession: aaaaaaaa-1111\n---\n\n# x\n")
        sync.save_state({"/x.jsonl": {
            "file": "workflows/a-chat-20261018/sessions/2026-10-18-aaaaaaaa.md",
            "size": 1, "mtime": 1}})
        self.assertTrue(sync.needs_migration(sync.load_state()))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(sync.sync(), 0)
        self.assertIn("flo migrate", out.getvalue())
        self.assertEqual(self.folders(), [], "and nothing was recorded a second time")

    def test_a_stop_hook_records_only_its_own_session(self):
        first = self.write_session("aaaaaaaa-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", "the first one")])
        self.write_session("bbbbbbbb-2222", [
            transcript_line("user", "2026-10-18T03:00:00Z", "the second one")])
        self.assertEqual(sync.sync(quiet=True, only=sync.hook_transcripts(
            {"transcript_path": str(first)})), 1)
        self.assertEqual(self.folders(), ["20261018-100000-the-first-one-aaaaaaaa"])

    def test_cursor_hook_names_its_transcript_by_conversation_id(self):
        folder = cursor.PROJECTS / "Users-x" / "agent-transcripts" / "c9"
        folder.mkdir(parents=True)
        (folder / "c9.jsonl").write_text("")
        self.assertEqual(sync.hook_transcripts({"conversation_id": "c9"}), [folder / "c9.jsonl"])
        self.assertIsNone(sync.hook_transcripts({"conversation_id": "../etc"}))
        self.assertIsNone(sync.hook_transcripts({}))


class UiCommands(AgentRoots):
    """What someone typed is the record; driving the harness is not. The archive held 90 `/clear`,
    39 `/model` and three sessions that were nothing else."""

    def test_a_ui_command_is_not_a_prompt(self):
        for name in ("clear", "model", "usage", "login", "mcp", "resume", "compact", "context"):
            self.assertIsNone(claude.human_text(command_prompt(name)), name)

    def test_a_skill_invocation_is_a_prompt(self):
        self.assertEqual(claude.human_text(command_prompt("flo", "brief billing")), "/flo brief billing")
        self.assertEqual(claude.human_text(command_prompt("code-review")), "/code-review")

    def test_a_namespaced_ui_command_still_counts(self):
        self.assertIsNone(claude.human_text(command_prompt("plugin:clear")))

    def test_a_session_that_is_only_a_ui_command_is_not_recorded(self):
        self.write_session("aaaaaaaa-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", command_prompt("clear"))])
        self.assertEqual(sync.sync(quiet=True), 0)
        self.assertEqual(self.folders(), [])

    def test_a_ui_command_inside_a_real_session_is_dropped_from_it(self):
        self.write_session("aaaaaaaa-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", command_prompt("model", "opus")),
            transcript_line("user", "2026-10-18T03:00:01Z", "now the real question"),
        ])
        sync.sync(quiet=True)
        text = self.only_session().read_text()
        self.assertIn("now the real question", text)
        self.assertNotIn("/model", text)
        self.assertEqual(self.only_folder().name, "20261018-100001-now-the-real-question-aaaaaaaa")

    def test_the_other_agents_drop_bare_commands_too(self):
        self.assertTrue(agents.bare_ui_command("/clear"))
        self.assertTrue(agents.bare_ui_command("  /compact  "))
        self.assertFalse(agents.bare_ui_command("/clear the cache please"))
        self.assertFalse(agents.bare_ui_command("clear"))
        self.assertIsNone(codex.human_text("/clear"))
        self.assertEqual(codex.human_text("clear the cache"), "clear the cache")
        self.assertIsNone(cursor.human_text("<user_query>/model</user_query>"))
        self.assertEqual(cursor.human_text("<user_query>why slow?</user_query>"), "why slow?")


# --- the index and the brief ------------------------------------------------------------------

class Index(AgentRoots):
    def record_sessions(self, *titles):
        for index, (stamp, title) in enumerate(titles):
            self.write_session(f"{index}{'a' * 7}-1111", [
                transcript_line("user", stamp, title)])
        sync.sync(quiet=True)

    def test_the_index_is_one_line_per_session_newest_first(self):
        self.record_sessions(("2026-10-18T03:00:00Z", "the older one"),
                            ("2026-11-02T03:00:00Z", "the newer one"))
        lines = [line for line in record.index_path().read_text().splitlines()
                 if line.startswith("- ")]
        self.assertEqual(len(lines), 2)
        self.assertIn("the newer one", lines[0])
        self.assertIn("the older one", lines[1])
        self.assertIn("2 session(s), newest first", record.index_path().read_text())

    def test_the_index_is_derived_so_it_cannot_drift(self):
        self.record_sessions(("2026-10-18T03:00:00Z", "the only one"))
        record.index_path().write_text("# flo index\n\n- garbage someone typed\n")
        record.forget()
        record.write_index()
        self.assertNotIn("garbage", record.index_path().read_text())
        self.assertIn("the only one", record.index_path().read_text())

    def test_an_index_line_names_the_folder_to_open(self):
        self.record_sessions(("2026-10-18T03:00:00Z", "why does the POST fail?"))
        line = record.index_line(self.only_folder())
        self.assertIn(f"`{self.only_folder().name}`", line)
        self.assertIn("2026-10-18", line)
        self.assertIn("why does the POST fail?", line)

    def test_the_summary_reaches_the_index(self):
        self.record_sessions(("2026-10-18T03:00:00Z", "why does the POST fail?"))
        path = self.only_session()
        path.write_text(path.read_text().replace(record.SUMMARY_PENDING,
                                                 "It was a header mismatch."))
        record.forget()
        record.write_index()
        self.assertIn("It was a header mismatch.", record.index_path().read_text())

    def test_the_index_spans_every_read_root(self):
        theirs = make_repo()
        folder = theirs / "workflows" / "20261001-from-the-other-mac-99999999"
        folder.mkdir(parents=True)
        (folder / record.SESSION_FILE).write_text(
            "---\nsession: 9\nstarted: 2026-10-01T10:00:00+07:00\n---\n\n"
            "# From the other mac\n\n## Summary\n\nDone there.\n\n## Transcript\n\n")
        record.write_index(theirs)
        record.set_root(self.repo, [self.repo, theirs])
        self.record_sessions(("2026-10-18T03:00:00Z", "from this mac"))
        joined = "\n".join(record.index_lines())
        self.assertIn("from this mac", joined)
        self.assertIn("From the other mac", joined)


class Brief(AgentRoots):
    def setUp(self):
        super().setUp()
        for index, (stamp, title) in enumerate([
                ("2026-10-18T03:00:00Z", "PROJ-2041 invoice pdf exports"),
                ("2026-10-20T03:00:00Z", "billing-portal css loading"),
                ("2026-11-08T03:00:00Z", "wezterm config tuning")]):
            self.write_session(f"{index}{'a' * 7}-1111", [transcript_line("user", stamp, title)])
        sync.sync(quiet=True)

    def test_a_term_searches_the_index(self):
        out = record.brief("billing-portal")
        self.assertIn("billing-portal css loading", out)
        self.assertNotIn("wezterm", out)
        self.assertIn("1 session(s) matching 'billing-portal'", out)

    def test_a_ticket_id_is_just_another_search_term(self):
        """No ticket machinery: the id is in the title, so a substring match finds it."""
        self.assertIn("invoice pdf exports", record.brief("PROJ-2041"))
        self.assertIn("invoice pdf exports", record.brief("proj-2041"))

    def test_an_exact_folder_name_briefs_that_one_session(self):
        name = next(p.name for p in record.session_dirs() if "wezterm" in p.name)
        out = record.brief(name)
        self.assertIn(f"flo session {name}", out)
        self.assertIn("session.md", out)
        self.assertIn("claude", out)

    def test_no_term_shows_what_is_recent(self):
        out = record.brief(days=3650)
        self.assertIn("3 session(s) from the last 3650 days", out)
        self.assertLess(out.index("wezterm"), out.index("invoice"), "newest first")

    def test_a_narrow_window_excludes_the_old_ones(self):
        joined = "\n".join(record.recent(days=2)[0])
        self.assertNotIn("invoice", joined)
        self.assertNotIn("billing-portal", joined)
        self.assertEqual(record.recent(days=0)[0], [])

    def test_nothing_found_says_so_plainly(self):
        out = record.brief("kubernetes")
        self.assertIn("no session matching 'kubernetes'", out)
        self.assertIn("That is a complete answer", out)

    def test_a_brief_never_prints_the_index_whole(self):
        """At 400 sessions the index is ~15k tokens, so a cap and a pointer, not the file."""
        hits, more = record.search("2026", limit=2)   # every index line carries its date
        self.assertEqual(len(hits), 2)
        self.assertEqual(more, 1)
        self.assertIn("… 1 more, find them with", record.brief("2026", limit=2))

    def test_the_brief_tells_the_agent_how_to_read(self):
        for out in (record.brief("billing-portal"), record.brief(days=3650)):
            self.assertIn("Never read a session.md or INDEX.md in full", out)
            self.assertIn("sed -n", out)


# --- summaries --------------------------------------------------------------------------------

class Summaries(AgentRoots):
    def setUp(self):
        super().setUp()
        self.write_session("aaaaaaaa-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", "why does the POST return 409?")])
        sync.sync(quiet=True)
        self.answer = "It was a header mismatch.\n\n**Decisions**\n\n- pass it through\n\nTITLE: Header mismatch on POST"

    def test_the_summary_prompt_asks_for_a_short_title(self):
        self.assertIn("at most 7 words", sync.SUMMARY_PROMPT.format(
            mark="", words=sync.TITLE_WORDS, transcript=""))

    def test_split_trailer(self):
        body, title = sync.split_trailer(self.answer, "TITLE", None)
        self.assertEqual(title, "Header mismatch on POST")
        self.assertNotIn("TITLE:", body)
        self.assertEqual(sync.split_trailer("no trailer here", "TITLE", "fallback"),
                         ("no trailer here", "fallback"))

    def test_a_summary_lands_in_the_file_and_the_index_but_not_the_folder_name(self):
        before = self.only_folder().name
        with mocked_model(self.answer):
            with mocked_clock(sync.IDLE_BEFORE_SUMMARY + 60):
                self.assertEqual(sync.summarise(quiet=True), 1)
        text = self.only_session().read_text()
        self.assertIn("It was a header mismatch.", text)
        self.assertIn("# Header mismatch on POST", text)
        self.assertEqual(self.only_folder().name, before,
                         "a folder that renamed itself would break every path already written down")
        self.assertIn("Header mismatch on POST", record.index_path().read_text())

    def test_a_summary_survives_a_rerender(self):
        with mocked_model(self.answer):
            with mocked_clock(sync.IDLE_BEFORE_SUMMARY + 60):
                sync.summarise(quiet=True)
        path = self.only_session()
        path.write_text(path.read_text().replace("## Transcript", "## Transcript\n\nextra"))
        sync.sync(quiet=True)
        self.assertIn("It was a header mismatch.", self.only_session().read_text())

    def test_replace_summary_leaves_the_turns_alone(self):
        """Used when the source transcript is gone, so re-rendering is impossible."""
        text = self.only_session().read_text()
        out = sync.replace_summary(text, "A new summary.", "A new title")
        self.assertIn("# A new title", out)
        self.assertIn("A new summary.", out)
        self.assertIn("### you · 2026-10-18 10:00", out)
        self.assertEqual(out.count("## Summary"), 1)

    def test_a_longer_summary_keeps_every_turn_range_on_its_heading(self):
        out = sync.replace_summary(self.only_session().read_text(),
                                   "Line one.\n\n**Decisions**\n- a\n- b", "A new title")
        lines = out.split("\n")
        for _, start, _ in sync.turn_ranges(lines):
            self.assertTrue(lines[start - 1].startswith("### "), lines[start - 1])
        rows = re.findall(r"^\| (\d+)–\d+ \| (.*?) \|$", out, re.M)
        self.assertEqual([lines[int(start) - 1] for start, _ in rows],
                         [f"### {label}" for _, label in rows])

    def test_an_unsummarised_session_waits_rather_than_being_called_twice(self):
        with mocked_model(None):
            with mocked_clock(sync.IDLE_BEFORE_SUMMARY + 60):
                self.assertEqual(sync.summarise(quiet=True), 0)
                self.assertEqual(sync.summarise(quiet=True), 0)
                self.assertEqual(sync.summarise(quiet=True), 0)
                # Three failures is the cap; the fourth makes no call at all.
                self.assertEqual(sync.summarise(quiet=True), 0)
        tries = next(iter(sync.load_state().values())).get("summary_tries")
        self.assertEqual(tries, sync.MAX_TRIES)

    def test_a_fresh_session_is_left_to_settle(self):
        with mocked_model(self.answer):
            self.assertEqual(sync.summarise(quiet=True), 0)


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


# --- the one-time conversion ------------------------------------------------------------------

class Migration(AgentRoots):
    def old_chat(self, chat, sessions, thread=None):
        """A chat folder in the old shape: context.md, sessions/, and maybe a thread link."""
        folder = self.repo / "workflows" / chat
        (folder / "sessions").mkdir(parents=True)
        head = f"# {chat}\n\n"
        if thread:
            head += f"**Thread:** [{thread}](../_threads/{thread}.md)\n\n"
        (folder / "context.md").write_text(head)
        for name, stamp, title in sessions:
            (folder / "sessions" / f"{stamp[:10]}-{name[:8]}.md").write_text(
                f"---\nagent: claude\nsession: {name}\ncwd: /Users/x\nbranch: \"-\"\n"
                f"chat: {chat}\nthread: {thread or '-'}\nstarted: {stamp}\nended: {stamp}\n"
                f"source: /gone/{name}.jsonl\n---\n\n# {title}\n\n## Summary\n\n"
                f"_Not summarised yet._\n\n## Transcript\n\n### you · 2026-10-18 10:00\n\n"
                f"> {title}\n")
        if thread:
            index = self.repo / "workflows" / "_threads" / f"{thread}.md"
            index.parent.mkdir(exist_ok=True)
            index.write_text(f"# {thread}\n\n- [{chat}](../{chat}/context.md) — x\n")
        return folder

    def test_a_multi_session_folder_explodes_into_one_folder_each(self):
        self.old_chat("billing-vendor-20261013", [
            ("aaaaaaaa-1111", "2026-10-13T10:00:00+07:00", "Jackson import missing"),
            ("bbbbbbbb-2222", "2026-10-18T10:00:00+07:00", "Webapp react MR 1357"),
        ], thread="PROJ-2041")
        plan = migrate.plan(self.repo)
        self.assertEqual(len(plan.sessions), 2)
        self.assertEqual(sorted(move.folder for move in plan.sessions),
                         ["20261013-100000-jackson-import-missing-aaaaaaaa",
                          "20261018-100000-webapp-react-mr-1357-bbbbbbbb"])
        migrate.apply(plan)
        self.assertEqual(self.folders(), ["20261013-100000-jackson-import-missing-aaaaaaaa",
                                          "20261018-100000-webapp-react-mr-1357-bbbbbbbb"])

    def test_the_old_scaffolding_goes(self):
        self.old_chat("a-chat-20261013", [
            ("aaaaaaaa-1111", "2026-10-13T10:00:00+07:00", "A question")], thread="PROJ-1")
        migrate.apply(migrate.plan(self.repo))
        self.assertFalse((self.repo / "workflows" / "a-chat-20261013").exists())
        self.assertFalse((self.repo / "workflows" / "_threads").exists())
        self.assertTrue(record.index_path().is_file())

    def test_a_chat_folder_that_never_held_a_session_still_goes(self):
        """An old `flo "..."` folder has a context.md and logs/ but no sessions/. Recognising old
        folders by those markers *after* deleting them left 6 empty shells behind in flo-work."""
        folder = self.repo / "workflows" / "a-change-20260824"
        (folder / "logs").mkdir(parents=True)
        (folder / "context.md").write_text("# a-change-20260824\n\n")
        (folder / "logs" / "20260824T104812Z.md").write_text("# flo change\n")
        plan = migrate.plan(self.repo)
        self.assertEqual(plan.sessions, [])
        self.assertIn(folder, plan.folders)
        migrate.apply(plan)
        self.assertFalse(folder.exists())

    def test_the_inbox_is_placed_like_anything_else(self):
        self.old_chat("_inbox", [
            ("aaaaaaaa-1111", "2026-10-13T10:00:00+07:00", "Something nobody routed")])
        migrate.apply(migrate.plan(self.repo))
        self.assertEqual(self.folders(), ["20261013-100000-something-nobody-routed-aaaaaaaa"])
        self.assertFalse((self.repo / "workflows" / "_inbox").exists())

    def test_the_routing_keys_are_stripped_and_redaction_reapplied(self):
        folder = self.old_chat("a-chat-20261013", [
            ("aaaaaaaa-1111", "2026-10-13T10:00:00+07:00", "A question")])
        leaky = folder / "sessions" / "2026-10-13-aaaaaaaa.md"
        leaky.write_text(leaky.read_text() + '\n> export TOKEN="ghp_' + "a" * 36 + '"\n')
        migrate.apply(migrate.plan(self.repo))
        text = self.only_session().read_text()
        self.assertNotIn("chat:", text.split("\n---\n")[0])
        self.assertNotIn("thread:", text.split("\n---\n")[0])
        self.assertNotIn("ghp_" + "a" * 36, text)
        self.assertIn("[REDACTED:github-token]", text)

    def test_a_session_that_was_only_a_ui_command_is_dropped(self):
        folder = self.repo / "workflows" / "_inbox"
        (folder / "sessions").mkdir(parents=True)
        (folder / "sessions" / "2026-11-08-a65d742e.md").write_text(
            "---\nagent: claude\nsession: a65d742e-1111\nstarted: 2026-11-08T10:00:00+07:00\n"
            "source: /gone/x.jsonl\n---\n\n# /clear\n\n## Summary\n\n_Not summarised yet._\n\n"
            "## Transcript\n\n### you · 2026-11-08 10:00\n\n> /clear\n")
        plan = migrate.plan(self.repo)
        self.assertEqual(plan.sessions, [])
        self.assertEqual([p.name for p in plan.noise], ["2026-11-08-a65d742e.md"])
        migrate.apply(plan)
        self.assertEqual(self.folders(), [])

    def test_a_ui_command_heading_is_replaced_by_the_first_real_prompt(self):
        folder = self.repo / "workflows" / "_inbox"
        (folder / "sessions").mkdir(parents=True)
        (folder / "sessions" / "2026-11-08-bbbbbbbb.md").write_text(
            "---\nagent: claude\nsession: bbbbbbbb-1111\nstarted: 2026-11-08T10:00:00+07:00\n"
            "source: /gone/x.jsonl\n---\n\n# /clear\n\n## Summary\n\n_Not summarised yet._\n\n"
            "## Transcript\n\n### you · 2026-11-08 10:00\n\n> /clear\n\n"
            "### you · 2026-11-08 10:01\n\n> the actual question here\n")
        migrate.apply(migrate.plan(self.repo))
        self.assertEqual(self.folders(), ["20261108-100000-the-actual-question-here-bbbbbbbb"])

    def test_a_dry_run_changes_nothing(self):
        self.old_chat("a-chat-20261013", [
            ("aaaaaaaa-1111", "2026-10-13T10:00:00+07:00", "A question")])
        plan = migrate.plan(self.repo)
        self.assertEqual(len(plan.sessions), 1)
        self.assertTrue((self.repo / "workflows" / "a-chat-20261013" / "context.md").exists())
        self.assertEqual(self.folders(), [])

    def test_it_is_one_commit(self):
        self.old_chat("a-chat-20261013", [
            ("aaaaaaaa-1111", "2026-10-13T10:00:00+07:00", "A question"),
            ("bbbbbbbb-2222", "2026-10-14T10:00:00+07:00", "Another question")])
        before = len(git(self.repo, "log", "--oneline").splitlines())
        migrate.apply(migrate.plan(self.repo))
        after = git(self.repo, "log", "--oneline").splitlines()
        self.assertEqual(len(after) - before, 1, after)
        self.assertIn("flo migrate", after[0])
        self.assertEqual(git(self.repo, "status", "--porcelain").strip(), "")

    def test_the_sync_state_is_repointed_so_nothing_is_recorded_twice(self):
        self.old_chat("a-chat-20261013", [
            ("aaaaaaaa-1111", "2026-10-13T10:00:00+07:00", "A question")])
        source = self.write_session("aaaaaaaa-1111", [
            transcript_line("user", "2026-10-13T03:00:00Z", "A question")])
        stat = source.stat()
        sync.save_state({str(source): {
            "file": "workflows/a-chat-20261013/sessions/2026-10-13-aaaaaaaa.md",
            "folder": None, "size": stat.st_size, "mtime": stat.st_mtime}})
        migrate.apply(migrate.plan(self.repo))
        entry = sync.load_state()[str(source)]
        self.assertEqual(entry["folder"], "20261013-100000-a-question-aaaaaaaa")
        self.assertFalse(sync.needs_migration(sync.load_state()))
        self.assertEqual(sync.sync(quiet=True), 0, "already recorded: nothing to do")
        self.assertEqual(len(self.folders()), 1)

    def test_an_already_flat_archive_is_a_no_op(self):
        self.write_session("aaaaaaaa-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", "a question")])
        sync.sync(quiet=True)
        plan = migrate.plan(self.repo)
        self.assertEqual((plan.sessions, plan.removals), ([], []))

    def test_two_transcripts_of_one_session_both_survive(self):
        self.old_chat("one-20261013", [
            ("aaaaaaaa-1111", "2026-10-13T10:00:00+07:00", "A question")])
        self.old_chat("two-20261013", [
            ("aaaaaaaa-1111", "2026-10-13T10:00:00+07:00", "A question")])
        plan = migrate.plan(self.repo)
        self.assertEqual(len(plan.sessions), 2)
        self.assertEqual(len({move.folder for move in plan.sessions}), 2,
                         "a collision must keep both rather than lose one")


# --- concurrency ------------------------------------------------------------------------------

class Concurrency(RepoTest):
    def test_parallel_writers_lose_nothing(self):
        workers = [multiprocessing.Process(target=touch_sessions, args=(self.repo, w, 6))
                   for w in range(4)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
            self.assertEqual(worker.exitcode, 0)
        record.forget()
        self.assertEqual(len(record.session_dirs()), 24)
        self.assertEqual(git(self.repo, "status", "--porcelain").strip(), "")
        self.assertEqual(git(self.repo, "log", "--oneline").count("worker"), 24)

    def test_commit_takes_only_its_own_paths(self):
        mine, theirs = self.repo / "mine.txt", self.repo / "theirs.txt"
        mine.write_text("a")
        theirs.write_text("b")
        git(self.repo, "add", "theirs.txt")
        with record.locked():
            record.commit([mine], "mine only")
        self.assertEqual(git(self.repo, "show", "--name-only", "--format=", "HEAD").split(),
                         ["mine.txt"])
        self.assertIn("A  theirs.txt", git(self.repo, "status", "--porcelain"))

    def test_a_second_holder_of_the_same_lock_is_refused(self):
        with record.locked("repo", wait=True):
            child = subprocess.run([sys.executable, "-c", (
                "import sys; sys.path.insert(0, %r)\n"
                "from flo import record\nrecord.set_root(%r, [%r])\n"
                "try:\n    with record.locked('repo', wait=False): print('got it')\n"
                "except BlockingIOError: print('refused')")
                % (str(Path(__file__).parent.parent), str(self.repo), str(self.repo))],
                capture_output=True, text=True)
        self.assertEqual(child.stdout.strip(), "refused")


# --- the other agents -------------------------------------------------------------------------

class Readers(AgentRoots):
    def test_claude_calls_and_results_share_the_tool_use_id(self):
        path = self.write_session("aaaaaaaa-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", "list it"),
            transcript_line("assistant", "2026-10-18T03:00:01Z", [
                {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}]),
            transcript_line("user", "2026-10-18T03:00:02Z", [
                {"type": "tool_result", "tool_use_id": "t1", "content": "README.md"}]),
        ])
        call, result = claude.read_session(path).turns[1:]
        self.assertEqual((call.role, call.text, call.arguments), ("call", "Bash", {"command": "ls"}))
        self.assertEqual((call.call_id, result.call_id), ("t1", "t1"))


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
                "<user_query>\nexplore the export routes\n</user_query>"}]}},
            {"role": "assistant", "message": {"content": [
                {"type": "text", "text": "Looking."},
                {"type": "tool_use", "name": "Shell", "input": {"command": "ls"}}]}},
            {"type": "turn_ended", "status": "success"}])
        session = cursor.read_session(path)
        self.assertEqual(session.prompts, ["explore the export routes"])
        self.assertEqual(session.started, "2026-10-18T01:05:00+07:00")
        self.assertEqual([t.role for t in session.turns], ["you", "agent", "call"])
        call = session.turns[2]
        self.assertEqual((call.text, call.call_id, call.arguments), ("Shell", "", {"command": "ls"}))

    def test_a_cursor_chat_gets_a_folder_like_any_other(self):
        self.write_chat("Users-x", "c2", [{"role": "user", "message": {"content": [{"type": "text",
            "text": "<user_query>why does the export fail</user_query>"}]}}])
        sync.sync(quiet=True)
        folder = self.only_folder()
        self.assertTrue(folder.name.endswith("-c2"), folder.name)
        self.assertIn("agent: cursor", (folder / record.SESSION_FILE).read_text())

    def test_flo_own_cursor_runs_are_skipped(self):
        self.write_chat("Users-x", "c3", [{"role": "user", "message": {"content": [{"type": "text",
            "text": f"<user_query>\n{sync.PROMPT_MARK}\ndo the thing</user_query>"}]}}])
        self.assertEqual(sync.sync(quiet=True), 0)

    def test_decode_workspace_rebuilds_dots_and_dashes(self):
        root = Path(tempfile.mkdtemp()).resolve()
        (root / "Users" / "alice.smith" / "Documents" / "billing-portal").mkdir(parents=True)
        decoded = cursor.decode_workspace("Users-alice-smith-Documents-billing-portal", str(root))
        self.assertEqual(decoded, str(root / "Users" / "alice.smith" / "Documents" / "billing-portal"))
        self.assertEqual(cursor.decode_workspace("no-such-path", str(root)), f"{root}no/such/path")


class Codex(AgentRoots):
    def test_reads_rollout_format_and_gets_its_own_folder(self):
        day = codex.SESSIONS / "2026" / "10" / "18"
        day.mkdir(parents=True)
        lines = [
            {"timestamp": "2026-10-18T03:00:00Z", "type": "session_meta", "payload": {
                "id": "0199-aaaa", "cwd": "/Users/x/repo", "git": {"branch": "a-branch"}}},
            {"timestamp": "2026-10-18T03:00:01Z", "type": "response_item", "payload": {
                "type": "message", "role": "user",
                "content": [{"type": "input_text",
                             "text": "<environment_context>x</environment_context>"}]}},
            {"timestamp": "2026-10-18T03:00:02Z", "type": "response_item", "payload": {
                "type": "message", "role": "user",
                "content": [{"type": "input_text", "text": "fix the retry"}]}},
            {"timestamp": "2026-10-18T03:00:03Z", "type": "response_item", "payload": {
                "type": "function_call", "name": "shell", "call_id": "c1",
                "arguments": "{\"command\": [\"ls\"]}"}},
            {"timestamp": "2026-10-18T03:00:04Z", "type": "response_item", "payload": {
                "type": "function_call_output", "call_id": "c1",
                "output": "{\"output\": \"README.md\"}"}},
            {"timestamp": "2026-10-18T03:00:05Z", "type": "response_item", "payload": {
                "type": "message", "role": "assistant",
                "content": [{"type": "output_text", "text": "done"}]}},
        ]
        (day / "rollout-2026-10-18T03-00-00-0199-aaaa.jsonl").write_text(
            "\n".join(json.dumps(line) for line in lines) + "\n")
        sync.sync(quiet=True)
        session = codex.read_session(next(day.glob("*.jsonl")))
        self.assertEqual((session.session_id, session.branch), ("0199-aaaa", "a-branch"))
        self.assertEqual([t.role for t in session.turns], ["you", "call", "result", "agent"])
        self.assertEqual(session.turns[2].text, "README.md")
        call, result = session.turns[1], session.turns[2]
        self.assertEqual((call.text, call.arguments), ("shell", {"command": ["ls"]}))
        self.assertEqual((call.call_id, result.call_id), ("c1", "c1"))
        self.assertEqual(self.only_folder().name, "20261018-100002-fix-the-retry-0199aaaa")

    def test_codex_is_capture_only(self):
        self.assertFalse(getattr(codex, "RUNNABLE", True))
        self.assertNotIn("codex", agents.runnable_names())


class Antigravity(AgentRoots):
    """Steps shaped like the ones `agy` 1.x wrote on 2026-11-18."""

    def write_conversation(self, conversation, steps, workspace="/Users/x/repo", parent=""):
        logs = antigravity.BRAIN / conversation / antigravity.TRANSCRIPT.parent
        logs.mkdir(parents=True)
        path = logs / antigravity.TRANSCRIPT.name
        path.write_text("\n".join(json.dumps(step) for step in steps) + "\n")
        with sqlite3.connect(antigravity.SUMMARIES) as db:
            db.execute("create table if not exists conversation_summaries (conversation_id text, "
                       "workspace_uris text, parent_conversation_id text)")
            db.execute("insert into conversation_summaries values (?, ?, ?)",
                       (conversation, json.dumps([f"file://{workspace}"]), parent))
        return path

    def test_reads_steps_and_takes_cwd_from_the_conversation_index(self):
        path = self.write_conversation("766ce72d-fa99", [
            {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-11-18T05:00:19Z",
             "content": "<USER_REQUEST>\nRead note.txt\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\n"
                        "The current local time is: 2026-11-18T12:00:19+07:00.\n</ADDITIONAL_METADATA>"},
            {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-11-18T05:00:19Z",
             "tool_calls": [{"name": "read_file", "args": {"Path": "/Users/x/repo/note.txt"}}]},
            {"step_index": 2, "type": "GENERIC", "created_at": "2026-11-18T05:00:25Z",
             "content": "Created At: 2026-11-18T12:00:25+07:00\nCompleted At: 2026-11-18T12:00:25+07:00\n"
                        "Showing lines 1-1 of 1\n1: hello"},
            {"step_index": 3, "type": "PLANNER_RESPONSE", "created_at": "2026-11-18T05:00:25Z",
             "content": "note.txt says hello"},
        ], workspace="/Users/x/my%20repo")
        session = antigravity.read_session(path)
        self.assertEqual((session.session_id, session.cwd), ("766ce72d-fa99", "/Users/x/my repo"))
        self.assertEqual([t.role for t in session.turns], ["you", "call", "result", "agent"])
        self.assertEqual(session.prompts, ["Read note.txt"])
        self.assertEqual(session.turns[2].text, "Showing lines 1-1 of 1\n1: hello")
        sync.sync(quiet=True)
        self.assertEqual(self.only_folder().name, "20261118-120019-read-note-txt-766ce72d")

    def test_results_pair_with_calls_by_position(self):
        """agy gives a call no id, but answers a response's calls with one GENERIC step each, in
        order. An ERROR_MESSAGE answers nothing: it is the harness talking."""
        path = self.write_conversation("766ce72d-fa99", [
            {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-11-18T05:00:19Z",
             "content": "<USER_REQUEST>look</USER_REQUEST>"},
            {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-11-18T05:00:19Z",
             "tool_calls": [{"name": "run_command", "args": {"CommandLine": "ls"}},
                            {"name": "run_command", "args": {"CommandLine": "pwd"}}]},
            {"step_index": 2, "type": "GENERIC", "created_at": "2026-11-18T05:00:20Z",
             "content": "README.md"},
            {"step_index": 3, "type": "GENERIC", "created_at": "2026-11-18T05:00:21Z",
             "content": "/Users/x"},
            {"step_index": 4, "type": "ERROR_MESSAGE", "created_at": "2026-11-18T05:00:22Z",
             "content": "Error: The stream was interrupted."},
        ])
        turns = antigravity.read_session(path).turns
        self.assertEqual([t.role for t in turns], ["you", "call", "call", "result", "result", "error"])
        first, second = turns[1].call_id, turns[2].call_id
        self.assertTrue(first and second and first != second)
        self.assertEqual([t.call_id for t in turns[3:]], [first, second, ""])
        self.assertEqual(turns[1].arguments, {"CommandLine": "ls"})

    def test_a_subagent_conversation_is_not_recorded_on_its_own(self):
        prompt = {"type": "USER_INPUT", "created_at": "2026-11-18T05:00:19Z",
                  "content": "<USER_REQUEST>do it</USER_REQUEST>"}
        self.write_conversation("aaaaaaaa-main", [prompt])
        self.write_conversation("bbbbbbbb-child", [prompt], parent="aaaaaaaa-main")
        self.assertEqual([p.parents[2].name for p in antigravity.transcript_paths()], ["aaaaaaaa-main"])

    def test_hook_names_its_transcript_by_transcript_path(self):
        path = self.write_conversation("766ce72d-fa99", [])
        self.assertEqual(sync.hook_transcripts({"transcriptPath": str(path)}), [path])

    def test_antigravity_is_capture_only(self):
        self.assertNotIn("antigravity", agents.runnable_names())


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


class Cli(AgentRoots):
    def test_help_everywhere(self):
        for args in ([], ["help"], ["--help"], ["brief", "--help"], ["sync", "-h"],
                     ["config", "--help"], ["migrate", "--help"], ["redact", "--help"]):
            out, _, code = run_cli(*args)
            self.assertEqual(code, 0, args)
            self.assertIn("usage:" if args and args[0] != "help" else "flo", out, args)

    def test_every_command_in_the_help_exists(self):
        named = set(re.findall(r"^  flo (\w+)", cli.HELP["flo"], re.M))
        self.assertEqual(named - {"help"}, set(cli.COMMANDS))

    def test_the_gone_commands_say_what_replaced_them(self):
        for name in ("new", "thread", "related", "clip", "ask", "do"):
            _, err, code = run_cli(name)
            self.assertEqual(code, 1, name)
            self.assertIn("is gone", err)

    def test_an_unknown_command_suggests_a_search(self):
        _, err, code = run_cli("billing-portal")
        self.assertEqual(code, 1)
        self.assertIn("flo brief billing-portal", err)

    def test_brief_with_nothing_recorded_does_not_fail(self):
        out, _, code = run_cli("brief")
        self.assertEqual(code, 0)
        self.assertIn("nothing recorded", out)

    def test_brief_hook_prints_nothing(self):
        """BRAIN.md tells the agent to run `flo brief <term>`; the hook fired for 11 of 433
        sessions, and in a flat archive its condition would never hold at all."""
        self.write_session("aaaaaaaa-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", "a question")])
        sync.sync(quiet=True)
        out, err, code = run_cli("brief", "--hook")
        self.assertEqual((out, err, code), ("", "", 0))

    def test_brief_takes_a_days_window(self):
        self.write_session("aaaaaaaa-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", "an old question")])
        sync.sync(quiet=True)
        self.assertIn("an old question", run_cli("brief", "--days", "3650")[0])
        self.assertIn("nothing recorded", run_cli("brief", "--days", "1")[0])
        _, err, code = run_cli("brief", "--days", "soon")
        self.assertEqual(code, 1)
        self.assertIn("needs a number", err)

    def test_unknown_flags_are_refused(self):
        _, err, code = run_cli("brief", "--nope")
        self.assertEqual(code, 1)
        self.assertIn("unknown option", err)

    def test_redact_check_reports_without_rewriting(self):
        self.write_session("aaaaaaaa-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", "a question")])
        sync.sync(quiet=True)
        out, _, code = run_cli("redact", "--check")
        self.assertEqual(code, 0)
        self.assertIn("0 finding(s)", out)
        path = self.only_session()
        before = path.read_text()
        path.write_text(before + '\npassword = "dS9wD1kPs4v"\n')
        out, _, code = run_cli("redact", "--check")
        self.assertEqual(code, 1, "a finding has to be a non-zero exit so a script can gate on it")
        self.assertIn("secret", out)
        self.assertIn('password = "dS9wD1kPs4v"', path.read_text(), "--check changes nothing")

    def test_redact_needs_the_check_flag(self):
        _, err, code = run_cli("redact")
        self.assertEqual(code, 1)
        self.assertIn("runs inside flo sync", err)

    def test_migrate_on_a_flat_archive_says_there_is_nothing_to_do(self):
        out, _, code = run_cli("migrate")
        self.assertEqual(code, 0)
        self.assertIn("already one folder per session", out)


class Configuration(RepoTest):
    def tearDown(self):
        for name in config.ENVIRONMENT.values():
            os.environ.pop(name, None)
        super().tearDown()

    def test_precedence_env_file_default(self):
        self.assertEqual(config.get("summary_model"), "haiku")
        (self.repo / "config.toml").write_text('summary_model = "sonnet"\n')
        self.assertEqual(config.get("summary_model"), "sonnet")
        (self.repo / "config.local.toml").write_text('summary_model = "opus"\n')
        self.assertEqual(config.get("summary_model"), "opus")
        os.environ["FLO_SUMMARY_MODEL"] = "haiku"
        self.assertEqual(config.lookup("summary_model"), ("haiku", "FLO_SUMMARY_MODEL"))

    def test_config_shows_every_key_with_its_source(self):
        out, _, code = run_cli("config")
        self.assertEqual(code, 0)
        for key in config.ALL_KEYS:
            self.assertIn(f"{key} = ", out)
        self.assertIn("read = ", out)
        self.assertIn("write = ", out)

    def test_home_is_the_code_clone_and_read_only(self):
        out, _, code = run_cli("config", "home")
        self.assertEqual((code, out.strip()), (0, str(record.ROOT)))
        self.assertIn(f"home = {record.ROOT}", run_cli("config")[0])
        _, err, code = run_cli("config", "home", "/elsewhere")
        self.assertNotEqual(code, 0)
        self.assertIn("read-only", run_cli("help", "config")[0])

    def test_read_and_write_are_machine_local_and_never_committed(self):
        other = make_repo()
        run_cli("config", "write", str(other))
        self.assertIn(f'write = "{other}"', (self.repo / "config.local.toml").read_text())
        self.assertEqual(git(self.repo, "status", "--porcelain").strip(), "",
                         "config.local.toml is gitignored, so nothing should be dirty")
        self.assertNotIn("config.local", git(self.repo, "log", "--name-only", "--format="))

    def test_read_takes_several_roots(self):
        a, b = make_repo(), make_repo()
        run_cli("config", "read", f"{a}{os.pathsep}{b}")
        text = (self.repo / "config.local.toml").read_text()
        self.assertIn(f'read = ["{a}", "{b}"]', text)

    def test_writing_a_local_key_drops_the_legacy_data_key(self):
        """Leaving it would mean the file said two different things about where workflows/ live."""
        other = make_repo()
        (self.repo / "config.local.toml").write_text(f'data = "{self.repo}"\n')
        run_cli("config", "write", str(other))
        text = (self.repo / "config.local.toml").read_text()
        self.assertNotIn("data =", text)
        self.assertIn("write =", text)

    def test_two_write_roots_are_refused_at_the_command_line(self):
        a, b = make_repo(), make_repo()
        _, err, code = run_cli("config", "write", f"{a}{os.pathsep}{b}")
        self.assertEqual(code, 1)
        self.assertIn("write takes one path", err)

    def test_a_bad_path_is_refused(self):
        _, err, code = run_cli("config", "write", "/nope/not/here")
        self.assertEqual(code, 1)
        self.assertIn("no such directory", err)

    def test_committed_and_local_settings_coexist(self):
        other = make_repo()
        run_cli("config", "summary_model", "sonnet")
        run_cli("config", "write", str(other))
        self.assertIn("summary_model", (self.repo / "config.toml").read_text())
        self.assertIn("write", (self.repo / "config.local.toml").read_text())
        self.assertNotIn("write", (self.repo / "config.toml").read_text())

    def test_an_unknown_key_is_refused(self):
        _, err, code = run_cli("config", "nonsense", "x")
        self.assertEqual(code, 1)
        self.assertIn("keys:", err)

    def test_a_configuration_error_stops_before_any_command_runs(self):
        record.ROOT_ERROR = "write takes one path, got 2."
        _, err, code = run_cli("brief")
        self.assertEqual(code, 1)
        self.assertIn("write takes one path", err)


# --- redaction --------------------------------------------------------------------------------

class Redaction(unittest.TestCase):
    """What must disappear, and — just as important — what must survive."""

    def assertScrubbed(self, text, keep=()):
        out = redact.scrub(text)
        self.assertIn("[REDACTED:", out, f"not redacted: {text!r}")
        for fragment in keep:
            self.assertIn(fragment, out)
        return out

    def assertKept(self, text):
        self.assertEqual(redact.scrub(text), text, f"wrongly redacted: {text!r}")

    def test_provider_tokens_go(self):
        for secret in ("ghp_" + "a" * 36, "glpat-" + "x" * 20, "sk-ant-" + "y" * 24,
                       "AKIAIOSFODNN7EXAMPLE", "xoxb-123456789012-abcdefghij",
                       "AIza" + "B" * 35,
                       "glsa_" + "z" * 24):
            self.assertScrubbed(f"token is {secret} here")

    def test_more_provider_formats_go(self):
        # Same-shape invented values, one per format.
        for secret in ("sk-proj-" + "Ab1_Cd2-" * 8, "sk-svcacct-" + "Ab1_Cd2-" * 8,
                       "sk_live_" + "51HabcDEF" * 4, "rk_test_" + "51HabcDEF" * 4,
                       "whsec_" + "abcDEF123" * 4, "hf_" + "aBcDeFgHiJ" * 4,
                       "SG." + "aBcDeFgHiJkLmNoPqRsTuV" + "." + "aBcDeFgHiJkLmNoPqRsTuVwXyZ0123456789",
                       "shpat_" + "0123456789abcdef" * 2, "pypi-AgEIcHlwaS5vcmc" + "aBcDeF12_-" * 6,
                       "dop_v1_" + "0123456789abcdef" * 4, "dapi" + "0123456789abcdef" * 2,
                       "lin_api_" + "aBcDeFgHiJ" * 4, "GOCSPX-" + "aB3_dE6-gH9" * 3,
                       "ya29." + "a0AfB_byC" * 5,
                       "https://hooks.slack.com/services/T01ABCDEF/B02GHIJKL/aBcDeFgHiJkLmNoPqRsTuVwX",
                       "https://discord.com/api/webhooks/1234567890/" + "aBcDeFgHiJ" * 3):
            out = self.assertScrubbed(f"value {secret} end")
            self.assertNotIn(secret, out)

    def test_json_keys_are_quoted_and_still_count(self):
        self.assertScrubbed('{"password": "hunter2xyz9"}', keep=['"password"'])
        self.assertScrubbed('{"api_key":"9f8e7d6c5b4a39281706"}')
        self.assertScrubbed("{'client_secret': 'F1qHbiYmfhH1NLwy'}")

    def test_service_account_key_inside_a_json_string(self):
        line = ('"private_key": "-----BEGIN PRIVATE KEY-----\\nMIIEvQIBADANBg'
                + "kqhkiG9w0BAQEF" * 8 + '\\n-----END PRIVATE KEY-----\\n",')
        self.assertNotIn("kqhkiG9w0BAQEF", redact.scrub(line))

    def test_any_private_key_label(self):
        self.assertScrubbed("-----BEGIN ENCRYPTED PRIVATE KEY-----\n" + "MIIEvQIBADANBg" * 10
                            + "\n-----END ENCRYPTED PRIVATE KEY-----")

    def test_aws_credentials_file(self):
        out = redact.scrub("[default]\naws_access_key_id = AKIAIOSFODNN7EXAMPLE\n"
                           "aws_secret_access_key = qFtcdRTpiMWJH/U0LITCH/vSbXjpOPVf98Mk7H\n"
                           "region = us-east-1\n")
        self.assertNotIn("wJalrXUtnFEMI", out)
        self.assertIn("region = us-east-1", out)

    def test_azure_connection_string_keeps_its_shape(self):
        out = self.assertScrubbed("DefaultEndpointsProtocol=https;AccountName=acct;AccountKey="
                                  + "aBcD1234+/" * 8 + "==;EndpointSuffix=core.windows.net",
                                  keep=["AccountName=acct", "EndpointSuffix="])
        self.assertNotIn("aBcD1234", out)

    def test_spaced_assignment_in_code_survives(self):
        for code in ("password = getPassword2()",
                     "token = self.token2_value_long",
                     'secret_key = os.environ["X"]',
                     "secret_key = some_function_name_here",
                     "auth_token = 12",
                     "max_tokens = 4096",
                     "risk-assessment-for-the-quarterly-report-2026-q3"):
            self.assertKept(code)

    def test_authorization_headers_keep_their_scheme(self):
        out = self.assertScrubbed("Authorization: Basic c3ZjX3J1bm5lcjpzb3h3eXhldmVwbA==",
                                  keep=["Authorization:", "Basic"])
        self.assertNotIn("c3ZjX3J1bm5lcjp", out)
        self.assertScrubbed("--header 'Authorization: Bearer abcdefghij0123456789KLMNOP'",
                            keep=["Bearer"])

    def test_jwt_and_totp_and_url_password(self):
        self.assertScrubbed("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ0ZXN0LXVzZXIifQ.ZmFrZS1zaWduYXR1cmU")
        self.assertScrubbed("otpauth://totp/Acme:a%40b?secret=CPKD2B73JJQJBQIKRWZNLZ6MU6TZRZBW"
                            "&issuer=Acme", keep=["otpauth://", "issuer=Acme"])
        self.assertScrubbed("amqp://guest:s3kr3tvalue@broker:5672", keep=["amqp://", "@broker"])

    def test_private_key_block_needs_real_material(self):
        self.assertScrubbed("-----BEGIN PRIVATE KEY-----\n" + "MIIEvQIBADANBg" * 10
                            + "\n-----END PRIVATE KEY-----")
        # Java that only names the markers in order to strip them is code, not a key.
        self.assertKept('privatePem.replace("-----BEGIN PRIVATE KEY-----", "")\n'
                        '          .replace("-----END PRIVATE KEY-----", "");')

    def test_quoted_literals_go_but_references_survive(self):
        self.assertScrubbed('password = "iGOuSB5Z2a"')
        self.assertScrubbed("client_secret: 'F1qHbiYmfhH1NLwyzbdnaAmse7f'")
        self.assertScrubbed("DB_PASSWORD=tgahsv2gcmtmo6")
        for code in ('password = System.getenv("DB_PASS")',
                     "api_key: client.api_key",
                     "apiKey = useQuery(options)",
                     "password = Rails.configuration.x.export_api",
                     "api_key: PropTypes.string"):
            self.assertKept(code)

    def test_placeholders_survive(self):
        for placeholder in ("--password=$DOCKER_PASS",
                            "token = '{{ vault_token }}'",
                            'api_key = "your-api-key-here"',
                            "password=placeholder",
                            "glsa_your_new_token_here",
                            # Spring interpolation, with and without a default — these are the
                            # single most common thing in the config files transcripts quote.
                            "client.billing-portal.password=${BILLING_PORTAL_PASSWORD:}",
                            "password=${REDIS_PASSWORD:-}",
                            'apiKey = "fake-server-key"',
                            "export-service.auth-token=sample-auth-token"):
            self.assertKept(placeholder)

    def test_real_looking_values_still_go(self):
        self.assertScrubbed("VENDOR_API_KEY=64f8ccff718d83a46fe299647d4fd66f")
        self.assertScrubbed("password: 'Password@123'")

    def test_any_identifier_ending_in_a_secret_word_counts(self):
        # Found the hard way: the first pass listed spellings by hand and so walked straight past
        # `gauth_key` and `svc_token` sitting unquoted in YAML.
        self.assertScrubbed("  gauth_key: uxtyiilmk9eo9ko6")
        self.assertScrubbed("  svc_token: TOKEN-a5954087-b3aa-b486-2a12-12378829d214")
        self.assertScrubbed("service_key: 64f8ccff718d83a46fe299647d4fd66f")
        # …without the bare-word `key` branch eating ordinary nouns.
        self.assertKept("monkey: something_long_here")

    def test_secret_word_anywhere_in_the_identifier(self):
        self.assertScrubbed("SVC_TOKEN_DEV=TOKEN-a5954087-b3aa-b486-2a12-12378829d214")

    def test_denylist_catches_values_no_pattern_can_see(self):
        # The case that forced this: a chat *about* a leak quotes the credential as bare prose, so
        # nothing in the surrounding text marks it as a secret.
        folder = Path(tempfile.mkdtemp())
        listing = folder / "literals.txt"
        listing.write_text("# a comment\nD62CjIVnrRHcES8nAD0V\n\nCPKD2B73JJQJBQIKRWZNLZ6MU6TZRZBW\n")
        denylist = redact.literals(listing)
        self.assertEqual(len(denylist), 2)
        out = redact.scrub("3. `Acme:D62CjIVnrRHcES8nAD0V` — basic auth, staging",
                           denylist=denylist)
        self.assertNotIn("D62CjIVnrRHcES8nAD0V", out)
        self.assertIn("[REDACTED:known]", out)
        self.assertEqual(redact.scrub(out, denylist=denylist), out)

    def test_missing_denylist_is_not_an_error(self):
        self.assertEqual(redact.literals(Path("/nonexistent/literals.txt")), ())

    def test_code_references_on_the_right_hand_side_survive(self):
        for code in ("api_key: client.api_key",
                     "api_key: @current_user&.api_key",
                     "api_key: PropTypes.string",
                     "password = Rails.configuration.x.export_api",
                     "secret = process.env"):
            self.assertKept(code)

    def test_scrub_is_idempotent(self):
        once = redact.scrub('password = "iGOuSB5Z2a"\nAuthorization: Bearer ' + "a" * 32)
        self.assertEqual(redact.scrub(once), once)

    def test_findings_reports_line_numbers_without_rewriting(self):
        # Empty denylist, so the result does not depend on what this machine has collected.
        text = "clean line\n" * 4 + 'password = "dS9wD1kPs4v"\n'
        self.assertEqual([kind for kind, _ in redact.findings(text, denylist=())], ["secret"])
        self.assertEqual([line for _, line in redact.findings(text, denylist=())], [5])

    def test_render_scrubs_and_keeps_the_turn_index_honest(self):
        session = agents.Session(
            agent="claude", session_id="s1", source=Path("/tmp/s1.jsonl"), cwd="/tmp",
            turns=[agents.Turn(role="you", timestamp="2026-11-08T10:00:00+07:00",
                               text='export TOKEN="ghp_' + "a" * 36 + '"')])
        out = sync.render(session, "A summary.")
        self.assertNotIn("ghp_" + "a" * 36, out)
        self.assertIn("[REDACTED:github-token]", out)
        for first, last in re.findall(r"^\| (\d+)–(\d+) \|", out, re.M):
            self.assertLessEqual(int(last), len(out.split("\n")))

    def test_a_title_is_scrubbed_because_it_becomes_a_folder_name(self):
        """session_title() falls back to the first prompt, which is raw text off a terminal."""
        session = agents.Session(
            agent="claude", session_id="aaaaaaaa-1111", source=Path("/tmp/s.jsonl"),
            turns=[agents.Turn(role="you", timestamp="2026-11-08T10:00:00+07:00",
                               text='export GITHUB_TOKEN="ghp_' + "a" * 36 + '"')])
        title = sync.session_title(session)
        self.assertNotIn("ghp_" + "a" * 36, title)
        name = record.folder_name(title, sync.local_time(session.started), session.session_id)
        self.assertNotIn("ghp_" + "a" * 36, name)


if __name__ == "__main__":
    unittest.main()
