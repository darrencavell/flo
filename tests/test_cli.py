"""The command line and `flo config`."""
import dataclasses
import os
import re
import unittest
from unittest import mock

from helpers import make_repo, git, transcript_line, RepoTest, AgentRoots, run_cli  # noqa: E402
from flo import cli, config, record, sync  # noqa: E402


class Cli(AgentRoots):
    def test_help_everywhere(self):
        for args in ([], ["help"], ["--help"], ["brief", "--help"], ["sync", "-h"],
                     ["config", "--help"], ["redact", "--help"]):
            out, _, code = run_cli(*args)
            self.assertEqual(code, 0, args)
            self.assertIn("usage:" if args and args[0] != "help" else "flo", out, args)

    def test_every_command_in_the_help_exists(self):
        named = set(re.findall(r"^  flo (\w+)", cli.HELP["flo"], re.M))
        self.assertEqual(named - {"help"}, set(cli.COMMANDS))

    def test_a_retired_command_says_where_it_went(self):
        _, err, code = run_cli("migrate")
        self.assertEqual(code, 1)
        self.assertIn("is gone", err)

    def test_a_long_gone_command_is_just_unknown(self):
        _, err, code = run_cli("ask")
        self.assertEqual(code, 1)
        self.assertIn("unknown command", err)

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
        self.assertEqual((code, out.strip()), (0, str(record.roots.code)))
        self.assertIn(f"home = {record.roots.code}", run_cli("config")[0])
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
        broken = dataclasses.replace(record.roots, error="write takes one path, got 2.")
        with mock.patch.object(record, "roots", broken):
            _, err, code = run_cli("brief")
        self.assertEqual(code, 1)
        self.assertIn("write takes one path", err)


if __name__ == "__main__":
    unittest.main()
