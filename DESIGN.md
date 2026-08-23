# Workflow — a human-in-the-loop iteration framework

**Status:** design, awaiting review
**Created:** 2026-08-21
**First instance:** `PROJ-1987` — measured data now lives in
`_repos/dashboard-web.md`

## Purpose

Carry a piece of work — a feature, a bug fix, an incident, a support case — through as many
iterations as it needs, over days or months, where each iteration is reviewed by a human, executed,
and recorded.

The framework is repo-agnostic and task-agnostic. Facts about a repository live in the repo
registry; facts about a piece of work live in its ticket folder.

## Three layers

| Layer | Lives in | Holds | Knows about |
|---|---|---|---|
| **Framework** | `~/.claude/skills/workflow/`, this document | the loop, the commands, the file formats | nothing about any repo |
| **Repo registry** | `_repos/<slug>.md` | checkout path, upstream, check commands, bootstrap | one repository |
| **Ticket** | `<TICKET>/` | context, requirements, iteration logs | one piece of work, across one or more repos |

A ticket references repos by slug. A command reads all three layers and writes only to the ticket.

## Layout

```
~/Documents/workflows/                 the repo — several units in flight at once
    _skill/SKILL.md                    the procedure  -> ~/.claude/skills/workflow
    _command/workflow.md               the slash command (CLI only)
    _repos/<slug>.md                   repo registry
    _install.sh
    DESIGN.md  README.md

    PROJ-1876/                      a unit — ticket, incident, research, brainstorm
        context.md                     yours
        requirements.md                yours
        logs/<ts>.md                   mine, one per iteration
        assets/                        on demand — pasted screenshots, diagrams
        trees/<repo-slug>/             on demand — gitignored, never committed
    export-routing/                    a unit with no ticket id
```

**Units live at the repo root; system directories carry a `_` prefix** so they sort first and read
as "not a unit". There is no container directory: a word that had to describe both a five-month
epic and a research note was renamed twice (`epics/` -> `tickets/` -> `notes/`) before the honest
conclusion — the repo is the container, and each subfolder is one workflow.

**Tickets are top level, not nested under a repo.** A ticket can span repositories — a backend and a
frontend shipped together is the normal case — so nesting under one slug would be false as soon as
a second repo joins.

## Who writes what

The single most important boundary in this design, because it is what makes the framework safe to
hand real intent to.

| File | Written by | I may change |
|---|---|---|
| `requirements.md` | **you** | structure only — id, status, dates, ordering. Never your prose |
| `context.md` | **you** | nothing |
| `logs/` | **me** | everything |

**Your words are the source of truth for intent; my log is the source of truth for
interpretation.** When I think a requirement is vague, contradicts another, or has drifted from its
source, I do not fix it — `review` reports it and you decide whether to `revise`. I may *propose* a
clearer headline in the log for you to accept or ignore, never edit one silently.

A disagreement between us therefore shows up as two files that differ, rather than being resolved by
whoever wrote last. The headline passed to `/workflow requirement` is written verbatim.

**One exception, for adoption: I may draft into an empty file; I may never rewrite a non-empty one.**
When a ticket is adopted there is no prose of yours to damage, so the rule survives intact from the
first edit onward.

## Newest first, grouped by requirement

`requirements.md` is grouped by **requirement**, not by date — all activity on `R2` sits together,
which is how it actually gets read. Newest first at every level: requirements, then dates within a
requirement, then times within a date.

```markdown
### R2 · Support local docker compose OPD Web for Remittance License
- status: active · added: 2026-08-18 · updated: 2026-08-21
- source: <url> · as-of: 2026-08-18 · hash: a1b2c3d4

#### 2026-08-21

##### 11:53 AM GMT+7
Latest revision — what was wrong, what is wanted instead.

##### 10:27 AM GMT+7
An earlier pass the same day.

#### 2026-08-18

##### 08:13 PM GMT+7
The original body. Links, screenshots in assets/, edge cases, examples.

### R1 · Update copy writing to transfer
- status: done · added: 2026-08-18 · updated: 2026-08-21
...
```

Because every headline is a `### RXXX · …` line, **`grep '^### R'` yields the complete
id-and-headline index** in a few hundred tokens no matter how long the file grows. That index is
what makes duplicate detection possible without reading the file, and what keeps token cost flat as
a ticket ages.

`context.md` follows the same shape: a stable header, then dated entries newest first.

Dated headings show what was **added or revised, and when**. Git history shows what was **edited** —
a status flipping, a correction, a typo. Different questions, both answered.

### Status
`proposed` / `active` / `done` / `dropped`, held in the field under the headline.

**`done` is not terminal.** A `revise` on a finished requirement reopens it to `active`, which is
what makes standing work possible — see below.

**Scope is every requirement that is not `done`.** Finished work is never re-proposed, so an
iteration stays proportional to what changed rather than to the size of the ticket.

### Standing requirements
Recurring work — keeping a branch current, a periodic audit — is one requirement that is reopened
rather than a new id each time:

```
R3 · Keep branch current with master    status: done     <- resting, out of scope
    /workflow revise "sync with master" status: active   <- reopened, now in scope
    review -> execute                   status: done     <- resting again
```

Its dated blocks become the history of every sync, with the gaps visible. No special case in the
rules: a standing requirement is simply out of scope until you reopen it.

## Commands

One skill at `~/.claude/skills/workflow/SKILL.md`, dispatching on the first argument.

### `/workflow <TICKET>`
Scaffolds the ticket folder, or opens an existing one. An argument matching
`^[A-Z][A-Z0-9]+-[0-9]+$` is a ticket id; anything else is a subcommand, so the two never collide.

Creates `context.md`, `requirements.md` and `logs/`. `assets/` and `trees/` appear when needed.

**Adoption.** Work that predates this framework is the normal case, not the exception — a branch
months old with its own history. When the ticket already has a branch in a registered repo, the
command offers to draft `context.md` from what it can actually read: branch age and divergence,
merge cadence, conflict composition, collaborators who push, the repo's own conventions and check
commands, and any spec URL you hand it.

Drafted requirements land as `status: proposed` with a `drafted-by: adopt` marker. **`review`
refuses to plan against them until you confirm each one.** Inferred requirements read as
authoritative while being nobody's decision; without that refusal I would build against scope I
invented and then cite it as yours.

### `/workflow requirement [summary]`
Prepends a requirement block: next id, your summary as the headline verbatim, `status: proposed`,
today's date and time headings. Then stops — the body is yours, and takes links, urls, pasted
images, whatever the requirement needs.

Before assigning an id it greps the headline index and, if something looks close, shows it and asks
whether this is new scope or a revision of that requirement.

Every invocation also **normalises** the file: reconciles hand edits, fills missing fields, keeps
ids monotonic and ordering newest-first, leaves your prose alone. Editing by hand is expected. It
never rejects your edit.

Normalising rewrites a file you own, so it commits its own result — a bad normalise is recoverable
with `git revert`, not just detectable.

### `/workflow review`
Lays out what it has and what it plans to do. Writes a log; changes nothing else.

Reports readiness first — requirements with no headline, statements too vague to check, pairs that
contradict, references to context that is not there, external sources whose hash has drifted. Then
the plan **for what is ready**, listing what it defers and why. One vague requirement does not block
four good ones.

Runs when only requirements changed, when only context changed, or both.

Writes `logs/<ISO-timestamp>.md` with the findings, the plan, the requirement ids, the repos and
their order if dependent, and a `requirements-hash` of the file as it stood.

### `/workflow execute`
Carries out the newest log's plan. **Invoking it is the agreement** — there is no separate approval
step and no status to keep in sync; the command you type is the decision.

Refuses if there is no review log to execute, or if `requirements.md` no longer matches that log's
`requirements-hash`. The first refusal keeps the review mandatory without a state machine to
enforce it.

The hash refusal is what wires `revise` back into the loop: a revision changes the file, the hash
stops matching, and `execute` sends you through `review` again. One rule instead of a special case.
Re-running `review` supersedes the previous plan, since the newest log is the one that counts.

Stops for judgement calls, runs the checks from each touched repo's registry entry, and **ends at a
local commit with the diff shown**. It does not push and does not open an MR — those are
outward-facing and get their own explicit yes.

Requirements it delivered move to `done`. Anything it could not finish stays `active` for the next
pass, so a half-successful iteration needs no ceremony.

### `/workflow commit [message]`
Commits your hand edits to `context.md` and `requirements.md`, with the message you supply verbatim.
Editing these files directly is a premise of the design, so those changes need a home that no command
would otherwise give them.

There is **no commit-type vocabulary.** Write whatever message you like — a conventional prefix if
you want one, a plain sentence if you do not. The framework neither defines nor validates a format,
because the commands already know what they changed and a taxonomy would only add a lookup step.

Every other command **commits its own writes** with a plain one-line description of what it did —
`add R7 support local docker compose`. This is what makes every state recoverable: a bad normalise is
a `git revert` away rather than a loss. A command commits only the paths it wrote, never your
unrelated edits sitting alongside them.

**Local only, no remote.** This folder accumulates branch names, collaborator names and internal
document links.

### `/workflow revise`
For when the result does not meet expectation, or when standing work comes due. Adds a timestamped
heading inside the relevant requirement's own section, where you write what is wrong or what you now
want. Reopens a `done` requirement to `active`.

Kept separate from `requirement` because the distinction matters when reading history later: a new
`RXXX` is new scope, a revision is the same scope re-aimed. Both are dated, so the record shows how
many passes a requirement actually took.

Changes the hash, so the next step is `review`.

## The loop

```
/workflow PROJ-1987            create the ticket
        |
/workflow requirement [summary]   new scope; you write the body
        |
/workflow review                  readiness + plan for everything not done      <--+
        |                                                                          |
/workflow execute                 agreement; judgement calls, checks, commit       |
        |                         requirements -> active -> done                   |
        |                                                                          |
        +--- not satisfied, or standing work due? --> /workflow revise ------------+
                                                      (reopens, changes the hash)
```

Nothing advances without you typing the next command. A command that cannot reach a human stops.

Every command commits its own writes as it goes; `/workflow commit` picks up your hand edits. Undo
at any point is `git` on this folder, which is why nothing here needs a bespoke backup.

### Rollback
A rollback ref per touched repo, created before execution changes anything, named per that repo's
registry entry. Holding at any point applies it and keeps every finding in the log — an abandoned
iteration is a record, not a deletion.

## Ticket folder contract

### `context.md` — yours
A header, then dated entries, newest first.

Header holds what a newcomer needs first: the **repositories** this ticket touches with their branch
and role, who else pushes to them, and the technical contracts that matter — API response shapes,
feature flags, environments.

Dated entries hold everything you would otherwise have to remember: background, decisions and why,
links to specs and tickets, screenshots, people to ask, dead ends already explored. Free-form and
expected to accumulate. Images go in `assets/`.

This is the file that makes a ticket resumable after a month away, and the one a command reads to
understand *why* before proposing *what*.

### `requirements.md` — yours, scaffolded and normalised by `/workflow requirement`
Shape and rules as above. External sources are recorded as url, `as-of` and `hash` — **never the
document body.** Specs run to tens of kilobytes; copying one into a ticket folder does not scale and
goes stale invisibly. Drift is a hash mismatch, surfaced by `review`.

### `logs/<ts>.md` — mine, one per iteration
Timestamped `2026-08-21T14-30+0700` — sortable, explicit offset so local time is never ambiguous
later. Written by `review`, appended to by `execute`. One iteration's whole
story, top to bottom:

```markdown
---
skill-version: 0.1.0
requirements: [R2, R3]
requirements-hash: <hash>
repos: [dashboard-web]
interval-since-last: 10d
outcome: done | abandoned
---

# <one-line title>

## Plan        — readiness findings, what is in, what is deferred and why, risk
## Execution   — judgement calls and their reasoning
## Checks      — real command output
## Outcome     — commit, rollback ref, requirement statuses
```

`interval-since-last` is recorded because iteration cost grows super-linearly with the gap — measured
on the first instance, not assumed. An observation, not a target.

Logs are never edited once `outcome` is set. Iteration nine reading what iteration eight decided is
the entire value of keeping them.

### `assets/` — flat, named descriptively
Pasted screenshots and diagrams, referenced from the entry that needed them. **Not** date-foldered:
the referencing entry already carries the date, and git carries the history. External documents are
hashed and linked, never stored, so nothing large accumulates.

### `trees/<repo-slug>/`
A checkout for any repo that needs its own, so parallel tickets never force stash-and-rebuild. One
subdirectory per repo, however many the ticket links. Optional — a repo whose main checkout is already
on the right branch does not get one. Teardown removes the checkout, keeps the logs.

## Repo registry

`_repos/<slug>.md`, one per repository, slug matching the repository's own name:

- **checkout path**, written `~`-relative so it survives a machine change. Repositories live
  under `~/Documents/<repo>`
- remote and default upstream branch
- **check commands** and what a green result looks like
- **bootstrap** — how to make a new checkout runnable: gitignored files to seed, dependency install
  strategy, expected duration
- rollback ref naming convention
- repo-wide known hotspots, distinct from any one ticket's

Adding a repository means adding a sibling file. No framework change.

## One unit type

A ticket is a ticket. An epic spanning five months, a one-line copy fix, a Pilar support case and an
incident ticket all get the same folder under `<TICKET-ID>/`, because the only thing they
reliably share — and the only thing needed to name a folder — is an id.

There is no second vocabulary for support work. A requirement covers an investigation as readily as
a feature: `R4 · Explain why customer X's export failed on 2026-08-25` reaches `done` the same
way a feature does, and `ruled-out` is just `dropped`. A separate `cases/` tree with its own
`findings.md` was tried and cut — it doubled the surface to build in exchange for renaming a status.

**Nothing accommodates size.** Cost already scales with the work: a small fix is a two-line
`requirements.md` and one iteration. A size taxonomy would add a judgement call on every ticket and
return nothing.

## Multi-repo tickets

`context.md`'s header lists the repos. Consequences, all small by design:

- a plan names the repos it touches, and their order when one depends on another — backend merged
  before the frontend that calls it
- checks run per repo and report separately; one red repo holds the whole iteration
- a rollback ref per repo

## Phases

**Phase 1 — scaffolding.** `git init` this folder, `/workflow <TICKET>` with its adoption mode,
`/workflow requirement` and `/workflow commit`, plus the registry entry
for `dashboard-web`. Verified by scaffolding
`PROJ-1987` and you filling in real context and requirements by hand — the scaffold is only right
if it is comfortable to write into.

**Phase 2 — the loop.** `review`, `execute`, `revise`. Verified by one real iteration end to
end — a support ticket during on-call is as valid a first iteration as a sync.

**Phase 3 — repo-specific tooling, evidence-gated.** Only what a log proves is costing time.

**Phase 4 — generalise.** A second registry entry and a `_template/`, extracted from what the first
ticket actually used.


## Non-goals

- **`/workflow approve`.** Cut. Invoking `execute` conveys the agreement; a separate step added a
  state to keep in sync and bought nothing the hash rule and the log timestamps did not already give.
- **A commit-type vocabulary of any kind.** Tried the conventional-commit list, then a
  content-matched set of seven, and both were a lookup step serving a folder where the commands
  already know what they changed. You type your message; commands write a plain description.
- **A separate unit type for support work.** `cases/` with its own `findings.md` doubled the surface
  to build and amounted to renaming a status. One the repo root folder, one `requirements.md`.
- **`prompts.md` as a name.** A prompt is consumed; a requirement persists. "Prompt" names the
  delivery mechanism, applies equally to every file here, and carries no status — so it cannot hold
  the grep index or the state the rest of the design runs on.
- **A size taxonomy.** Small tickets are short files, not a different mode.
- **A separate adoption skill.** Adoption is a mode of `/workflow <TICKET>`. A skill per branch of an
  existing command is how a tool grows fourteen of them.
- **A public remote.** A *private* remote is supported so a new machine can restore the environment
  — see `README.md` and `_install.sh`. Ticket files must never contain raw customer data,
  credentials or PII regardless: reference the case id and link to the source system.
- **A ticket-level done state.** Cut. Requirement statuses answer it.
- **`/workflow finalize`.** Cut. `execute` completing is done; anything unfinished stays `active`.
- **`/workflow status`.** Cut. The top of each journal and the newest log already answer it.
- **Iteration types.** A `sync`/`feature`/`fix` enum sounded structured but nothing branched on it.
  The log's one-line title does the only real job it did, which was making history scannable.
- **A target cadence, or a declared integration strategy field.** Nothing read either. The measured
  interval belongs in the log; how a branch integrates is a fact for `context.md`, or scope for a
  requirement if it becomes contentious.
- **A separate id per recurring task.** Standing requirements are reopened, not re-created.
- **Rewriting your prose.** See *Who writes what*. Structure only, never wording.
- **Parsing intent from chat.** `requirement` takes a summary and scaffolds; you write the body.
- **Validating hand edits.** Normalise instead. A format a human cannot violate gets abandoned.
- **Storing external documents in ticket folders.** Hash and link.
- **Pushing or opening MRs.** `execute` ends at a local commit.
- **Autonomous iteration.** A command that cannot reach a human stops.

## Known risks

Nothing here blocks Phase 1; all five are things to watch rather than design further.

1. **`normalise` is the only command that rewrites a file you own.** Commits make it recoverable,
   but it should still stay conservative — reorder and fill fields, never restructure prose.
2. **Adopted requirements are inferences.** They are marked `drafted-by: adopt` and blocked from
   scope until confirmed, because the failure mode is quiet: I read a branch, guess at intent, and
   then treat my own guess as your requirement.
3. **`review`'s readiness check may produce noise.** "Too vague to check" is a judgement I will apply
   inconsistently, and a gate that cries wolf gets ignored, which silently removes the gate. If that
   happens in Phase 2, the fix is to narrow it to mechanical checks only — missing headline, hash
   drift, contradictory ids — and drop the opinion about vagueness.
4. **Time-critical work sits badly with a deliberate review gate.** During an incident, "here is my
   plan, approve it" is friction. The unit is generic, so an incident ticket can be tracked from day
   one, but the loop may want collapsing for that case — log written after the fact rather than
   before. Worth deciding from one real on-call ticket, not in advance.
5. **The scaffold is unproven against real writing.** Five drafts of design, zero lines of skill. The
   question Phase 1 exists to answer is whether `requirements.md` and `context.md` are comfortable to
   write into, and that cannot be settled on paper.
