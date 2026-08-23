## `/flo review`

**Scope this narrowly — it is a gate, not a design document.** Answer only: is this ready, what is
in, what is deferred, which repos and in what order, where will it hurt. **Do not read source to
design the implementation** — that is `execute`'s job, and doing it twice is what makes the pair
expensive. If you find yourself opening component files or checking an API's shape, you have left
review and started executing.

Delegate any fact-finding you do need to a **haiku subagent** returning a digest — "does repo X have
a registry entry", "how far is the branch behind" — never file contents.

A review that costs more than a few hundred tokens of exploration is doing execute's work.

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


## Log template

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
