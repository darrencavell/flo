## Naming a unit

Folder names are a **short subject**, never a ticket id — a unit may have no ticket, gain one later,
or span several. Ticket ids live in `context.md`'s header table.

- kebab-case, **up to 5 words, 50 characters or fewer**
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
6. **If this session's cwd is not `$WF/<UNIT>`**, say so plainly and give the exact command —
   don't just flag it. A session can't relocate itself mid-run (see SKILL.md), so `Stop`-hook
   capture will silently write into the wrong project's transcript until they start a fresh one
   from the right place: `cd $WF/<UNIT> && claude`.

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
