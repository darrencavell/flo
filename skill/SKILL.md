---
name: flo
version: 0.1.0
description: "Ticket workflow — scaffold a ticket, add or revise requirements, review a plan, execute it, commit notes. Use whenever the user says /flo, names a ticket id like PROJ-1234 or OPS-1203 and asks to start/open/scaffold/adopt it, asks to add or change a requirement, asks what the plan is or to review/verify before proceeding, asks to execute or carry out the plan, says the result is not what they wanted, asks to sync a branch with master as tracked work, or asks to record context or commit workflow notes. Also use when the working directory is inside ~/Documents/flo/workflows/. Tracks context.md, requirements.md and iteration logs per ticket."
---

# workflow

Design rationale: `~/Documents/flo/workflows/DESIGN.md`. Read it when a decision here seems arbitrary —
every cut is recorded there with its reason, so do not reintroduce something it lists as a non-goal.

## Where things live

```
~/Documents/flo/workflows/              WF, a git repo, local only, never pushed
    repos/<slug>.md                repo registry — paths, checks, bootstrap
    <TICKET-ID>/
        context.md                 USER-OWNED
        requirements.md            USER-OWNED
        logs/<ts>.md               YOURS
        assets/                    on demand
        trees/<repo-slug>/         on demand, gitignored
```

## Invariants — never break these

1. **Ownership.** `context.md` and `requirements.md` belong to the user. You may change *structure*
   only: ids, status fields, dates, ordering. **Never rewrite their prose.** Your plans, findings and
   reasoning go in `logs/`.
   *One exception:* you may draft into a file that is **empty** (adoption). Never into a non-empty one.
2. **Disagreement is reported, not resolved.** If a requirement is vague, contradictory or drifted,
   say so in the log. You may *propose* a better headline; you may not edit theirs.
3. **Newest first**, at every level — requirements, then dates within a requirement, then times.
4. **Never read a whole requirements file to find something.** Use the index:
   `grep -n '^### R' requirements.md`
5. **Commit only the paths you wrote.** Never stage the user's unrelated edits.
6. **Private remote only, and never paste sensitive data.** This repo may sync to a *private*
   remote so a new machine can restore it — never a public one. Regardless of remote: **never paste
   raw customer data, credentials, or PII into a ticket file.** Reference the case id and
   link to the source system instead. A ticket file is a pointer, not a copy.
7. **Never store external documents.** Record url + `as-of` + `hash`. Link, never copy.
8. **Stop rather than guess.** Every gate needs a human. If you cannot reach one, stop.
9. **Everything the human says goes into `requirements.md`, quoted, before you act on it.** Their
   commands, their answers to your clarifying questions, their corrections — all of it, verbatim,
   under a `##### <TIME>` heading inside the requirement it concerns. Quote with `>` so authorship
   is unmistakable; your interpretation goes underneath, never inside the quote.

   `logs/` is **yours** — your plans, findings and reasoning. Do not file the human's words there.
   Chat is not durable; `requirements.md` is the record of what they actually asked for.

   If it relates to no existing requirement, it is new scope: assign the next `R` id.

## Naming a unit

Folder names are a **short subject**, never a ticket id — a unit may have no ticket, gain one later,
or span several. Ticket ids live in `context.md`'s header table.

- kebab-case, **2-4 words, 32 characters or fewer**
- a **noun phrase naming the subject**, not the action taken and not its status
- unique within `workflows/`, and stable — renaming breaks worktree registrations (repair with
  `git worktree repair <new-path>` from each parent repo)

| Good | Why |
|---|---|
| `multi-currency-overview` | names the subject, reads years later |
| `apsara-db`, `cassandra-eval` | research units, no ticket at all |
| `export-retry-backoff` | specific enough to distinguish from neighbours |

| Bad | Why |
|---|---|
| `PROJ-1876` | an id is not a subject; belongs in `context.md` |
| `fix-the-dropdown` | names the action, which changes every iteration |
| `overview-wip` | encodes status, which the requirement fields already track |
| `multi-currency-selection-on-the-overview-page` | too long to type or scan |

## Reading budget

This workflow is only worth its token cost if reading stays bounded. In order:

1. **Survey with the index, never the file.** `grep -n '^### R' requirements.md` is the only way to
   see what requirements exist.
2. **Read only requirements that are not `done`**, and within one, only its **newest two** dated
   blocks unless the older history is genuinely in question. A long-running requirement accumulates
   many passes; the recent ones carry the live intent.
3. **Read only the newest log.** Older logs are an archive, opened on demand — never swept.
   Keep them worth re-reading by writing them short in the first place:
   - open with a **Summary**: what shipped, what deferred, what was decided, what blocked. Four to
     six bullets. This is the part a later iteration actually reads.
   - **never restate unchanged readiness findings** — write "unchanged from `<log>`" and list only
     what moved.
   - a check that passed is **one line** (`npm run lint — passed`). Only failures get verbatim
     output, because only failures get re-read.
   - when a review is superseded before it runs, **collapse it** to why it was superseded plus the
     findings worth keeping, and delete the plan. A plan written against requirement text that no
     longer exists describes work nobody intended.
4. **Never traverse into `trees/`.** `find . -not -path '*/trees/*'`, `grep --exclude-dir=trees`.
5. **Delegate bulk retrieval to a cheap subagent.** Fact-gathering that returns a digest — git state,
   upstream diffs, "where is X defined", log archaeology — goes to a **haiku** subagent that reports
   findings, not file contents. Keep judgement (readiness, planning, resolving competing intent) in
   the main model. The gathering is bulk and mechanical; the judgement is the part worth paying for.

## Mechanics

```bash
WF=~/Documents/workflow
TS=$(date -u +%Y%m%dT%H%M%SZ)                    # 20260821T084200Z — log filenames, UTC
DATE=$(date +%Y-%m-%d)                          # 2026-08-21             — #### headings
TIME=$(date '+%I:%M %p %Z')             # 03:42 PM GMT+7   — ##### headings
HASH=$(grep -v '^- status:' requirements.md | shasum -a 256 | cut -c1-12)
bin/flo-capture                  # runs automatically via the Stop hook; safe to run by hand
bin/flo-capture --target R1      # aim it (this is what `/flo revise R1` does)
#     ^ status lines are EXCLUDED on purpose. The hash detects the USER changing scope. Including
#       status/updated made `execute` invalidate its own hash by flipping proposed->active, forcing
#       a spurious re-review. Verified: a status flip leaves the hash stable, a body edit moves it.
INDEX=$(grep -n '^### R' requirements.md)        # the only way to survey requirements

# ALWAYS exclude trees/ when traversing. A unit with a worktree holds 1.4 GB; `find .` without
# this returns megabytes of a checkout you did not want to read.
#   find . -type f -not -path '*/trees/*'
#   grep -r --exclude-dir=trees ...
```

Resolve the unit from, in order: an explicit id in the command, the current directory if inside
`<ID>/`, or the most recently modified unit. If two are plausible, ask.

**Not everything is a ticket.** A unit is any tracked thread of work or thinking — a feature, a bug,
an incident, a support case, a research topic, a brainstorm. The structure is identical; a research
unit simply has requirements like `R1 · Understand how the router service routes exports`, which reach `done` the
same way a feature does. A unit whose `requirements.md` stays empty and whose `context.md` does all
the work is a perfectly good note.

**Cross-links.** Any file may reference another unit as `[[slug]]`. Backlinks are
`grep -rl '\[\[<slug>\]\]' .`. Convention only — no machinery, and links to units that do not
exist yet are fine; they mark something worth writing later.

## Dispatch

**Subcommands win.** If the first argument is exactly `requirement`, `review`, `execute`, `revise`
or `commit`, it is that subcommand. Anything else is a **unit id** — either a ticket id
(`PROJ-1987`) or a kebab-case slug for work with no ticket (`export-routing`,
`export-retry-ideas`). A unit therefore may not be named after a subcommand.

| Argument | Command |
|---|---|
| not a subcommand below | scaffold or open that unit |
| `requirement [summary]` | add a requirement |
| `review` | readiness + plan → log |
| `execute` | carry out the newest log |
| `revise <Rn>` | aim capture at that requirement and reopen it |
| `commit [message]` | commit the user's hand edits |

---

## `/flo <UNIT>` — a ticket id or a slug

1. If `$WF/<TICKET>/` exists, report its state and stop: requirement counts by status from
   the index, the newest log, and whether its hash still matches.
2. Otherwise create `context.md`, `requirements.md`, `logs/` from the templates below.
3. **Adoption.** Check whether the ticket already has history — a branch named `<TICKET>` in any
   registered repo. If so, offer to draft `context.md` from what is actually readable:
   - `git log --oneline`, branch age, `git rev-list --left-right --count origin/<upstream>...<branch>`
   - merge cadence and conflict composition (replay past merges in a throwaway worktree if useful)
   - `git log --format=%an` for collaborators who push
   - the repo's own conventions docs, and any spec URL the user supplies
   Drafted requirements get `status: proposed` and `drafted-by: adopt`. **`review` must refuse to
   plan against them until the user confirms each one** — an inferred requirement reads as
   authoritative while being nobody's decision.
4. Commit: `git -C $WF add <UNIT> && git commit -m "scaffold <UNIT>"`
5. Tell the user which files to fill in.

## `/flo requirement [summary]`

1. `grep -n '^### R' requirements.md` for the index. **Do not read the file.**
2. If a headline looks close to `[summary]`, show it and ask: new scope, or a revision of that one?
   If a revision, hand off to `revise`.
3. Next id = highest `R<n>` + 1. Ids are monotonic, never reused, never renumbered.
4. Prepend the block immediately after the file header, using `[summary]` **verbatim** as the
   headline. Status `proposed`. Leave the body empty — it is the user's to write.
5. **Normalise:** reconcile hand edits — missing fields, wrong ordering, absent statuses. Reorder
   newest-first. **Leave all prose exactly as written.**
6. Commit `requirements.md` with a plain description: `add R7 <summary>`
7. Tell the user the block is ready for their body.

## `/flo review`

Writes a log. Changes nothing else. Never executes.

1. Read `context.md` and the requirements that are **not `done`** — those are the scope. Finished
   work is never re-proposed.
2. **Readiness**, reported first:
   - requirements with no headline, or too vague to check
   - pairs that contradict
   - references to context that is not there
   - external sources whose `hash` no longer matches — re-fetch and diff
   - anything `drafted-by: adopt` that the user has not confirmed
3. **Plan what is ready.** Defer what is not, and say why. One vague requirement must not block four
   good ones.
4. `mkdir -p logs` (git does not track empty directories, so it may be absent on a fresh clone),
   then write `logs/$TS.md` from the template. Record `requirements-hash: $HASH`.
5. Commit the log: `review <ids>`. If the previous log has an empty `outcome` — it was reviewed but
   never executed — set its `outcome: superseded` first, so an un-run plan is not mistaken for one
   still awaiting execution.
6. Present readiness and plan. **Stop.** The user typing `execute` is the approval — there is no
   approve step and no status to set.

## `/flo execute`

1. Newest log in `logs/`. Refuse if there is none — nothing may run without a review.
2. Recompute `$HASH`. **If it differs from the log's `requirements-hash`, stop** and tell the user to
   re-run `review`. Requirements moved since the plan was written.
3. Create a rollback ref per touched repo, per its registry entry. Record it in the log.
4. Move the requirements being worked to `active`.
5. Do the work. **At any decision the plan did not settle — competing intent, an ambiguous
   conflict — stop and ask**, with a recommendation and your reasoning. Append each decision and its
   reasoning to the log as you go.
6. Run the checks from each touched repo's registry entry. Append **real output**, not a summary.
   One red repo holds the whole iteration.
7. **End at a local commit in the repo, with the diff shown. Do not push. Do not open an MR.**
8. Requirements delivered → `done`, and delete `.capture-target` if it pointed at one of them, so
   later input does not land in finished work. Anything unfinished stays `active` for the next pass.
9. Set the log's `outcome`, append the commit sha and rollback ref, commit the log.

A hold at any point: apply the rollback ref, set `outcome: abandoned`, **keep every finding.** An
abandoned iteration is a record, not a deletion.

## `/flo revise <Rn>`

Aims capture at a requirement, so everything you say from then on is filed there — no guessing.

```bash
bin/flo-capture --target R1          # validates R1 exists, writes .capture-target
```

1. Take the id from the argument (`r1` and `R1` both work). **If none is given, ask** — do not infer
   from recency. Show the index so the choice is easy:
   `grep -n '^### R' requirements.md`
2. Run `flo-capture --target <Rn>`. It refuses an id that does not exist rather than creating one.
3. If the requirement was `done`, reopen it to `active` and bump `updated:`. **`done` is not
   terminal** — this is what makes standing work possible, such as a recurring "keep branch current
   with master".
4. Confirm the aim out loud: *"capturing into R1"*. A silent target is one that files your words
   somewhere you did not expect.
5. The hash has changed, so the next step is `review`. Say so.

Everything after that — your instructions, your answers to clarifying questions, the commands you
type — lands under `Rn` with a `##### <TIME>` heading, automatically, via the `Stop` hook. **That is
the point:** the requirement accumulates the reasoning that produced the solution, not just the
final statement of it.

The aim persists until another `revise` moves it. `execute` clears it when the requirement reaches
`done`, so stray input never lands in finished work.

## `/flo commit [message]`

Commits the user's hand edits to `context.md` / `requirements.md` with `[message]` **verbatim**.
No type vocabulary — DESIGN.md records that two were tried and both cut. If no message is given,
show the diff and ask for one.

---

## Templates

### `context.md`

```markdown
# Context — <TICKET>

## Repositories
| slug | branch | role |
|---|---|---|
| <slug> | <branch> | primary |

## Collaborators pushing these branches
-

## Contracts
API shapes, feature flags, environments.

<!-- Dated entries below, newest first. Background, decisions and why, links, screenshots
     (assets/), people to ask, dead ends already explored. -->

## <DATE>
```

### `requirements.md`

```markdown
# Requirements — <TICKET>

<!-- Newest first. /flo requirement prepends here. Status is edited in place; the date heading
     is when the requirement was added. Bodies are yours — links, images, examples. -->

### R1 · <headline: one checkable statement>
- status: proposed · added: <DATE> · updated: <DATE>

<body goes here, directly under the status line — links, steps, images in assets/, examples>
```

**No date heading on the initial body.** The requirement's own content is not a revision, and
scaffolding empty `#### <DATE>` / `##### <TIME>` headings just leaves dangling cruft the user has to
write around. Timestamped headings are added by `revise`, and only by `revise`:

```markdown
### R1 · <headline>
- status: active · added: 2026-08-21 · updated: 2026-08-23

<original body, untouched>

#### 2026-08-23

##### 09:14 AM GMT+7
What was wrong and what is wanted instead.
```

With an external source, add: `- source: <url> · as-of: <DATE> · hash: <hash>`

### `logs/<ts>.md`

```markdown
---
local: 2026-08-21 03:42 PM GMT+7
skill-version: 0.1.0
requirements: [R2, R3]
requirements-hash: <hash>
repos: [<slug>]
interval-since-last: <Nd>
outcome:
---

# <one-line title>

## Plan
Readiness findings. What is in. What is deferred, and why. Risk and known hotspots.

## Execution
Decisions taken and the reasoning for each.

## Checks
Real command output.

## Outcome
Commit sha, rollback ref, requirement statuses.
```

Never edit a log once `outcome` is set. Iteration nine reading what iteration eight decided is the
whole point of keeping them.

`interval-since-last` is recorded because iteration cost grows super-linearly with the gap — measured,
not assumed. It is an observation, not a target.
