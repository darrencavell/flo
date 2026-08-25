# Workflow — a human-in-the-loop iteration framework

**Status:** revised — bash CLI, headless-agent execution
**Created:** 2026-08-21
**Revised:** 2026-08-25 — replaced the Claude-Code-interactive-skill design with a standalone bash
CLI. First instance: `PROJ-1987`. First real incident run: `example-incident`,
which is the session that surfaced why the original design needed to change — see *Why this
revision* below.

## Purpose

Carry a piece of work — a feature, a bug fix, an incident, a support case — through as many
iterations as it needs, over days or months, where each iteration is proposed, confirmed, and
recorded. Repo-agnostic and task-agnostic: facts about a repository live in the repo registry;
facts about a piece of work live in its ticket folder.

## Why this revision

The original design was invoked as a Claude Code skill: you typed `/flo review` inside an
interactive chat, and Claude read markdown instructions and did the work live. Two problems showed
up in the first real incident ticket:

1. **The tool's correctness depended on where the chat happened to be launched from.** A Claude
   Code session's transcript directory is fixed at launch and cannot be changed or inferred
   mid-session — no hook, slash command, or flag moves it. `flo-capture`, which mined that
   transcript to reconstruct what the human typed, worked only when the session's cwd happened to
   match the unit folder, and broke silently otherwise.
2. **Reconstructing intent from an AI chat transcript is inherently fragile.** A single session
   produced multiple real bugs in that reconstruction: a Skill invocation's echoed arguments
   getting mislabeled as the human's own words, a wrong trigger phrase silently dropping real
   answers while self-matching the script's own source code, an off-by-one in a heading regex that
   silently ate blank lines, and a same-timestamp sort tiebreak that scrambled entry order. None of
   these were typos — they were the natural failure mode of inferring structured intent from
   unstructured chat.

The fix for both: stop inferring. `flo` is now a plain bash CLI. It takes the human's words as real
CLI arguments — there is no transcript to mine, because the input already arrived as text. It runs
from any terminal, with the ticket resolved from an explicit argument or the current directory read
fresh at invocation time — never from a session's frozen launch state. For the judgment-requiring
steps (planning, investigating, executing), it shells out to `claude -p` with full tool access
(the same MCP servers an interactive session gets, since that configuration isn't session-scoped),
but the human is a real, present operator running the CLI in their own terminal — not an inference
target.

## Three layers

| Layer | Lives in | Holds | Knows about |
|---|---|---|---|
| **Framework** | `~/Documents/flo/bin/flo`, this document | the loop, the commands, the file formats | nothing about any repo |
| **Repo registry** | `repos/<slug>.md` | checkout path, upstream, check commands, bootstrap | one repository |
| **Ticket** | `<TICKET>/` | context, requirements, iteration logs | one piece of work, across one or more repos |

A ticket references repos by slug. A command reads all three layers and writes only to the ticket.
The `~/.claude/skills/flo/` Claude Code skill is retired — there is nothing left for an interactive
session to interpret; the CLI *is* the framework now.

## Layout

```
~/Documents/flo/workflows/                 the repo — several units in flight at once
    bin/flo                           the CLI (single script, subcommands)
    repos/<slug>.md                   repo registry
    install.sh                        also installs the `flo` shell-function wrapper
    DESIGN.md  README.md

    PROJ-1876/                      a unit — ticket, incident, research, brainstorm
        context.md                     yours — free-form narrative
        requirements.md                yours, scaffolded and appended to by the CLI
        logs/<ts>.md                   the CLI's, one per iteration
        assets/                        on demand — pasted screenshots, diagrams
        trees/<repo-slug>/             on demand — gitignored, never committed
    export-routing/                    a unit with no ticket id
```

**Units live at the repo root; system directories carry a `_` prefix.** No container directory —
the repo is the container, each subfolder is one workflow. **Tickets are top level, not nested
under a repo** — a ticket can span repositories, so nesting under one slug would be false as soon
as a second repo joins.

## Who writes what

| File | Written by | The CLI may change |
|---|---|---|
| `requirements.md` | **you, via the CLI's own commands** | structure only — headings, status, dates. Never rewrites the text you gave it |
| `context.md` | **you, plus an auto-appended summary after every `execute`/`ask`** | appends only — a new dated entry. Never rewrites an existing one |
| `logs/` | **the CLI** | everything, until `outcome` is set — then nothing |

**Your words are still the source of truth for intent.** The difference from the original design is
*how* they arrive: not reconstructed from a chat transcript, but taken directly as the argument you
typed to `flo new requirement` or `flo ask`. There is no separate normalise step and no drift to
detect, because the CLI writes the argument verbatim the moment you run the command.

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
latest requirement" is simply the first `## R` block in the file**, no extra bookkeeping needed to
track it. `grep '^## R'` yields the complete id-and-headline index, same property the original
design relied on, one heading level shallower.

**`status` is informational only now**, not something any command branches on. The original design
used it to compute scope across an entire ticket ("every requirement not `done`") for `review` to
plan against. That scope computation no longer exists — every `execute`/`ask` targets exactly one
requirement (explicit, or the latest) — so nothing in the CLI reads `status` to decide what to work
on. It's cheap to keep because Claude already judges "did this get resolved" as a natural part of
finishing a run; the CLI just records that judgment so a glance at the file shows what's open
without opening a log.

**No `- source: url · as-of: · hash:` convention anymore for external documents** — no separate
`review` pass to detect hash drift. If you paste in a link, note the date next to it if it matters;
drift is now your call to notice, not the CLI's to catch.

## `context.md`

```markdown
# <TICKET>

## <date>

### <time>
<a one-line summary from execute, or the answer from ask>
```

The original design's `## Repositories` / `## Contracts` header tables are gone. If a ticket needs
that information, it goes in `requirements.md`'s `R1` body as prose — free text, read by whichever
`execute` run needs it, the same way tonight's actual investigation found a repo from a plain
sentence with a local-path link, not a structured table. The trade-off, stated plainly: repo
association is no longer machine-parseable by the CLI itself. `execute` infers it by having Claude
read the ticket's prose, same as any other judgment call it already makes.

## `logs/<ts>.md`

Same timestamped, immutable-once-`outcome`-is-set shape as the original design, with a few changes
noted below the template:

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

`requirements` (plural, a list) becomes `requirement` (singular) — a log now always belongs to
exactly one requirement, matching `execute`'s new single-target scope. `requirements-hash` is gone
entirely — see *Non-goals*. `outcome` gains a third value, `declined`: the plan was generated and
shown, but you said no at the confirmation prompt, so nothing executed and nothing needs rolling
back. Distinct from `abandoned`, which means execution had already started (a rollback ref exists)
before something forced a hold.

## Commands

One script, `~/Documents/flo/bin/flo`, dispatching on the first argument. Every subcommand resolves
its target ticket the same way: an explicit `<TICKET>` argument if the command takes one, otherwise
read from the current directory — walking up to find a `requirements.md`, exactly like the original
design's `find_unit()`, just now safe to call fresh on every invocation since there's no frozen
session state to get out of sync with.

### `flo new <TICKET> "<brief>"`
Scaffolds `context.md`, `requirements.md`, `logs/`, and creates `R1` from `<brief>` — one atomic
step, no empty-unit state to pass through. Commits the scaffold. Ends by printing the folder path;
the installed shell function (see *Install*) `cd`s you there.

### `flo new requirement "<brief>"`
Adds the next `## Rn` block, prepended to the top of `requirements.md`, `status: proposed`. Ticket
inferred from cwd — `requirement` is a reserved word here, exactly like the original design's
"subcommands win" rule, so it can never collide with a ticket name. Commits its own write.

### `flo execute [<Rn>]`
The merged review+execute. `<Rn>` optional, defaults to the latest (topmost) requirement. If the
target is `done`, reopens it to `active` first — no separate revise step.

1. Build context: read `context.md` in full, the target `Rn`'s body and dated entries.
2. **Plan call** — `claude -p` with that context and the readiness/planning instructions,
   explicitly told not to execute. Bash writes its output into the new log's `## Plan` and prints it
   to the terminal.
3. **Confirm** — a real y/n prompt in your terminal. On no: log is written with `outcome: declined`,
   nothing else happens, requirement status untouched. `requirements.md`/`context.md` are exactly as
   editable as always — hand-edit or run `flo new requirement`/`flo ask` again, then re-run
   `flo execute`. There's no stale state to get stuck behind; every run starts fresh from whatever's
   on disk.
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
`requirements.md` directly — the CLI never rejects a hand edit, same premise the original design
held for `requirements.md` and `context.md` both.

## Install

`install.sh` now also installs a shell function (not just the script) into your `.zshrc`/`.bashrc`:

```sh
flo() {
  local out
  out=$(~/Documents/flo/bin/flo "$@") || { echo "$out" >&2; return 1; }
  echo "$out"
  [ "$1" = "new" ] && [ -d "$out" ] && cd "$out"
}
```

Only `flo new`'s stdout is the created folder's path and nothing else — deterministic by design, so
the function can `cd` into it without guessing. Every other subcommand's output is just echoed as
normal. This is why the function exists rather than the raw script being called directly — a
script run as a normal subprocess can never change its parent shell's directory, no matter what it
prints.

## Non-goals

Carried forward from the original design, still true:

- **`/flo approve` as a separate command.** Still cut — the y/n prompt inside `execute` is the
  approval, no separate command or status to keep in sync.
- **A commit-type vocabulary.** Still true — every command writes a plain one-line description of
  what it did.
- **A separate unit type for support work.** Still true — a ticket is a ticket, `R4 · Explain why
  customer X's export failed` reaches `done` the same way a feature does. `flo ask` is not a
  second unit type; it's sugar for `flo new requirement` immediately followed by `flo execute`.
- **A separate `findings.md`.** Still cut, for the same reason as before — `requirements.md` is
  already "what was asked," `context.md` is already "what was found." A third file would duplicate
  one of them.
- **Pushing or opening MRs.** Still `execute`'s hard boundary.
- **Autonomous iteration.** Still true in spirit, refined: the CLI still cannot proceed past a
  judgment call it can't resolve — but "reach a human" now means a real terminal prompt inside one
  `flo execute` invocation, not a chat message in a separate session.

New, specific to this revision:

- **`requirements-hash` / the review-then-execute gate.** Cut. It existed to guard the gap between
  a separate `review` writing a plan and a later, separate `execute` acting on it — a gap where
  `requirements.md` could drift in between. Merging them into one `execute` invocation removes the
  gap the hash-check existed to guard.
- **`flo revise` as a separate command.** Cut. Its two jobs — reopening `done` → `active`, and
  recording what's different this time — are now just: `execute`/`ask` reopen automatically on
  touch, and "what's different" is whatever you already put in `requirements.md` via `flo ask` or a
  hand edit before running `execute` again.
- **`flo commit`.** Cut. It existed to give your hand edits to `requirements.md`/`context.md` a
  home to commit into; with the header tables gone and every CLI command committing its own writes
  immediately, there's materially less hand-editing left needing a separate commit step. Remaining
  hand edits are your own `git commit` when you want one — no framework ceremony for it.
- **`flo-capture` / transcript mining.** Cut, not replaced. See *Why this revision*.
- **The Claude Code interactive skill.** Retired. `~/.claude/skills/flo/` no longer has a job — the
  CLI doesn't need an interactive chat to run in, and doesn't benefit from one.

## Known risks

1. **`claude -p`'s permission model for the two headless calls needs a real decision, not a
   default.** The plan call should almost certainly be read-only-safe by construction (it's told
   not to execute), but the execute call needs write access to target repos and possibly to
   sensitive read paths (LogHub production logs). This wants a deliberate scoped permission mode,
   decided in the implementation plan — not inherited by accident from whatever the interactive
   session used to have.
2. **Repo inference from prose is unproven at scale.** One ticket, one repo found from one sentence,
   worked fine. A ticket touching three repos with sparser prose might not resolve as cleanly —
   worth watching, not worth building a structured fallback for until a real case proves it's
   needed.
3. **The y/n prompt assumes a human is watching in real time.** If `flo execute` is ever run from
   something other than an attended terminal (cron, CI), the prompt has no one to answer it. Out of
   scope for now — this design is for a person at a terminal, not unattended automation.
