# flo

Every agent chat recorded, and one command for finding what was said before.

You keep working the way you do: open Claude Code, Cursor, Codex or Antigravity (`agy`) anywhere and
talk to it. flo keeps a copy of every session and lets you, or the agent, find it again:

```console
$ flo brief billing-portal
flo: 2 session(s) matching 'billing-portal', newest first:

---
- 2026-11-18 · `20261118-141502-billing-portal-retry-on-timeout-5c2e91d0` · Billing portal retries
  on gateway timeout — Added a capped retry around the payment call; the 504s were the gateway, not us.
- 2026-11-04 · `20261104-093011-why-billing-portal-tests-flake-b81f3a27` · Why billing-portal tests
  flake — Flaky tests came from a shared clock; froze it per test, PROJ-123 closed.
---
```

(Wrapped here for reading: flo prints one line per session, then a short note on how to open one.)

## How it works

- **Recorded when a session ends.** A hook copies the transcript into a folder of its own in a git
  repo you choose, with credentials redacted. No model call, nothing for you to do.
- **Summarised once a day.** A daily job asks your agent's own CLI (Haiku by default) for a short
  summary and title of each finished session.
- **Found by searching.** `flo brief <term>` searches one line per session. The installer tells
  each agent about flo (through `BRAIN.md` or the flo skill), so when you mention a ticket, a repo or
  a topic, the agent searches there first.

Why it is built this way: [DESIGN.md](DESIGN.md). Every command, with examples: `flo help`.

## Requirements

- macOS (the daily pass runs as a LaunchAgent), git, and Python 3.11 or newer (`python3` on PATH).
  flo itself uses only the standard library.
- At least one supported agent: Claude Code, Cursor, Codex, or the Antigravity CLI (`agy`).
- For summaries, the agent's own CLI (`claude` by default; `cursor-agent` if you switch with
  `flo config agent cursor`).

## Install

Three steps: get the code, make a data repo for your sessions, run the installer. Clone it
wherever you like; `~/Documents/flo` below is only an example (a path without spaces is safest).

```bash
git clone https://github.com/darrencavell/flo.git ~/Documents/flo
```

**Make a data repo before installing.** The code and your recorded sessions live in separate git
repos, and flo needs to know where to write. A plain local repo is enough:

```bash
git init ~/Documents/flo-work
~/Documents/flo/bin/flo config write ~/Documents/flo-work
~/Documents/flo/bin/flo config read  ~/Documents/flo-work
```

Skip this and flo falls back to recording into the code clone (where `workflows/` is gitignored, so
nothing is committed), and the installer skips the backfill and tells you to set a data repo.

Then:

```bash
~/Documents/flo/install.sh
```

It records every session already on the machine (no model calls), then prints the data roots it
found. Restart Claude Code and Cursor afterwards. Rerun it after installing another agent; it is
idempotent. Moved the clone? Rerun `install.sh` from the new place: every link, hook and block is
rewritten to point there. `flo config home` prints where the clone is.

### What install changes on your machine

| What | Where |
|---|---|
| `flo` on your PATH | symlink `~/.local/bin/flo` |
| Skill for Claude Code and Cursor | symlink `~/.claude/skills/flo` |
| `/flo` slash command | copy at `~/.claude/commands/flo.md` |
| Agents told to search flo first | `# >>> flo brain >>>` block in `~/.claude/CLAUDE.md`, importing `BRAIN.md` from the clone |
| Record each Claude session when it ends | a `Stop` hook in `~/.claude/settings.json` (other hooks kept) |
| Cursor, if `~/.cursor` exists | a `stop` hook in `~/.cursor/hooks.json` (other hooks kept) |
| Codex, if `~/.codex` exists | `flo brain` block in `~/.codex/AGENTS.md`, symlink `~/.codex/skills/flo` |
| Antigravity, if `~/.gemini/antigravity-cli` exists | `flo` key in `~/.gemini/config/hooks.json`, symlink `~/.gemini/config/skills/flo`, `flo brain` block in `~/.gemini/GEMINI.md` |
| Daily pass at 09:00 (run on wake if missed) | `~/Library/LaunchAgents/com.flo.sync.plist`, log in `.flo/launchd.log` inside the clone |

### Uninstall

```bash
~/Documents/flo/uninstall.sh --dry-run   # what would be removed
~/Documents/flo/uninstall.sh
```

It undoes every row above and nothing else: a link is removed only if it points into this clone,
and a hook only if it runs `flo sync`, so your own hooks and settings stay. Your data repos, the
code clone and `~/.config/flo/` (the redaction denylist) are kept.

## Privacy

Read this before you install it on a work machine.

- **Transcripts hold whatever you or the agent saw:** code, logs, command output, file contents,
  and any customer or personal data that passed through a session. They are stored raw.
- **Redaction is for credentials only.** Provider tokens, JWTs, private keys, Authorization
  headers, secrets assigned a literal, plus your own denylist in `~/.config/flo/redact-literals.txt`
  are replaced when a transcript is written. Names, emails, customer data and other personal data
  are **not** removed. `flo redact --check` reports what it would catch in an archive.
- **Summaries send the transcript to a model again.** The daily pass runs your agent's CLI
  (`claude -p` with Haiku by default) on each recent session. That uses your quota and goes to the
  same provider your agent already talks to.
- **flo never pushes.** Commits stay in the local data repo. If you add a remote to sync between
  machines, make it **private**, and check your company's policy on where work transcripts may be
  stored before you do. [docs/multi-machine.md](docs/multi-machine.md) covers using more than one
  machine.

## Commands

| | |
|---|---|
| `flo brief [<TERM>]` | what was recorded about it; no term: the last two weeks |
| `flo sync [--daily \| --backfill]` | record the session that just ended (hooks); `--daily`: also summarise (launchd); `--backfill`: onboarding |
| `flo config [<key> <value>]` | settings: `agent` (claude or cursor), `model`, `summary_model`, `read`, `write` |
| `flo redact --check [<PATH>]` | report credentials in the archive, changing nothing |

`<TERM>` matches as a case-insensitive substring of a whole index line, so a ticket id
(`PROJ-123`), a repo name (`billing-portal`) or one word of a title all find it. A term that is
exactly a folder name briefs that one session. Change the summary model with
`flo config summary_model haiku`, or for one shell with `FLO_SUMMARY_MODEL=haiku`.

## Layout

The code repo:

```
bin/flo                         launcher
flo/                            the code (stdlib Python): cli, config, record (the archive),
                                sync (capture), render (the session.md format),
                                summary (model calls), redact
flo/agents/                     one module per agent: claude, cursor, codex, antigravity
tests/                          python3 -m unittest discover -s tests;
                                tests/install_roundtrip.sh for the two scripts below
install.sh, uninstall.sh        set flo up on this machine, and take it off again
BRAIN.md                        what every agent is told about flo
DESIGN.md, docs/                why it is built this way; using it on more than one machine
config.toml                     settings shared by every machine (created by flo config)
config.local.toml               this machine's read/write roots, gitignored
```

A data repo:

```
workflows/<YYYYMMDD>-<HHMMSS>-<slug>-<sid8>/
    session.md                  frontmatter, summary, a table of every turn's line range, then
                                the full transcript
workflows/INDEX.md              one line per session, derived on every sync
.flo/                           machine-local state and locks, gitignored
```

The folder name is the date, the local start time, a slug from the session's title, and the first
eight characters of the agent's session id. [DESIGN.md](DESIGN.md) explains each part.

## Rules that matter

- **Private remotes only.** Sessions are stored raw; see [Privacy](#privacy).
- **`workflows/INDEX.md` is derived.** Every sync rewrites it, so it cannot drift — and so edits
  there are lost.
- **Never read a `session.md` or `INDEX.md` whole.** A transcript runs to hundreds of thousands of
  tokens. Search the index, then read one turn by the line range its `## Turns` table gives.
- Commits are local. Push when you choose to.
