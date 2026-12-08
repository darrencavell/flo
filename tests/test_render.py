"""How a session is written: frontmatter, the turn table, and the transcript."""
import ast
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import transcript_line, AgentRoots  # noqa: E402
from flo import agents, record, render, sync  # noqa: E402
from flo.agents import claude  # noqa: E402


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
        self.assertEqual(render.yaml_value("PROJ-9"), "PROJ-9")
        self.assertEqual(render.yaml_value("/Users/x/repo"), "/Users/x/repo")
        self.assertEqual(render.yaml_value("2026-11-08T10:00:00+07:00"), "2026-11-08T10:00:00+07:00")
        self.assertEqual(render.yaml_value("-"), '"-"')
        self.assertEqual(render.yaml_value(""), '""')
        self.assertEqual(render.yaml_value("feature: new"), '"feature: new"')
        self.assertEqual(render.yaml_value('say "hi"'), 'say "hi"',
                         "a quote inside a plain scalar needs no escaping")
        self.assertEqual(render.yaml_value('"quoted"'), '"\\"quoted\\""')
        self.assertEqual(render.yaml_value("*star"), '"*star"')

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
            self.assertFalse([line for line in inside if render.TURN_HEADING.match(line)],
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
        self.assertEqual(render.with_toc(lines), lines, "re-rendering must not stack a second block")
        self.assertNotIn(render.TOC_START, "\n".join(render.strip_toc(lines)))

    def test_a_session_with_no_turns_gets_no_block(self):
        lines = ["---", "---", "", "# t", "", "## Summary", "", "x", "", "## Transcript", ""]
        self.assertEqual(render.with_toc(lines), lines)

    def test_the_summary_is_still_found_with_a_block_in_the_way(self):
        self.long_session()
        sync.sync(quiet=True)
        path = self.only_session()
        self.assertEqual(render.existing_summary(path), record.SUMMARY_PENDING)
        path.write_text(path.read_text().replace(record.SUMMARY_PENDING, "It was a header mismatch."))
        self.assertEqual(render.existing_summary(path), "It was a header mismatch.")


    def test_a_turn_heading_inside_tool_output_does_not_split_the_turn(self):
        """A `sed -n` of a session.md is ordinary tool output in flo's own sessions."""
        lines = ["## Transcript", "", "### you · 2026-10-18 10:00", "", "> show it", "",
                 "### claude · 2026-10-18 10:01", "", "```", "### you · 2026-10-18 10:03", "```"]
        self.assertEqual([label for label, _, _ in render.turn_ranges(lines)],
                         ["you · 2026-10-18 10:00", "claude · 2026-10-18 10:01"])

    def test_an_unbalanced_fence_falls_back_to_counting_every_heading(self):
        lines = ["### you · 2026-10-18 10:00", "", "```", "half a fence", "",
                 "### claude · 2026-10-18 10:01", "", "Done."]
        self.assertEqual(len(render.turn_ranges(lines)), 2)


class Rendering(AgentRoots):
    def render(self, records):
        path = self.write_session("aaaaaaaa-1111", [
            transcript_line("user", "2026-10-18T03:00:00Z", "go"), *records])
        return render.render(claude.read_session(path), "s")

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
        text = render.render(session, "s")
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
        text = render.render(claude.read_session(path), "s")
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
        self.assertInOrder(render.render(session, "s"), "```sh\nls\n```", "```sh\npwd\n```",
                           "**result**", "README.md", "**result**", "/Users/x")

    def test_tool_calls_before_any_reply_get_the_agent_heading(self):
        text = self.render([self.calls(("t1", "Bash", {"command": "ls"})),
                            self.results(("t1", "README.md")),
                            transcript_line("assistant", "2026-10-18T03:00:03Z",
                                            [{"type": "text", "text": "Done."}])])
        lines = text.split("\n")
        rows = render.turn_ranges(lines)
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
        rows = render.turn_ranges(lines)
        self.assertGreater(len(rows), 3)
        for _, start, end in rows:
            self.assertLessEqual(end - start, render.TURN_LINES + 60)
        for _, start, _ in rows[2:]:
            self.assertTrue(lines[start + 1].startswith("**Bash**"), "a split lands on a call")

    def test_the_turn_table_says_how_to_list_one_turns_calls(self):
        self.render([self.calls(("t1", "Bash", {"command": "ls"}))])
        text = render.render(claude.read_session(self.projects / "-Users-x" / "aaaaaaaa-1111.jsonl"), "s")
        self.assertIn("awk 'NR>=<first> && NR<=<last> && /^\\*\\*/ {print NR\": \"$0}'", text)

    def test_backticks_in_commands_paths_and_output_stay_contained(self):
        text = self.render([
            self.calls(("t1", "Bash", {"command": "echo '```'"}), ("t2", "Read", {"file_path": "a`b.md"})),
            self.results(("t1", "```\n### you · 2026-10-18 10:09\n```"), ("t2", "x")),
            transcript_line("assistant", "2026-10-18T03:00:03Z", [{"type": "text", "text": "Done."}])])
        self.assertIn("**Read** ``a`b.md``", text)
        labels = [label for label, _, _ in render.turn_ranges(text.split("\n"))]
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
            path.write_text("\n".join(render.with_toc(body.split("\n"))))
            self.assertEqual(render.existing_summary(path), summary)
            self.assertEqual(render.recorded_session(path).prompts, ["### you · "])



class RenderStaysPure(unittest.TestCase):
    def test_render_knows_nothing_of_state_git_or_models(self):
        """How a session.md looks must not depend on the sync state, the lock, git or a model call:
        render.py imports only what turns a session into text."""
        tree = ast.parse(Path(render.__file__).read_text())
        imported = {alias.name for node in ast.walk(tree)
                    if isinstance(node, (ast.Import, ast.ImportFrom)) for alias in node.names}
        self.assertLessEqual(imported, {"datetime", "json", "re", "shlex", "Path",
                                        "agents", "record", "redact"})


if __name__ == "__main__":
    unittest.main()
