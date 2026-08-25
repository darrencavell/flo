---
name: flo
version: 0.2.0
description: "Ticket and project workflow — scaffold a unit, add or revise requirements, review a plan, execute it, commit notes. Use whenever the user says /flo, names a ticket id like PROJ-1234 and asks to start/open/adopt it, asks to add or change a requirement, asks what the plan is or to review before proceeding, asks to execute or carry out the plan, says the result is not what they wanted, or asks to record context. Also use when the working directory is inside ~/Documents/flo/workflows/. Tracks context.md, requirements.md and iteration logs per unit."
---

# flo

**Load only the reference for the command you are running.** This file is read on every invocation;
the references are not. Reasons for every rule live in `~/Documents/flo/DESIGN.md` — read it only
when a rule seems arbitrary, never routinely.

| Argument | Read | Then |
|---|---|---|
| not a subcommand | `references/new.md` | scaffold or open that unit |
| `requirement [summary]` | `references/requirement.md` | add a requirement |
| `review` | `references/review.md` | readiness + plan → log |
| `execute` | `references/execute.md` | carry out the newest log |
| `revise <Rn>` | `references/revise.md` | aim capture, reopen it |
| `commit [message]` | `references/commit.md` | commit hand edits |

Subcommands win: those six words are always subcommands, never unit names.

## Layout

```
~/Documents/flo/            WF — a git repo, private remote only
  skill/ command/ repos/<slug>.md  bin/flo-capture
  workflows/<unit>/
    context.md  requirements.md    USER-OWNED
    logs/<ts>.md  assets/          yours
    trees/<repo-slug>/             worktrees, gitignored
```

## Invariants

1. **`context.md` and `requirements.md` belong to the user.** Change structure only — ids, status,
   dates, ordering. Never their prose. Exception: you may draft into an *empty* file (adoption).
2. **Report disagreement, never resolve it.** Propose a better headline; never edit theirs.
3. **Newest first** — requirements, dates within a requirement, times within a date.
4. **Everything the human says goes into `requirements.md`**, quoted with `>`, under the aimed
   requirement. `logs/` is yours: plans, findings, reasoning. This is automatic via the `Stop` hook.
5. **Commit only paths you wrote.** Never stage the user's unrelated edits.
6. **Private remote only. Never paste customer data, credentials or PII into a unit** —
   reference the case id and link. A unit file is a pointer, not a copy.
7. **Never store external documents.** Record url + `as-of` + `hash`.
8. **Stop rather than guess.** Every gate needs a human.

## Reading budget

The workflow is only worth its cost if reading stays bounded.

1. Survey with `grep -n '^### R' requirements.md`. **Never read the file to see what exists.**
2. Read only requirements that are not `done`, and only their **newest two** dated blocks.
3. **Newest log only.** Older logs are an archive, opened on demand.
4. Never traverse `trees/` — `find . -not -path '*/trees/*'`, `grep --exclude-dir=trees`.
5. **Delegate bulk retrieval to a haiku subagent** returning a digest, not file contents — git
   state, upstream diffs, "where is X defined". Keep judgement in the main model.
6. Write logs short: a 4–6 bullet **Summary** first; never restate unchanged readiness ("unchanged
   from `<log>`"); a passing check is one line, only failures get verbatim output; collapse a
   superseded review to its findings and delete its plan.

## Mechanics

```bash
WF=~/Documents/flo
TS=$(date -u +%Y%m%dT%H%M%SZ)                 # 20260821T084200Z — log filenames, UTC, sortable
DATE=$(date +%Y-%m-%d); TIME=$(date '+%I:%M %p %Z')
HASH=$(grep -v '^- status:' requirements.md | shasum -a 256 | cut -c1-12)
#     status lines excluded: execute flipping proposed->active must not invalidate its own hash
$WF/bin/flo-capture                            # automatic via the Stop hook
$WF/bin/flo-capture --target R1                # what `/flo revise R1` runs
```

Resolve the unit from: an explicit id, else the cwd if inside `workflows/<unit>/`, else the most
recently modified unit. If two are plausible, ask.

**One command per chat is the intended usage** — all state is on disk, so a fresh session costs only
this file plus one reference. If the cwd is not inside the unit, say so: capture is keyed on the
working directory and will silently record into the wrong project otherwise.

**A session cannot relocate itself.** Its `~/.claude/projects/<...>` transcript directory is fixed
at launch from the cwd `claude` was started in — no tool, hook, or slash command changes it
mid-session, and there is no relaunch/`--cwd` mechanism. So when the cwd isn't inside the unit
(freshly scaffolded or otherwise), don't just warn — give the exact command to run in a new
terminal: `cd ~/Documents/flo/workflows/<unit> && claude`. Capture will silently write into the
wrong project until they do.
