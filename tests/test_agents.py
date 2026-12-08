"""Each agent's transcript reader."""
import contextlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from helpers import transcript_line, AgentRoots  # noqa: E402
from flo import agents, record, sync  # noqa: E402
from flo.agents import antigravity, claude, codex, cursor  # noqa: E402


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
        with contextlib.closing(sqlite3.connect(antigravity.SUMMARIES)) as db, db:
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



class ToolRoles(unittest.TestCase):
    """Each agent lists its own tool names; rendering looks them up across all of them."""

    def test_every_name_keeps_the_role_it_had(self):
        expected = {
            "shell": {"Bash", "Shell", "run_command", "shell", "exec_command"},
            "read": {"Read", "ReadFile", "read_file", "view_file"},
            "write": {"Write", "write_file", "write_to_file"},
            "edit": {"Edit", "MultiEdit", "StrReplace", "edit_file", "replace_file_content"},
            "search": {"Grep", "Glob", "grep_search", "find_by_name"},
            "agent": {"Agent", "Task"},
        }
        found = {role: {name for name, r in agents.TOOL_ROLES.items() if r == role}
                 for role in agents.ROLES}
        self.assertEqual(found, expected)

    def test_a_name_with_two_meanings_is_refused(self):
        one = type("A", (), {"NAME": "a", "TOOLS": {"run": "shell"}})
        two = type("B", (), {"NAME": "b", "TOOLS": {"run": "read"}})
        with self.assertRaises(AssertionError):
            agents.tool_roles([one, two])

    def test_an_unknown_tool_has_no_role(self):
        self.assertIsNone(agents.tool_role("SomeMcpTool"))


if __name__ == "__main__":
    unittest.main()
