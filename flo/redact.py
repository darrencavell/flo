"""Strips credentials out of a transcript before it is written into a data repo.

A session transcript is a verbatim record of a terminal: it carries whatever scrolled past, which
on a bad day is an Authorization header, a pasted DB row, or a token echoed by a CLI. The records
are meant to outlive the laptop they were made on, so they get pushed to a remote — and a secret in
a pushed record is a leak whether the remote is public or not.

Redaction happens at render time, not at push time. By the time a commit exists the secret is in
history, and taking it out again means rewriting every SHA after it. `sync.render()` is the single
funnel every transcript passes through, so scrubbing there means the value never reaches the disk
inside the data repo at all. Summaries are derived from the written file, so they inherit it.

Two design rules, both learned from a scan that produced more noise than signal:

- **Redact values, not mentions.** `password = System.getenv("DB_PASS")` is code and must survive
  intact; `password = "hunter2"` is a secret. Every assignment rule therefore requires a literal on
  the right-hand side and rejects anything that reads as a reference or a placeholder.
- **Be idempotent.** Re-rendering and backfilling both re-run this over text that may already have
  been scrubbed, so the replacement must never match a rule a second time.

What this deliberately does not do is redact names, emails or identifiers. Those are what make a
record worth keeping, and a private repo is the right control for them.
"""
import os
import re

MARK = "[REDACTED:{}]"

# Values that look like secrets but carry no secret: env references, templates, and the words
# people type when they mean "fill this in".
PLACEHOLDER = re.compile(r"""^(?:
      \$\{[^}]*\}                           # ${VAR}, and Spring's ${VAR:default} / ${VAR:-default}
    | \$[A-Za-z_][A-Za-z0-9_]*              # $VAR
    | \{\{.*\}\}                            # {{ template }}
    | <[^>]*>                               # <your-token-here>
    # BARE_ENV_NAME. The underscore is required: without it this also swallows base32 TOTP seeds
    # and other all-caps secrets, which is the opposite of the job.
    | [A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+
    # A dotted lowercase reference is code reaching for the value, not the value:
    # `client.api_key`, `process.env`, `Rails.configuration.x`. A real credential effectively
    # never looks like this, because it carries digits or case.
    | @[A-Za-z_][A-Za-z0-9_]*               # @ruby_ivar
    | [A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+
    | (?i:
        # The words people put where a secret will go, plus whatever they hyphenate onto them:
        # `fake-server-key` and `test-api-key` are fixtures and read better left alone.
        (?:your|my|some|the|fake|sample|dummy|example|test|placeholder|changeme|none|null)
        [-_]?[\w-]*
      | pass(?:word)?|passwd|secret|token
      | x{3,}|\*{3,}|\.{3,}
      )
  )$""", re.X)

# Any identifier *containing* a secret-ish word, so `gauth_key`, `svc_token` and `SVC_TOKEN_DEV`
# are all covered and not just the handful of spellings someone thought to list. The separator
# before a bare `key` is required, or this matches monkey, donkey and turkey.
_PRE, _POST = r"(?:[A-Za-z0-9]+[_-])*", r"(?:[_-][A-Za-z0-9]+)*"
KEYS = (r"(?:" + _PRE + r"(?:password|passwd|pwd|secret|token)" + _POST
        + r"|" + _PRE + r"[A-Za-z0-9]+[_-]key" + _POST
        + r"|api[_-]?key|apikey|access[_-]?token|auth[_-]?token|private[_-]?key)")


def _literal(match, group, kind):
    """Replaces one capture group, leaving the rest of the match (the key, the quotes, the
    surrounding header) in place so the line still reads as what it was."""
    value = match.group(group)
    if not value or PLACEHOLDER.match(value) or "REDACTED" in value:
        return match.group(0)
    start, end = match.span(group)
    begin = match.start()
    return match.group(0)[:start - begin] + MARK.format(kind) + match.group(0)[end - begin:]


def _value_rule(pattern, kind, group=1, flags=re.I):
    return (kind, re.compile(pattern, flags), lambda m, g=group, k=kind: _literal(m, g, k))


def _whole_rule(pattern, kind, flags=0):
    return (kind, re.compile(pattern, flags), lambda m, k=kind: MARK.format(k))


# Order matters: the specific provider formats run before the generic assignment rules, so a
# GitHub token in `token = "ghp_..."` is labelled as what it is.
RULES = (
    # A key block, but only with real base64 between the markers — Java that merely names the
    # markers to strip them is code, and has to survive.
    # Any label before PRIVATE KEY (RSA, EC, OPENSSH, ENCRYPTED, …), and the escaped `\n` a key
    # carries inside a JSON string such as a GCP service-account file.
    _whole_rule(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"
                r"(?:[\r\n\s]|\\n)+(?:[A-Za-z0-9+/=\s]|\\n){100,}?"
                r"-----END (?:[A-Z0-9]+ )*PRIVATE KEY-----", "private-key"),

    _whole_rule(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}", "jwt"),

    # Provider formats, each self-identifying and safe to match anywhere.
    _whole_rule(r"\bgh[pousr]_[A-Za-z0-9]{36,}", "github-token"),
    _whole_rule(r"\bgithub_pat_[A-Za-z0-9_]{40,}", "github-pat"),
    _whole_rule(r"\bglpat-[A-Za-z0-9_-]{20,}", "gitlab-pat"),
    _whole_rule(r"\bglsa_[A-Za-z0-9_]{20,}", "grafana-token"),
    _whole_rule(r"\bsk-ant-[A-Za-z0-9_-]{20,}", "anthropic-key"),
    # Project, service-account and admin keys carry `-` and `_`; the legacy shape is alphanumeric.
    _whole_rule(r"\bsk-(?:proj|svcacct|admin)-[A-Za-z0-9_-]{20,}", "openai-key"),
    _whole_rule(r"\bsk-[A-Za-z0-9]{32,}", "openai-key"),
    _whole_rule(r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{20,}", "stripe-key"),
    _whole_rule(r"\bwhsec_[A-Za-z0-9]{24,}", "stripe-webhook-secret"),
    _whole_rule(r"\bhf_[A-Za-z0-9]{30,}", "huggingface-token"),
    _whole_rule(r"\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{30,}", "sendgrid-key"),
    _whole_rule(r"\bshp(?:at|ca|pa|ss)_[a-fA-F0-9]{32}", "shopify-token"),
    _whole_rule(r"\bpypi-AgEIcHlwaS5vcmc[A-Za-z0-9_-]{50,}", "pypi-token"),
    _whole_rule(r"\bdo[opr]_v1_[a-f0-9]{64}", "digitalocean-token"),
    _whole_rule(r"\bdapi[a-f0-9]{32}", "databricks-token"),
    _whole_rule(r"\blin_api_[A-Za-z0-9]{40}", "linear-key"),
    _whole_rule(r"\bGOCSPX-[A-Za-z0-9_-]{28}", "google-oauth-secret"),
    _whole_rule(r"\bya29\.[A-Za-z0-9_-]{20,}", "google-oauth-token"),
    _whole_rule(r"https://hooks\.slack\.com/(?:services|workflows|triggers)/[A-Za-z0-9/_-]{20,}",
                "slack-webhook"),
    _whole_rule(r"https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/\d+/[A-Za-z0-9_-]{20,}",
                "discord-webhook"),
    _whole_rule(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b", "aws-key-id"),
    _whole_rule(r"\bxox[baprs]-[A-Za-z0-9-]{10,}", "slack-token"),
    _whole_rule(r"\bAIza[0-9A-Za-z_-]{35}\b", "google-key"),
    _whole_rule(r"\bnpm_[A-Za-z0-9]{36}\b", "npm-token"),

    # Authorization headers, keeping the scheme so the shape of the request stays readable.
    _value_rule(r"(?:Bearer|BEARER|bearer)\s+([A-Za-z0-9\-._~+/]{16,}={0,2})", "bearer"),
    _value_rule(r"(?:Basic|BASIC|basic)\s+([A-Za-z0-9+/]{16,}={0,2})", "basic-auth"),

    # Azure storage and Service Bus connection strings: `AccountKey=…;` / `SharedAccessKey=…;`.
    _value_rule(r"\b(?:AccountKey|SharedAccessKey)=([A-Za-z0-9+/]{20,}={0,2})", "azure-key", flags=0),

    # TOTP seeds, as handed out in otpauth:// enrolment URIs.
    _value_rule(r"[?&]secret=([A-Z2-7]{16,})", "totp-seed"),

    # user:password@host in a URL.
    _value_rule(r"[a-zA-Z][a-zA-Z0-9+.-]*://[^\s:/@]+:([^\s@/]{3,})@", "url-password"),

    # A quoted literal assigned to a secret-ish key. The quote is required: it is what separates a
    # value from a reference like `api_key: client.api_key`.
    # The quote is captured and back-referenced so either style is one group, not two. The leading
    # lookbehind stands in for \b, which does not fire after an underscore and so would miss the
    # DB_PASSWORD / MY_API_KEY spelling that env files are full of.
    # The key may itself be quoted, which is how every JSON and most YAML spell it:
    # `{"password": "…"}`.
    _value_rule(r"""(?<![A-Za-z0-9])""" + KEYS + r"""\b["']?\s*[:=]\s*(["'])([^"'\n]{6,})\1""",
                "secret", group=2),

    # Unquoted, `=`: env files, docker-compose, CLI flags. No spaces are allowed around the `=`,
    # which is what separates `PASSWORD=hunter2` from `password = System.getenv("DB_PASS")`; env
    # syntax never spaces it, and assignment in code almost always does.
    _value_rule(r"""(?<![A-Za-z0-9])""" + KEYS + r"""\b=([^\s"'<>,;&()]{6,})""", "secret"),

    # Unquoted, `:` — YAML and .properties, where `svc_token: TOKEN-…` lives. A space
    # after the colon is required so this cannot fire on a URL port or a timestamp, and the value
    # must be longer than the `=` form since bare `key: value` prose is so much more common.
    _value_rule(r"""(?<![A-Za-z0-9])""" + KEYS + r"""\b:[ \t]+([^\s"'<>,;&()#]{8,})""", "secret"),

    # Unquoted, ` = ` with spaces: INI files, and so `~/.aws/credentials`, which is laid out exactly
    # like that. Spaced `=` is also how code assigns, so the value must look like a token rather
    # than an expression: 16 or more token characters with a digit in them, then the end of the
    # value. `password = getPassword()` and `token = self.token` stop at `(` or carry no digit.
    _value_rule(r"""(?<![A-Za-z0-9])""" + KEYS
                + r"""\b[ \t]+=[ \t]+(?=[A-Za-z0-9+/=_.-]*\d)([A-Za-z0-9+/=_.-]{16,})(?=[ \t]*(?:$|[\r\n#;]))""",
                "secret", flags=re.I | re.M),
)


# A value only a human can recognise — one quoted bare in prose, in a table, in a chat about the
# leak itself — matches no rule above, because nothing in the text says it is a secret. The
# denylist is the escape hatch: known values, one per line, always replaced.
#
# It holds secrets in the clear, so it lives outside every repo, in the config directory, and is
# created 0600. Never put this file in a data repo.
LITERALS_PATH = os.environ.get(
    "FLO_REDACT_LITERALS", os.path.expanduser("~/.config/flo/redact-literals.txt"))


def literals(path=None):
    """The denylist, longest first so a longer value wins over one that is its prefix."""
    try:
        with open(path or LITERALS_PATH, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return ()
    found = {line.strip() for line in lines if line.strip() and not line.startswith("#")}
    return tuple(sorted(found, key=len, reverse=True))


def scrub(text, denylist=None):
    """The transcript with every credential replaced. Safe to run repeatedly."""
    for literal in (literals() if denylist is None else denylist):
        text = text.replace(literal, MARK.format("known"))
    for _, pattern, replace in RULES:
        text = pattern.sub(replace, text)
    return text


def findings(text, denylist=None):
    """[(kind, line number)] for everything scrub() would replace — for checking a file without
    rewriting it."""
    found = []
    for literal in (literals() if denylist is None else denylist):
        start = text.find(literal)
        while start != -1:
            found.append(("known", text.count("\n", 0, start) + 1))
            start = text.find(literal, start + len(literal))
    for kind, pattern, replace in RULES:
        for match in pattern.finditer(text):
            if replace(match) != match.group(0):
                found.append((kind, text.count("\n", 0, match.start()) + 1))
    return sorted(found, key=lambda item: item[1])
