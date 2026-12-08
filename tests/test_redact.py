"""Redaction: what must disappear, and what must survive."""
import re
import tempfile
import unittest
from pathlib import Path

from flo import agents, record, redact, render  # noqa: E402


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
        out = render.render(session, "A summary.")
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
        title = render.session_title(session)
        self.assertNotIn("ghp_" + "a" * 36, title)
        name = record.folder_name(title, render.local_time(session.started), session.session_id)
        self.assertNotIn("ghp_" + "a" * 36, name)


if __name__ == "__main__":
    unittest.main()
