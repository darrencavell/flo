# flo

Every agent chat recorded, and one command for finding what was said before.

You keep working the way you do: open Claude Code, Cursor, Codex or Antigravity (`agy`) anywhere, talk to it. flo copies
every session into a folder of its own, summarises it once it is finished, and keeps a searchable
index over the lot. Nothing to remember, nothing to file.

- **Why it is built this way:** [DESIGN.md](DESIGN.md)
- **Every command, with examples:** `flo help`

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

There is no uninstall script yet. To remove flo, undo the rows above:

```bash
launchctl bootout "gui/$(id -u)/com.flo.sync"; rm ~/Library/LaunchAgents/com.flo.sync.plist
rm ~/.local/bin/flo ~/.claude/skills/flo ~/.claude/commands/flo.md
rm -f ~/.codex/skills/flo ~/.gemini/config/skills/flo
```

Then delete the `# >>> flo brain >>>` … `# <<< flo brain <<<` blocks from `CLAUDE.md`, `AGENTS.md`
and `GEMINI.md`, the hook whose command ends in `flo sync --quiet` from `~/.claude/settings.json`
and `~/.cursor/hooks.json`, and the `flo` key from `~/.gemini/config/hooks.json`. Your data repo and
the code clone are yours to keep or delete.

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
  stored before you do.

### Where the sessions are kept

Code and data are separate repositories, so one code clone can serve a work data repo on one machine
and a personal one on another. To search another machine's archive, clone its data repo (from your
private remote) and add it to `read`:

```bash
flo config read ~/Documents/flo-work:~/Documents/flo-personal   # searched, in order
flo config write ~/Documents/flo-work                            # this machine records here
```

`read` is an ordered list and every lookup spans all of it — that is how a machine searches the
other machine's archive without ever writing to it. `write` is **one** path, the root this machine
records into, and is always readable whether or not it is listed. `FLO_DATA` overrides both for one
shell.

These are the only settings **not** committed: they live in `config.local.toml`, which is gitignored,
because which data repo a machine records into is a property of the machine. Everything else in
`config.toml` is shared.

Each root keeps its own `.flo/sync-state.json`, so two machines sharing one data repo never clobber
each other's idea of what has been recorded.

## Commands

| | |
|---|---|
| `flo brief [<TERM>]` | what was recorded about it; no term: the last two weeks |
| `flo sync [--daily \| --backfill]` | record the session that just ended (hooks); `--daily`: also summarise (launchd); `--backfill`: onboarding |
| `flo config [<key> <value>]` | settings: `agent` (claude or cursor), `model`, `summary_model`, `read`, `write` |
| `flo redact --check [<PATH>]` | report credentials in the archive, changing nothing |
| `flo migrate [--apply]` | one-time conversion from the old one-folder-per-chat layout |

`<TERM>` matches as a case-insensitive substring of a whole index line, so a ticket id
(`PROJ-123`), a repo name (`billing-portal`) or one word of a title all find it. A term that is
exactly a folder name briefs that one session. Change the summary model with
`flo config summary_model haiku`, or for one shell with `FLO_SUMMARY_MODEL=haiku`.

## Layout

The code repo:

```
bin/flo                         launcher
flo/                            the code (stdlib Python): cli, config, record, sync, migrate,
                                redact, terminal
flo/agents/                     one module per agent: claude, cursor, codex, antigravity
tests/                          python3 -m unittest discover -s tests
BRAIN.md                        what every agent is told about flo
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

The folder name is the date, the local start time, a slug from the session's own title, and the
first eight characters of the agent's session id — unique without a counter, and traceable back to
the source transcript. Folders recorded before the start time was added keep their
`<YYYYMMDD>-<slug>-<sid8>` name.

## Rules that matter

- **Private remotes only.** Sessions are stored raw; see [Privacy](#privacy).
- **`workflows/INDEX.md` is derived.** Every sync rewrites it, so it cannot drift — and so edits
  there are lost.
- **Never read a `session.md` or `INDEX.md` whole.** A transcript runs to hundreds of thousands of
  tokens. Search the index, then read one turn by the line range its `## Turns` table gives.
- Commits are local. Push when you choose to.

## Migrating an existing archive

An archive from before this layout — one folder per chat, many sessions inside, grouped by
`_threads/` with unrouted sessions in `_inbox/` — converts with:

```bash
flo migrate --root ~/Documents/flo-work           # dry run: what would change
flo migrate --root ~/Documents/flo-work --apply
```

Every session becomes its own folder, every transcript is re-rendered (so redaction and the current
frontmatter both apply), `_threads/` and the old `context.md` files go, `INDEX.md` is written, and
the sync state is repointed — as one commit. Old folder names do not survive, so find a session by
topic with `flo brief <term>` afterwards; the old paths remain in git history.
