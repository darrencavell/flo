# flo

Every agent chat recorded, and one command for working a piece of work.

You keep working the way you do: open Claude Code, Cursor or Codex anywhere, talk to it. flo copies
every session into its own folder, summarises it once it is finished, names the ones no rule could
place, groups the folders about one piece of work into a **thread**, and hands the next agent a
short brief when that work comes up again.

- **Why it is built this way:** [DESIGN.md](DESIGN.md)
- **Every command, with examples:** `flo help`

## Install

```bash
git clone git@github.com:darrencavell/flo.git ~/Documents/flo
~/Documents/flo/install.sh
```

`install.sh` is idempotent. It links the skill (read by Claude Code and Cursor), copies the `/flo`
command, adds a `flo()` shell function, imports `BRAIN.md` into `~/.claude/CLAUDE.md`, adds the
Claude Stop and SessionStart hooks and a Cursor stop hook, wires Codex if it is installed, loads a
LaunchAgent that runs `flo sync --daily` at 09:00, and records the chats already on the machine.
Then run `flo sync --backfill` once: it files those chats, after saying how many model calls that is.
Restart Claude Code and Cursor afterwards; rerun it after installing a new agent.

### Where the chats are kept

Code and data are separate repositories, so one code clone can serve a work data repo on the office
machine and a personal one at home:

```bash
git clone git@github.com:you/flo-personal.git ~/Documents/flo-personal
git clone git@github.com:you/flo-work.git ~/Documents/flo-work      # read-only here
flo config data ~/Documents/flo-personal:~/Documents/flo-work
```

Several roots are allowed, separated by `:` — reads span all of them, writes go to the first. That
is how a machine searches the other machine's archive without ever writing to it. `FLO_DATA`
overrides the setting for one shell. Unset, flo keeps everything in the code repo, its original
single-repo shape.

`data` is the one setting that is **not** committed: it lives in `config.local.toml`, which is
gitignored, because which data repo a machine writes to is a property of the machine — the office
Mac writes to `flo-work` and the personal one to `flo-personal`. Everything else in `config.toml`
is shared.

Moving an existing machine onto the split repos is one command:

```bash
~/Documents/flo/bin/reclone-after-split work      # or: personal
```

It bundles the old mixed repo, refuses to run on uncommitted or unpushed work, re-clones code and
data separately, writes the local `data` key, reruns `install.sh`, and greps to prove no folders
from the other side arrived. The old directory is renamed, not deleted.

Each data root keeps its own `.flo/sync-state.json`, so two machines sharing one data repo never
clobber each other's idea of which chats are filed.

## Commands

| | |
|---|---|
| `flo [-a <agent>] [-m <model>] [<NAME>] ["<anything>"]` | answer read-only; if changes are needed, plan, ask y/N, then change |
| `flo new <NAME> ["<brief>"]` | start a chat folder and cd into it (optional) |
| `flo brief [<NAME>]` | a chat's index, or a thread's list of chats, about 1.5k tokens |
| `flo thread <CHAT> [<THREAD> \| -]` | show, set or clear the thread a chat belongs to |
| `flo related <CHAT> <OTHER>...` | cross-reference chats, both ways |
| `flo config [<key> <value>]` | settings: `agent` (claude or cursor), `model`, `summary_model`, `brain_model`, `data` |
| `flo sync [--daily \| --backfill]` | record the chat that just ended (hooks); `--daily`: summarise, file and restate (launchd); `--backfill`: onboarding |
| `flo clip` | clipboard image into the chat's `assets/`, prints a reference |

`<NAME>` is either a **chat** (one folder, `billing-portal-css-20261108`) or a **thread** that groups
chats (a ticket id such as `PROJ-2041`, or a slug such as `security-audit-findings`). It comes
from the first argument, else the chat folder you are in, else the git branch; a thread resolves to
its newest chat. Change the model for good with `flo config model opus`, for one shell with
`FLO_MODEL=opus`, or for one run with `flo -m opus …`. Run through Cursor instead with
`flo config agent cursor`, or `flo -a cursor …` for one run.
Leave the text off and `$EDITOR` opens. A screenshot you just copied is attached.

## Layout

The code repo:

```
bin/flo                         launcher
bin/reclone-after-split         moves a machine onto the split repos, once
flo/                            the code (stdlib Python): cli, config, record, runner, sync,
                                terminal
flo/agents/                     one module per agent: claude, cursor, codex
tests/                          python3 -m unittest discover -s tests
BRAIN.md                        what every agent is told about flo
config.toml                     settings shared by every machine (created by flo config)
config.local.toml               this machine's `data` roots, gitignored
```

A data repo:

```
workflows/<slug>-<YYYYMMDD>/
    context.md                  the record: the thread and related links, the rolling
                                "where this stands" block, then every exchange, newest first
    sessions/<date>-<sid8>.md   one file per chat: frontmatter, summary, a table of every turn's
                                line range, then the full transcript
    logs/<ts>.md                one per change: plan, execution, outcome
    logs/<ts>.trace.log         the full stream of a flo run
    assets/                     pasted screenshots
    trees/                      worktrees, gitignored
workflows/_threads/<thread>.md  derived index of a thread's chats, rewritten on every sync
workflows/_inbox/sessions/      chats no rule could file, until the brain model names them
.flo/                           machine-local state and locks, gitignored
```

## Rules that matter

- **Private remotes only.** Sessions are stored raw: credentials and customer data included.
- **`workflows/_threads/` is derived.** Every sync rewrites it, so it cannot drift — and so edits
  there are lost. Use `flo thread`.
- Commits are local. Push when you choose to.
