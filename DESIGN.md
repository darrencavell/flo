# Workflow — a human-in-the-loop iteration framework

A bash CLI for carrying a piece of work — a feature, a bug fix, an incident, a support case —
through as many iterations as it needs, over days or months, where each iteration is proposed,
confirmed, and recorded. Repo-agnostic and task-agnostic: facts about a repository live in the repo
registry; facts about a piece of work live in its ticket folder.

For the reasoning behind any given decision here, `git log` on this file — that's the changelog.
This document only ever describes the current design.

## Three layers

| Layer | Lives in | Holds | Knows about |
|---|---|---|---|
| **Framework** | `~/Documents/flo/bin/flo`, this document | the loop, the commands, the file formats | nothing about any repo |
| **Repo registry** | `repos/<slug>.md` | checkout path, upstream, check commands, bootstrap | one repository |
| **Ticket** | `<TICKET>/` | context, requirements, iteration logs | one piece of work, across one or more repos |

A ticket references repos by slug. A command reads all three layers and writes only to the ticket.

## Layout

```
~/Documents/flo/workflows/          the repo — several units in flight at once
    bin/flo                    the CLI (single script, subcommands)
    repos/<slug>.md            repo registry
    install.sh                 installs the CLI and its shell-function wrapper
    DESIGN.md  README.md

    <TICKET>/                  a unit — ticket, incident, research, brainstorm
        context.md                  free-form narrative, dated entries
        requirements.md             what was asked, dated/timed entries per requirement
        logs/<ts>.md                one per iteration
        assets/                     on demand — pasted screenshots, diagrams
        trees/<repo-slug>/          on demand — gitignored, never committed
```

**Units live at the repo root; system directories carry a `_` prefix.** No container directory —
the repo is the container, each subfolder is one workflow. **Tickets are top level, not nested
under a repo** — a ticket can span repositories, so nesting under one slug would be false as soon
as a second repo joins.

## Who writes what

| File | Written by | The CLI may change |
|---|---|---|
| `requirements.md` | you, via the CLI's own commands | structure only — headings, status, dates. Never rewrites the text you gave it |
| `context.md` | you, plus an auto-appended summary after every `execute`/`ask` | appends only — a new dated entry. Never rewrites an existing one |
| `logs/` | the CLI | everything, until `outcome` is set — then nothing |

Your words are the source of truth for intent, taken verbatim as the argument you typed to
`flo new requirement` or `flo ask` — no reconstruction, no normalise step, no drift to detect.

## `requirements.md`

```markdown
# <TICKET>

## R1 - <requirement-brief>
- status: active · added: <date> · updated: <date>

<body — the brief, plus whatever you hand-edit in: links, images, examples>

### <date>

#### <time>
<the literal text of whatever command touched this requirement>
```

Newest-created requirement sits at the top — `flo new requirement` always prepends, so **"the
latest requirement" is simply the first `## R` block in the file**, no bookkeeping needed to track
it. `grep '^## R'` yields the complete id-and-headline index in a few hundred tokens no matter how
long the file grows.

`status` (`proposed`/`active`/`done`) is informational, not something any command branches on —
every `execute`/`ask` targets exactly one requirement (explicit, or the latest), so there's no
"what's in scope" computation reading it. It's cheap to keep: Claude already judges whether a
requirement got resolved as part of finishing a run, and the CLI just records that judgment so a
glance at the file shows what's open without opening a log.

## `context.md`

```markdown
# <TICKET>

## <date>

### <time>
<a one-line summary from execute, or the answer from ask>
```

Purely free-form and dated. If a ticket needs to note which repos it touches, or an API contract,
or anything else structural, that goes as prose in `requirements.md`'s `R1` body — read by whatever
`execute` run needs it. Repo association is not machine-parseable by the CLI; `execute` infers it
by having Claude read the ticket's prose, same as any other judgment call it makes.

## `logs/<ts>.md`

Timestamped, one per iteration, never edited once `outcome` is set:

```markdown
---
skill-version: 0.2.0
requirement: R1
repos: [<slug>]
outcome: done | declined | abandoned
---

# <one-line title>

## Plan        — readiness findings, what is in, what is deferred and why, risk
## Execution   — judgment calls and their reasoning
## Checks      — real command output
## Outcome     — commit, rollback ref, requirement status
```

`outcome: declined` means the plan was generated and shown, but the answer at the confirmation
prompt was no — nothing executed, nothing to roll back. `outcome: abandoned` means execution had
already started (a rollback ref exists) before something forced a hold.

## Commands

One script, `~/Documents/flo/bin/flo`, dispatching on the first argument. Every subcommand resolves
its target ticket the same way: an explicit `<TICKET>` argument if the command takes one, otherwise
read from the current directory — walking up to find a `requirements.md`.

### `flo new <TICKET> "<brief>"`
Scaffolds `context.md`, `requirements.md`, `logs/`, and creates `R1` from `<brief>` in one step.
Commits the scaffold. Prints the folder's path; the installed shell function (see *Install*) `cd`s
you there.

### `flo new requirement "<brief>"`
Adds the next `## Rn` block, prepended to the top of `requirements.md`, `status: proposed`. Ticket
inferred from cwd — `requirement` is a reserved word, so it can never collide with a ticket name.
Commits its own write.

### `flo execute [<Rn>]`
`<Rn>` optional, defaults to the latest (topmost) requirement. If the target is `done`, reopens it
to `active` first.

1. Build context: read `context.md` in full, the target `Rn`'s body and dated entries.
2. **Plan call** — `claude -p` with that context and readiness/planning instructions, explicitly
   told not to execute. Bash writes its output into the new log's `## Plan` and prints it to the
   terminal.
3. **Confirm** — a real y/n prompt in your terminal. On no: log is written with `outcome: declined`,
   nothing else happens, requirement status untouched. Hand-edit or run `flo new
   requirement`/`flo ask` again, then re-run `flo execute` — there's no stale state to get stuck
   behind; every run starts fresh from whatever's on disk.
4. **Execute call** — on yes, a second `claude -p` call, given the approved plan, with full tool
   access to make the rollback ref, the edits, run checks, and commit in each touched repo. Bash
   appends its output to `## Execution`/`## Checks`/`## Outcome`.
5. Requirement status flips to `done` if Claude judged it fully resolved, stays `active` otherwise.
   `requirements.md` gets a one-line pointer under the target `Rn` (`ran HH:MM — see logs/<ts>.md`);
   `context.md` gets the human-readable summary.

Ends at a local commit per touched repo, with the diff shown. Never pushes, never opens an MR.

### `flo ask [<Rn>] "<question>"`
Same target resolution as `execute`. Appends `<question>` verbatim as a dated/timed entry under
that `Rn` in `requirements.md`, then one `claude -p` call — full tool access, so it can actually
look things up, but no plan/confirm/rollback/commit machinery, since it's understood to be
read-only. The answer becomes a dated/timed entry in `context.md`. Reopens `done` → `active` on
touch, same as `execute`. If something an `ask` surfaces turns out to need real changes, promote it
with `flo execute` on that same `Rn` afterward.

For anything needing images, files, or content too large for a shell argument, hand-edit
`requirements.md` directly — the CLI never rejects a hand edit.

## Install

`install.sh` installs both the script and a shell function into your `.zshrc`/`.bashrc`:

```sh
flo() {
  local out
  out=$(~/Documents/flo/bin/flo "$@") || { echo "$out" >&2; return 1; }
  echo "$out"
  [ "$1" = "new" ] && [ -d "$out" ] && cd "$out"
}
```

Only `flo new`'s stdout is the created folder's path and nothing else, so the function can `cd`
into it without guessing. Every other subcommand's output is just echoed. The function exists
because a script run as a normal subprocess can never change its parent shell's directory, no
matter what it prints.

## Non-goals

- **A separate approve command.** Cut — the y/n prompt inside `execute` is the approval.
- **A commit-type vocabulary.** Every command writes a plain one-line description of what it did.
- **A separate unit type for support work.** A ticket is a ticket — `R4 · Explain why customer X's
  export failed` reaches `done` the same way a feature does. `flo ask` is not a second unit
  type; it's sugar for `flo new requirement` immediately followed by `flo execute`.
- **A separate `findings.md`.** `requirements.md` is already "what was asked," `context.md` is
  already "what was found." A third file would duplicate one of them.
- **Pushing or opening MRs.** `execute`'s hard boundary.
- **Autonomous iteration.** The CLI cannot proceed past a judgment call it can't resolve — "reach a
  human" means a real terminal prompt inside the `flo execute` invocation.
- **A review-then-execute gate.** No separate plan/act pair with a hash check between them —
  `execute` runs both back to back, so there's no gap to guard.
- **A separate revise command.** Reopening `done` → `active` happens automatically on touch;
  "what's different this time" is whatever's already in `requirements.md` via `flo ask` or a hand
  edit before the next `flo execute`.
- **Mining a chat transcript for intent.** Every command takes the human's words as a real CLI
  argument. There is nothing to reconstruct.

## Known risks

1. **`claude -p`'s permission model for the two headless calls needs a real decision, not a
   default.** The plan call should be read-only-safe by construction; the execute call needs write
   access to target repos and possibly to sensitive read paths. Decide a scoped permission mode
   deliberately in the implementation plan.
2. **Repo inference from prose is unproven at scale.** Fine for a single repo found from one clear
   sentence; a ticket touching several repos with sparser prose might not resolve as cleanly — worth
   watching, not worth a structured fallback until a real case proves it's needed.
3. **The y/n prompt assumes a human is watching in real time.** If `flo execute` is ever run
   unattended (cron, CI), the prompt has no one to answer it. Out of scope — this design is for a
   person at a terminal.
