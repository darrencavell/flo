"""What the archive is: folder names, roots, the index, the brief, and the lock."""
import contextlib
import io
import multiprocessing
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import (make_repo, git, touch_sessions, transcript_line, configured, RepoTest, AgentRoots)  # noqa: E402
from flo import record, render, sync  # noqa: E402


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
                                  render.local_time("2026-11-09T10:00:00+07:00"), "a3f9c1b2-dead")
        self.assertEqual(name, "20261109-100000-redaction-and-flat-folders-a3f9c1b2")
        found = record.FOLDER.match(name)
        self.assertEqual((found.group(1), found.group(2), found.group(3), found.group(4)),
                         ("20261109", "100000", "redaction-and-flat-folders", "a3f9c1b2"))

    def test_a_folder_minted_before_the_time_was_added_still_parses(self):
        found = record.FOLDER.match("20261109-redaction-and-flat-folders-a3f9c1b2")
        self.assertEqual((found.group(1), found.group(2), found.group(3), found.group(4)),
                         ("20261109", None, "redaction-and-flat-folders", "a3f9c1b2"))

    def test_an_untitled_session_still_gets_a_name(self):
        name = record.folder_name("", render.local_time("2026-11-09T10:00:00+07:00"), "abcdefgh")
        self.assertEqual(name, "20261109-100000-session-abcdefgh")

    def test_folders_sort_chronologically(self):
        """Date-first is the point of the rename: `ls` is a timeline."""
        when = render.local_time("2026-11-09T10:00:00+07:00")
        names = [record.folder_name("b topic", when, "11111111"),
                 record.folder_name("a topic", render.local_time("2026-12-01T10:00:00+07:00"),
                                    "22222222")]
        self.assertEqual(sorted(names)[-1][:8], "20261201")

    def test_folders_on_one_day_sort_by_start_time(self):
        late = record.folder_name("a topic", render.local_time("2026-11-09T21:05:09+07:00"), "11111111")
        early = record.folder_name("z topic", render.local_time("2026-11-09T08:30:00+07:00"), "22222222")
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
        self.enterContext(record.using(self.code, [self.mine, self.theirs]))

    def tearDown(self):
        os.chdir(self.cwd)
        os.environ.pop("FLO_DATA", None)

    def test_writes_go_to_the_write_root(self):
        record.ensure_session_dir("20261108-fresh-aaaaaaaa")
        self.assertTrue((self.mine / "workflows" / "20261108-fresh-aaaaaaaa").is_dir())
        self.assertEqual(record.roots.state, self.mine / ".flo")
        self.assertEqual(sync.state_path().parent, self.mine / ".flo")

    def test_write_need_not_be_listed_in_read(self):
        """`write` is always readable: listing it is optional, never required."""
        record.set_root(self.code, [self.theirs], write=self.mine)
        self.assertEqual(record.roots.write, self.mine)
        self.assertEqual(record.roots.read, (self.mine, self.theirs))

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
        self.assertEqual(configured(self.code), ([self.mine, self.theirs], self.mine))

    def test_write_is_prepended_to_read_when_omitted(self):
        (self.code / "config.local.toml").write_text(
            f'read = ["{self.theirs}"]\nwrite = "{self.mine}"\n')
        self.assertEqual(configured(self.code), ([self.mine, self.theirs], self.mine))

    def test_two_write_roots_are_a_configuration_error(self):
        """Two would either duplicate every session or silently drop half of them."""
        (self.code / "config.local.toml").write_text(
            f'read = ["{self.mine}"]\nwrite = ["{self.mine}", "{self.theirs}"]\n')
        self.assertIn("write takes one path", record.Roots.configured(self.code).error)

    def test_the_old_data_key_still_means_what_it_meant(self):
        (self.code / "config.local.toml").write_text(
            f'data = "{self.mine}{os.pathsep}{self.theirs}"\n')
        self.assertEqual(configured(self.code), ([self.mine, self.theirs], self.mine))

    def test_flo_data_wins_over_the_config_file(self):
        (self.code / "config.local.toml").write_text(f'write = "{self.theirs}"\n')
        self.assertEqual(configured(self.code), ([self.theirs], self.theirs))
        os.environ["FLO_DATA"] = f"{self.mine}{os.pathsep}{self.theirs}"
        self.assertEqual(configured(self.code), ([self.mine, self.theirs], self.mine))

    def test_nothing_configured_keeps_everything_in_the_code_repo(self):
        self.assertEqual(configured(self.code), ([self.code], self.code))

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


# --- the one-time conversion ------------------------------------------------------------------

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


if __name__ == "__main__":
    unittest.main()
