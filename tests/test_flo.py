"""Tests for flo's deterministic parts. No `claude -p` calls: those cost real money and are
exercised by hand. Run: python3 -m unittest discover -s tests
"""
import contextlib
import io
import json
import multiprocessing
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from flo import agents, cli, config, record, runner, sync, terminal  # noqa: E402
from flo.agents import claude, codex, cursor  # noqa: E402


def make_repo():
    folder = Path(tempfile.mkdtemp()).resolve()
    subprocess.run(["git", "init", "-q", str(folder)], check=True)
    subprocess.run(["git", "-C", str(folder), "config", "user.email", "test@test"], check=True)
    subprocess.run(["git", "-C", str(folder), "config", "user.name", "test"], check=True)
    subprocess.run(["git", "-C", str(folder), "commit", "-q", "--allow-empty", "-m", "init"], check=True)
    (folder / "workflows").mkdir()
    (folder / "repos").mkdir()
    return folder


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True).stdout


def write_entries(root, worker, count):
    """Runs in a child process: append `count` entries to one shared context.md."""
    record.set_root(root)
    context = record.ticket_dir("DEMO-1") / "context.md"
    for i in range(count):
        record.write_entry(context, f"10:00 AM · ask · worker {worker} entry {i}", "body",
                           f"worker {worker} entry {i}")


class RepoTest(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        record.set_root(self.repo)
        self.cwd = os.getcwd()

    def tearDown(self):
        os.chdir(self.cwd)


class EntryFormat(unittest.TestCase):
    def test_newest_first_at_both_levels(self):
        text = "# DEMO-1\n\n"
        text = record.add_entry(text, "2026-08-27", "10:10 AM · ask · older day", "first")
        text = record.add_entry(text, "2026-08-28", "09:00 AM · ask · newer day", "second")
        text = record.add_entry(text, "2026-08-28", "11:00 AM · ask · newest", "third")
        self.assertLess(text.index("## 2026-08-28"), text.index("## 2026-08-27"))
        self.assertLess(text.index("newest"), text.index("newer day"))
        self.assertTrue(text.startswith("# DEMO-1"))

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


class Tickets(RepoTest):
    def test_known_prefixes_avoid_false_tickets(self):
        record.ensure_ticket("PROJ-1")
        self.assertEqual(record.ticket_ids_in("see PROJ-42 and UTF-8 and SHA-256"), ["PROJ-42"])

    def test_env_adds_prefixes(self):
        os.environ["FLO_TICKET_PREFIXES"] = "OPS"
        try:
            self.assertEqual(record.ticket_ids_in("OPS-7 is down"), ["OPS-7"])
        finally:
            del os.environ["FLO_TICKET_PREFIXES"]

    def test_ticket_from_cwd_and_branch(self):
        folder, created = record.ensure_ticket("DEMO-1", "fix the thing")
        self.assertTrue(created)
        (folder / "logs").mkdir(exist_ok=True)
        self.assertEqual(record.ticket_from_cwd(folder / "logs"), "DEMO-1")
        self.assertEqual(record.ticket_from_branch("PROJ-1234-sticky-balance"), "PROJ-1234")
        self.assertIsNone(record.ticket_from_branch("master"))

    def test_brief_tells_the_agent_not_to_read_everything(self):
        record.ensure_ticket("DEMO-1", "fix the thing")
        text = record.brief("DEMO-1")
        self.assertIn("fix the thing", text)
        self.assertIn("Never read context.md or sessions/ in full", text)


class Concurrency(RepoTest):
    def test_parallel_writers_lose_nothing(self):
        record.ensure_ticket("DEMO-1")
        record.commit([record.ticket_dir("DEMO-1") / "context.md"], "scaffold")
        workers = [multiprocessing.Process(target=write_entries, args=(self.repo, w, 8)) for w in range(4)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
            self.assertEqual(worker.exitcode, 0)
        text = (record.ticket_dir("DEMO-1") / "context.md").read_text()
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
        record.ensure_ticket("PROJ-1")

    def tearDown(self):
        claude.PROJECTS, cursor.PROJECTS, codex.SESSIONS = self.saved_roots
        super().tearDown()

    def write_session(self, name, lines):
        path = self.projects / "-Users-x" / f"{name}.jsonl"
        path.write_text("\n".join(lines) + "\n")
        return path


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
        files = list((record.ticket_dir("PROJ-9") / "sessions").glob("*.md"))
        self.assertEqual(len(files), 1)
        text = files[0].read_text()
        self.assertIn("> why does PROJ-9 return 409?", text)
        self.assertNotIn("noise", text)
        self.assertIn("````\n```\nout\n````", text)
        self.assertIn("ticket: PROJ-9", text)
        context = (record.ticket_dir("PROJ-9") / "context.md").read_text()
        self.assertIn("· session · 409 on invoice export POST", context)
        self.assertIn(str(files[0].relative_to(self.repo)), context)
        self.assertEqual(git(self.repo, "status", "--porcelain", "workflows/PROJ-9").strip(), "")
        self.assertEqual(sync.sync(quiet=True), 0, "an unchanged transcript is skipped")

    def test_unroutable_session_waits_in_the_inbox(self):
        self.write_session("bbbbbbbb-2222", [
            transcript_line("user", "2026-10-18T05:00:00Z", "adjust my dotfiles, UTF-8 please")])
        sync.sync(quiet=True)
        inbox = list((record.ticket_dir(sync.INBOX) / "sessions").glob("*.md"))
        self.assertEqual(len(inbox), 1)
        self.assertIn("adjust my dotfiles", inbox[0].read_text())
        self.assertFalse(record.ticket_dir("UTF-8").exists())
        self.assertNotIn(sync.INBOX, record.ticket_names())

    def test_a_rule_takes_a_session_out_of_the_inbox(self):
        path = self.write_session("bbbbbbbb-3333", [
            transcript_line("user", "2026-10-18T05:00:00Z", "something vague")])
        sync.sync(quiet=True)
        with open(path, "a") as handle:
            handle.write(transcript_line("user", "2026-10-18T05:10:00Z", "it is PROJ-1 after all") + "\n")
        sync.sync(quiet=True)
        self.assertEqual(list((record.ticket_dir(sync.INBOX) / "sessions").glob("*.md")), [])
        self.assertEqual(len(list((record.ticket_dir("PROJ-1") / "sessions").glob("*.md"))), 1)
        self.assertEqual(git(self.repo, "status", "--porcelain").strip(), "")

    def test_branch_and_folder_name_routing(self):
        record.ensure_ticket("summary-card-non-sticky")
        self.write_session("cccccccc-3333", [
            transcript_line("user", "2026-10-18T06:00:00Z", "continue", branch="PROJ-77-fix")])
        self.write_session("dddddddd-4444", [
            transcript_line("user", "2026-10-18T07:00:00Z", "back on summary-card-non-sticky")])
        sync.sync(quiet=True)
        self.assertIn("· session ·", (record.ticket_dir("PROJ-77") / "context.md").read_text())
        self.assertIn("· session ·",
                      (record.ticket_dir("summary-card-non-sticky") / "context.md").read_text())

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
        session_md = next((record.ticket_dir("PROJ-1") / "sessions").glob("*.md")).read_text()
        self.assertIn("## Summary\n\nBalance is cached", session_md)
        context = (record.ticket_dir("PROJ-1") / "context.md").read_text()
        self.assertIn("· session · balance cache window", context)
        with open(path, "a") as handle:
            handle.write(transcript_line("user", "2026-10-18T09:05:00Z", "one more thing") + "\n")
        sync.sync(quiet=True)
        self.assertIn("Balance is cached",
                      next((record.ticket_dir("PROJ-1") / "sessions").glob("*.md")).read_text())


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

    def test_brain_files_into_new_and_existing_workflows(self):
        self.inbox_session("aaaaaaaa-0001", "why does the whitelist return 401", "whitelist 401")
        self.inbox_session("bbbbbbbb-0002", "same 401 again", "whitelist 401 again")
        self.inbox_session("cccccccc-0003", "the balance is wrong", "balance")
        self.answer("aaaaaaaa login-redirect-401\nbbbbbbbb login-redirect-401\ncccccccc PROJ-1")
        self.assertEqual(sync.file_inbox(quiet=True), 3)
        self.assertEqual(self.calls[0][1], "opus")
        self.assertIn("- PROJ-1:", self.calls[0][0])
        self.assertEqual(len(list((record.ticket_dir("login-redirect-401") / "sessions").glob("*.md"))), 2)
        self.assertIn("· session · whitelist 401 again",
                      (record.ticket_dir("login-redirect-401") / "context.md").read_text())
        self.assertIn("· session · balance", (record.ticket_dir("PROJ-1") / "context.md").read_text())
        self.assertEqual(list((record.ticket_dir(sync.INBOX) / "sessions").glob("*.md")), [])
        self.assertEqual(git(self.repo, "status", "--porcelain").strip(), "")

    def test_bad_answers_leave_the_session_in_the_inbox(self):
        self.inbox_session("dddddddd-0004", "something", "something")
        self.answer("dddddddd this-name-has-far-too-many-words\nzzzzzzzz other")
        self.assertEqual(sync.file_inbox(quiet=True), 0)
        self.answer("")
        self.assertEqual(sync.file_inbox(quiet=True), 0)
        self.assertEqual(len(list((record.ticket_dir(sync.INBOX) / "sessions").glob("*.md"))), 1)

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
        self.answer("abababab dashboard-css-loading")
        self.assertEqual(sync.summarise(quiet=True), 0)
        self.assertEqual(self.calls, [], "history is never sent to the summary model")
        self.assertEqual(sync.file_inbox(quiet=True), 1)
        self.assertIn("· why is the dashboard css not loading", self.calls[0][0])
        self.assertIn("· session · why is the dashboard css not loading",
                      (record.ticket_dir("dashboard-css-loading") / "context.md").read_text())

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

    def test_daily_summarises_recent_chats_then_files_the_inbox(self):
        path = self.write_session("c3c3c3c3-0011", [transcript_line("user", "2026-10-18T05:00:00Z", "hi")])
        sync.sync(quiet=True)
        self.age(path, 3600)
        answers = iter(["Did a thing.\n\nTITLE: the thing", "c3c3c3c3 the-thing"])
        sync.call_model = lambda prompt, model: (self.calls.append(model), next(answers))[1]
        self.assertEqual(run_cli("sync", "--daily", "--quiet")[0], 0)
        self.assertEqual(self.calls, ["haiku", "opus"])
        self.assertIn("· session · the thing", (record.ticket_dir("the-thing") / "context.md").read_text())

    def test_backfill_files_history_after_a_yes(self):
        path = self.write_session("d4d4d4d4-0012", [transcript_line("user", "2026-09-01T05:00:00Z", "old")])
        sync.sync(quiet=True)
        self.age(path, sync.SUMMARY_MAX_AGE + 60)
        self.answer("d4d4d4d4 old-work")
        code, out, _ = run_cli("sync", "--backfill", "--yes")
        self.assertEqual(code, 0)
        self.assertEqual([model for _, model in self.calls], ["opus"], "history is never summarised")
        self.assertTrue((record.ticket_dir("old-work") / "context.md").exists())

    def test_unsummarised_sessions_wait_for_their_summary(self):
        self.write_session("eeeeeeee-0005", [transcript_line("user", "2026-10-18T05:00:00Z", "hi")])
        sync.sync(quiet=True)
        self.answer("eeeeeeee somewhere")
        self.assertEqual(sync.file_inbox(quiet=True), 0)
        self.assertEqual(self.calls, [])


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
        context = record.ticket_dir("PROJ-1") / "context.md"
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
        moved = record.ticket_dir("PROJ-1") / "sessions" / old_ticketed.name
        self.assertEqual(moved.read_text(), "old\n")
        self.assertIn(str(moved.relative_to(self.repo)), context.read_text())
        self.assertTrue((record.ticket_dir(sync.INBOX) / "sessions" / old_loose.name).exists())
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
        self.assertEqual(len(list((record.ticket_dir("PROJ-9") / "sessions").glob("*.md"))), 1)
        self.assertIn("cursor session", (record.ticket_dir("PROJ-9") / "context.md").read_text())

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
        self.assertIn("codex session", (record.ticket_dir("PROJ-42") / "context.md").read_text())


class AgentChoice(RepoTest):
    def tearDown(self):
        for name in config.ENVIRONMENT.values():
            os.environ.pop(name, None)
        super().tearDown()

    def run_capturing(self, *args):
        """Runs `flo <args>` with the agent call replaced, returning (agent, model) it would use."""
        seen = {}

        def fake(agent, prompt, cwd, write, add_dirs, trace, model, on_answer, assets):
            seen.update(agent=agent.NAME, model=model)
            return "answer\nSUMMARY: fine", None

        real = runner.run_until_answered
        runner.run_until_answered = fake
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                cli.main(list(args))
        finally:
            runner.run_until_answered = real
        return seen["agent"], seen["model"]

    def test_defaults_flags_and_switching(self):
        record.ensure_ticket("DEMO-1")
        self.assertEqual(self.run_capturing("DEMO-1", "q"), ("claude", "sonnet"))
        self.assertEqual(self.run_capturing("-m", "opus", "DEMO-1", "q"), ("claude", "opus"))
        self.assertEqual(self.run_capturing("-a", "cursor", "DEMO-1", "q"), ("cursor", None),
                         "switching agent for one run does not carry a claude model name over")
        self.assertEqual(self.run_capturing("-a", "cursor", "-m", "gpt-5", "DEMO-1", "q"), ("cursor", "gpt-5"))
        os.environ["FLO_AGENT"] = "cursor"
        self.assertEqual(self.run_capturing("DEMO-1", "q"), ("cursor", None))

    def test_codex_is_capture_only(self):
        code, _, err = run_cli("config", "agent", "codex")
        self.assertEqual(code, 1)
        self.assertIn("recorded", err)
        code, _, err = run_cli("-a", "nope", "DEMO-1", "q")
        self.assertIn("unknown agent", err)


class Cli(RepoTest):

    def test_help_everywhere(self):
        for args in (["help"], ["--help"], ["new", "--help"], ["brief", "-h"], ["help", "sync"]):
            code, out, _ = run_cli(*args)
            self.assertEqual(code, 0)
            self.assertIn("usage", out)
            self.assertIn("flo", out)

    def test_new_rejects_flags_and_scaffolds(self):
        code, _, err = run_cli("new", "--bogus")
        self.assertEqual(code, 1)
        self.assertIn("unknown option", err)
        self.assertFalse(record.ticket_dir("--bogus").exists())
        code, out, _ = run_cli("new", "DEMO-2", "fix the thing")
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), str(record.ticket_dir("DEMO-2")))
        self.assertIn("flo new DEMO-2", git(self.repo, "log", "--oneline"))

    def test_retired_verbs_point_at_the_one_command(self):
        code, _, err = run_cli("ask", "x")
        self.assertEqual(code, 1)
        self.assertIn('flo "<question>"', err)

    def test_run_outside_a_ticket_says_how_to_fix_it(self):
        os.chdir(tempfile.mkdtemp())
        code, _, err = run_cli("what is this")
        self.assertEqual(code, 1)
        self.assertIn("no ticket here", err)

    def test_brief_hook_is_silent_outside_a_ticket(self):
        os.chdir(tempfile.mkdtemp())
        sys.stdin = io.StringIO("{}")
        try:
            code, out, _ = run_cli("brief", "--hook")
        finally:
            sys.stdin = sys.__stdin__
        self.assertEqual((code, out), (0, ""))

    def test_brief_hook_injects_inside_a_ticket(self):
        folder, _ = record.ensure_ticket("DEMO-3", "the brief")
        sys.stdin = io.StringIO(json.dumps({"cwd": str(folder)}))
        try:
            _, out, _ = run_cli("brief", "--hook")
        finally:
            sys.stdin = sys.__stdin__
        self.assertIn("the brief", json.loads(out)["hookSpecificOutput"]["additionalContext"])


class Names(RepoTest):
    def test_first_word_is_a_ticket_only_when_it_looks_like_one(self):
        record.ensure_ticket("scratchpad")
        self.assertTrue(cli.looks_like_ticket("billing-portal-migration-create-invoice-pdf-export"))
        self.assertTrue(cli.looks_like_ticket("PROJ-2041"))
        self.assertTrue(cli.looks_like_ticket("v2_spike"))
        self.assertTrue(cli.looks_like_ticket("scratchpad"), "an existing plain-word ticket counts")
        self.assertFalse(cli.looks_like_ticket("why"), "a plain word starts a question")
        self.assertFalse(cli.looks_like_ticket("what is non-sticky?"), "a quoted question is text")
        self.assertFalse(cli.looks_like_ticket("../escape"))
        self.assertFalse(cli.looks_like_ticket("sync"))

    def test_new_accepts_any_name_and_refuses_bad_ones(self):
        code, out, _ = run_cli("new", "billing-portal-migration", "start here")
        self.assertEqual(code, 0)
        self.assertTrue((record.ticket_dir("billing-portal-migration") / "context.md").exists())
        for bad in ("../escape", "sync", "has space"):
            code, _, err = run_cli("new", bad)
            self.assertEqual(code, 1, bad)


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
        code, _, err = run_cli("config", "colour", "blue")
        self.assertEqual(code, 1)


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
