# workflow

A human-in-the-loop iteration framework for tickets — features, bug fixes, incidents, support cases.
Three verbs, one record file per ticket: **ask** to think, **do** to change code, **new** to start.
Every exchange is recorded, so work that spans weeks stays resumable and auditable.

- **How it works and why:** [DESIGN.md](DESIGN.md) — every design decision, and every idea that was
  cut, with its reason. Read this before changing anything.
- **What runs:** [bin/flo](bin/flo) — the CLI is the framework. [skill/SKILL.md](skill/SKILL.md)
  only tells an agent which command to run.

## Reapplying on a new machine

```bash
git clone <private-remote> ~/Documents/workflow
~/Documents/flo/workflows/install.sh
```

`install.sh` creates two symlinks and reports which registered repositories are missing from the new
machine. It is idempotent — safe to re-run any time.

| Repo file | Symlinked to | Gives you |
|---|---|---|
| `skill/` | `~/.claude/skills/flo` | the procedure I follow |
| `command/flo.md` | **copied** to `~/.claude/commands/flo.md` | `/flo` typeable in your menu |

The command is *copied* rather than symlinked, because command discovery may not follow symlinks
pointing outside `~/.claude`. Re-run `install.sh` after editing `command/flo.md`.

**Restart Claude Code after installing.** Commands are enumerated at startup, so a newly linked
`/flo` will not appear in the menu until the session restarts. Until then, asking in plain words
("scaffold PROJ-1234") routes to the same skill.

The clone **must** live at `~/Documents/workflow`; the skill resolves that path directly, and
`install.sh` refuses to run from anywhere else rather than half-working.

## Layout

```
skill/SKILL.md              the procedure — symlinked into ~/.claude/skills/flo
command/flo.md         the slash command — symlinked into ~/.claude/commands/
DESIGN.md                   design and rationale
repos/<slug>.md             repo registry: checkout path, checks, bootstrap, hotspots
<TICKET-ID>/        one folder per ticket
    context.md              yours — every ask and what came back, newest first
    logs/<ts>.md            mine — one per `do`: the plan and the execution transcript
    assets/                 pasted screenshots and diagrams
    trees/<repo-slug>/      worktree checkouts — gitignored, never committed
install.sh
```

Checkout paths in `repos/*.md` are written `~`-relative so they survive a machine change.

## Commands

| | |
|---|---|
| `flo new <TICKET> ["<brief>"]` | scaffold the folder and `cd` into it |
| `flo ask ["<question>"]` | read-only investigation — no Edit/Write in its tool list |
| `flo do ["<what to do>"]` | plan → your y/N → edits, repo checks, a commit per repo |

Omit the quoted text and it opens `$EDITOR` instead of fighting shell quoting; a new image on the
clipboard is attached automatically. `FLO_MODEL=opus` picks the model for a run, `FLO_VERBOSE=0`
clips the terminal echo.

## One terminal per ticket

All state lives on disk, so nothing is lost when a session ends:

```
flo new PROJ-1234 "summary card is not sticky"   # scaffolds, cd's you in
flo ask                                               # $EDITOR opens; ask, get an answer
flo ask "and what about the other three callers?"     # each answer appends to context.md
flo do                                                # plan, approve, edits + commits
```

Each command sends an **index** of context.md plus its newest entries, not the whole file — measured
across eight tickets, 52,809 → 7,494 tokens, 86% smaller. See *The preamble* in DESIGN.md.

**Start every chat with the working directory set to the unit folder**, e.g.
`~/Documents/flo/workflows/multi-currency-overview`. Both the capture hook and the transcript lookup
are keyed on the working directory. Start elsewhere and your turns are recorded into a different
project's transcript, where capture will never find them — silently, with no error.

Capture handles session boundaries by timestamp, not by session, so turns spread across several
chats all land correctly and none are duplicated.

Capture skips flo's own `claude -p` prompts — they carry a `[flo]` marker — because a `flo ask`
run leaves a transcript in the ticket's own project directory, and without the marker its preamble
gets captured back into the file it was built from.

## Rules that matter

- **Private remote only.** Never a public one.
- **Never paste raw customer data, credentials, or PII into a ticket file.** Reference the
  case id and link to the source system. A ticket file is a pointer, not a copy.
- `trees/` is gitignored — worktrees are bound to absolute paths and must not travel between machines.
