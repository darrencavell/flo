# workflow

A human-in-the-loop iteration framework for tickets — features, bug fixes, incidents, support cases.
Each iteration is reviewed by a human, executed, and recorded, so work that spans weeks stays
resumable and auditable.

- **How it works and why:** [DESIGN.md](DESIGN.md) — every design decision, and every idea that was
  cut, with its reason. Read this before changing anything.
- **What runs:** [skill/SKILL.md](skill/SKILL.md) — the operational procedure.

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
    context.md              yours — repos, contracts, dated background
    requirements.md         yours — R1..Rn, headline + free-form body
    logs/<ts>.md            mine — one per iteration
    assets/                 pasted screenshots and diagrams
    trees/<repo-slug>/      worktree checkouts — gitignored, never committed
install.sh
```

Checkout paths in `repos/*.md` are written `~`-relative so they survive a machine change.

## Commands

| | |
|---|---|
| `/flo <TICKET>` | scaffold a ticket, or adopt one that predates this framework |
| `/flo requirement [summary]` | add a requirement; you write the body |
| `/flo review` | readiness check, then a plan — writes a log, changes nothing |
| `/flo execute` | carry out the plan; ends at a local commit |
| `/flo revise` | reopen a requirement with feedback |
| `/flo commit [message]` | commit your hand edits |

## One command per chat

The cheapest way to run this. All state lives on disk — requirements, context, the plan, the aim,
the hash — so nothing is lost when a session ends. A fresh chat per command starts near-zero instead
of dragging the previous command's exploration along.

```
chat 1:  /flo requirement "..."      then write the body
chat 2:  /flo review                 reads context + requirements, writes the plan
chat 3:  /flo execute                reads the newest log, does the work
```

**Start every chat with the working directory set to the unit folder**, e.g.
`~/Documents/flo/workflows/multi-currency-overview`. Both the capture hook and the transcript lookup
are keyed on the working directory. Start elsewhere and your turns are recorded into a different
project's transcript, where capture will never find them — silently, with no error.

Capture handles session boundaries by timestamp, not by session, so turns spread across several
chats all land correctly and none are duplicated.

Two safety nets survive the boundary: `execute` refuses if `requirements.md` moved since the plan
was written, and `.capture-target` keeps your aim pointed at the right requirement across chats.

## Rules that matter

- **Private remote only.** Never a public one.
- **Never paste raw customer data, credentials, or PII into a ticket file.** Reference the
  case id and link to the source system. A ticket file is a pointer, not a copy.
- `trees/` is gitignored — worktrees are bound to absolute paths and must not travel between machines.
