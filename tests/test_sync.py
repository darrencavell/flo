"""Capture and summaries: what sync records, skips, and summarises."""
import contextlib
import io
import json
import os
import re
import unittest
from unittest import mock

from helpers import (AgentRoots, command_prompt, git, make_repo, mocked_clock,  # noqa: E402
                     mocked_model, transcript_line)
from flo import agents, record, render, summary, sync  # noqa: E402
from flo.agents import claude, codex, cursor  # noqa: E402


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

    def test_no_git_identity_saves_the_session_and_explains_instead_of_crashing(self):
        """A fresh machine with no user.name: the Stop hook must not end in a traceback."""
        git(self.repo, "config", "--unset", "user.name")
        git(self.repo, "config", "--unset", "user.email")
        git(self.repo, "config", "user.useConfigOnly", "true")   # never guess one from the host
        self.write_session("cccccccc-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", "a question")])
        clean = {k: v for k, v in os.environ.items()
                 if not k.startswith(("GIT_AUTHOR", "GIT_COMMITTER")) and k != "EMAIL"}
        clean.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        err = io.StringIO()
        with mock.patch.dict(os.environ, clean, clear=True), contextlib.redirect_stderr(err):
            self.assertEqual(sync.sync(quiet=True), 1)
        self.assertTrue(self.only_session().is_file(), "the session is on disk")
        self.assertIn("git has no name or email", err.getvalue())
        self.assertIn("git config --global user.name", err.getvalue())
        self.assertIn("init", git(self.repo, "log", "--format=%s", "-1"), "and nothing committed")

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


# --- summaries --------------------------------------------------------------------------------

class Summaries(AgentRoots):
    def setUp(self):
        super().setUp()
        self.write_session("aaaaaaaa-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", "why does the POST return 409?")])
        sync.sync(quiet=True)
        self.answer = "It was a header mismatch.\n\n**Decisions**\n\n- pass it through\n\nTITLE: Header mismatch on POST"

    def test_the_summary_prompt_asks_for_a_short_title(self):
        self.assertIn("at most 7 words", summary.SUMMARY_PROMPT.format(
            mark="", words=summary.TITLE_WORDS, transcript=""))

    def test_split_trailer(self):
        body, title = summary.split_trailer(self.answer, "TITLE", None)
        self.assertEqual(title, "Header mismatch on POST")
        self.assertNotIn("TITLE:", body)
        self.assertEqual(summary.split_trailer("no trailer here", "TITLE", "fallback"),
                         ("no trailer here", "fallback"))

    def test_a_summary_lands_in_the_file_and_the_index_but_not_the_folder_name(self):
        before = self.only_folder().name
        with mocked_model(self.answer):
            with mocked_clock(summary.IDLE_BEFORE_SUMMARY + 60):
                self.assertEqual(summary.summarise(quiet=True), 1)
        text = self.only_session().read_text()
        self.assertIn("It was a header mismatch.", text)
        self.assertIn("# Header mismatch on POST", text)
        self.assertEqual(self.only_folder().name, before,
                         "a folder that renamed itself would break every path already written down")
        self.assertIn("Header mismatch on POST", record.index_path().read_text())

    def test_a_summary_survives_a_rerender(self):
        with mocked_model(self.answer):
            with mocked_clock(summary.IDLE_BEFORE_SUMMARY + 60):
                summary.summarise(quiet=True)
        path = self.only_session()
        path.write_text(path.read_text().replace("## Transcript", "## Transcript\n\nextra"))
        sync.sync(quiet=True)
        self.assertIn("It was a header mismatch.", self.only_session().read_text())

    def test_replace_summary_leaves_the_turns_alone(self):
        """Used when the source transcript is gone, so re-rendering is impossible."""
        text = self.only_session().read_text()
        out = render.replace_summary(text, "A new summary.", "A new title")
        self.assertIn("# A new title", out)
        self.assertIn("A new summary.", out)
        self.assertIn("### you · 2026-10-18 10:00", out)
        self.assertEqual(out.count("## Summary"), 1)

    def test_a_longer_summary_keeps_every_turn_range_on_its_heading(self):
        out = render.replace_summary(self.only_session().read_text(),
                                   "Line one.\n\n**Decisions**\n- a\n- b", "A new title")
        lines = out.split("\n")
        for _, start, _ in render.turn_ranges(lines):
            self.assertTrue(lines[start - 1].startswith("### "), lines[start - 1])
        rows = re.findall(r"^\| (\d+)–\d+ \| (.*?) \|$", out, re.M)
        self.assertEqual([lines[int(start) - 1] for start, _ in rows],
                         [f"### {label}" for _, label in rows])

    def test_an_unsummarised_session_waits_rather_than_being_called_twice(self):
        with mocked_model(None):
            with mocked_clock(summary.IDLE_BEFORE_SUMMARY + 60):
                self.assertEqual(summary.summarise(quiet=True), 0)
                self.assertEqual(summary.summarise(quiet=True), 0)
                self.assertEqual(summary.summarise(quiet=True), 0)
                # Three failures is the cap; the fourth makes no call at all.
                self.assertEqual(summary.summarise(quiet=True), 0)
        tries = next(iter(sync.load_state().values())).get("summary_tries")
        self.assertEqual(tries, summary.MAX_TRIES)

    def test_a_fresh_session_is_left_to_settle(self):
        with mocked_model(self.answer):
            self.assertEqual(summary.summarise(quiet=True), 0)


if __name__ == "__main__":
    unittest.main()
