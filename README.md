# flo

Every agent chat in one repository, and one command for working a ticket.

You keep working the way you do: open Claude Code, Cursor or Codex anywhere, talk to it. flo copies
every session into
`sessions/`, files it under the ticket it was about (or the day's journal), summarises it once it
is finished, and hands the next agent a short brief when that ticket comes up again.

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
LaunchAgent that syncs every agent and writes summaries every 5 minutes, and runs a first sync.
Restart Claude Code and Cursor afterwards; rerun it after installing a new agent.

## Commands

| | |
|---|---|
| `flo [-a <agent>] [-m <model>] [<NAME>] ["<anything>"]` | answer read-only; if changes are needed, plan, ask y/N, then change |
| `flo new <NAME> ["<brief>"]` | start a ticket folder and cd into it (optional) |
| `flo brief [<NAME>]` | the ticket's index and newest entries, about 1.5k tokens |
| `flo config [<key> <value>]` | show or change settings: `agent` (claude or cursor), `model`, `summary_model` |
| `flo sync [--summarize]` | record sessions now (the hooks do this for you) |
| `flo clip` | clipboard image into the ticket's `assets/`, prints a reference |

`<NAME>` is a ticket id or any name you pick (`billing-portal-migration-create-invoice-pdf-export`);
a new one creates its folder. It comes from the first argument, else the ticket folder you are in,
else the git branch. Change the model for good with `flo config model opus`, for one shell with
`FLO_MODEL=opus`, or for one run with `flo -m opus …`. Run through Cursor instead with
`flo config agent cursor`, or `flo -a cursor …` for one run.
Leave the text off and `$EDITOR` opens. A screenshot you just copied is attached.

## Layout

```
bin/flo                         launcher
flo/                            the code (stdlib Python): cli, config, record, runner, sync,
                                terminal
flo/agents/                     one module per agent: claude, cursor, codex
tests/                          python3 -m unittest discover -s tests
BRAIN.md                        what every agent is told about flo
config.toml                     settings shared by every machine (created by flo config)
repos/<slug>.md                 repo registry: checkout path, checks, conventions
sessions/<agent>/<YYYY-MM>/     one file per chat: summary, then the full transcript
journal/<date>.md               chats that matched no ticket
workflows/<ticket>/
    context.md                  the record: every exchange and session, newest first
    logs/<ts>.md                one per change: plan, execution, outcome
    logs/<ts>.trace.log         the full stream of a flo run
    assets/                     pasted screenshots
    trees/                      worktrees, gitignored
.flo/                           machine-local state and locks, gitignored
```

## Rules that matter

- **Private remote only.** Sessions are stored raw: credentials and customer data included.
- Commits are local. Push when you choose to.
