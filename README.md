# flo

Every agent chat recorded, and one command for finding what was said before.

You keep working the way you do: open Claude Code, Cursor, Codex or Antigravity (`agy`) anywhere, talk to it. flo copies
every session into a folder of its own, summarises it once it is finished, and keeps a searchable
index over the lot. Nothing to remember, nothing to file.

- **Why it is built this way:** [DESIGN.md](DESIGN.md)
- **Every command, with examples:** `flo help`

## Install

```bash
git clone git@github.com:darrencavell/flo.git ~/Documents/flo
~/Documents/flo/install.sh
```

`install.sh` is idempotent. It links `flo` into `~/.local/bin`, links the skill (read by Claude Code
and Cursor), copies the `/flo` command, imports `BRAIN.md` into `~/.claude/CLAUDE.md`, adds the
Claude and Cursor Stop hooks, wires Codex and the Antigravity CLI if they are installed, loads a LaunchAgent that runs
`flo sync --daily` at 09:00, and records every session already on the machine. Restart Claude Code
and Cursor afterwards; rerun it after installing a new agent.

### Where the sessions are kept

Code and data are separate repositories, so one code clone can serve a work data repo on the office
machine and a personal one at home:

```bash
git clone git@github.com:you/flo-personal.git ~/Documents/flo-personal
git clone git@github.com:you/flo-work.git ~/Documents/flo-work      # searched, not written
flo config read ~/Documents/flo-personal:~/Documents/flo-work
flo config write ~/Documents/flo-personal
```

`read` is an ordered list and every lookup spans all of it — that is how a machine searches the
other machine's archive without ever writing to it. `write` is **one** path, the root this machine
records into, and is always readable whether or not it is listed. `FLO_DATA` overrides both for one
shell.

**Set these before the first sync on a new machine.** `config.local.toml` is gitignored, so a fresh
clone of the code has no data root, and `write` falls back to the code repo itself — flo's original
single-repo shape, which on a split install just means transcripts land in the wrong clone. The code
repo gitignores `workflows/` so they can never be committed there, `flo sync` says plainly when it
is recording into the code repo, and `install.sh` skips the backfill until a real root is set.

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
(`PROJ-2041`), a repo name (`billing-portal`) or one word of a title all find it. A term that is
exactly a folder name briefs that one session. Change the summary model with
`flo config summary_model haiku`, or for one shell with `FLO_SUMMARY_MODEL=haiku`.

## Layout

The code repo:

```
bin/flo                         launcher
bin/reclone-after-split         moves a machine onto the split repos, once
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

The folder name is the date, the local start time (`HHMMSS`), a slug from the session's own title, and the first eight characters of
the agent's session id — unique without a counter, and traceable back to the source transcript.

## Rules that matter

- **Private remotes only.** Sessions are stored raw. Redaction catches credentials (provider
  tokens, JWTs, private keys, Authorization headers, secrets assigned a literal, plus a local
  denylist in `~/.config/flo/redact-literals.txt`), but never names or customer data.
- **`workflows/INDEX.md` is derived.** Every sync rewrites it, so it cannot drift — and so edits
  there are lost.
- **Never read a `session.md` or `INDEX.md` whole.** A transcript runs to hundreds of thousands of
  tokens. Search the index, then read one turn by the line range its `## Turns` table gives.
- Commits are local. Push when you choose to.

## Migrating an existing archive

An archive from before this layout — one folder per chat, many sessions inside, grouped by
`_threads/` with unrouted sessions in `_inbox/` — converts with:

```bash
flo migrate --root ~/Documents/flo-personal           # dry run: what would change
flo migrate --root ~/Documents/flo-personal --apply
```

Every session becomes its own folder, every transcript is re-rendered (so redaction and the current
frontmatter both apply), `_threads/` and the old `context.md` files go, `INDEX.md` is written, and
the sync state is repointed — as one commit. Old folder names do not survive, so find a session by
topic with `flo brief <term>` afterwards; the old paths remain in git history.
