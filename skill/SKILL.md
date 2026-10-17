---
name: flo
version: 0.3.0
description: "Ticket workflow for this machine — three verbs (new, ask, do), one record file per ticket. Use whenever the user says /flo, names a ticket id like PROJ-1234 and asks to start/open/adopt it, asks a question about a ticket in flight, asks to carry work out, or asks to record context. Also use when the working directory is inside ~/Documents/flo/workflows/. The framework is a CLI: prefer running it over reimplementing what it does."
---

# flo

**flo is a CLI, not a procedure you carry out.** `~/Documents/flo/bin/flo` does the file surgery,
the `claude -p` calls, the prompt assembly and the commits. Run it. Reasons for every rule are in
`~/Documents/flo/DESIGN.md` — read it only when a rule seems arbitrary, never routinely.

```
flo new <TICKET> ["<brief>"]    scaffold + first note; prints the path (the shell fn cd's there)
flo ask ["<question>"]          read-only investigation -> answer into context.md
flo do ["<what to do>"]         plan -> human y/N -> edits, checks, commits per repo
flo clip                        print a reference to the clipboard image, saved into assets/
```

Omit the quoted text and it opens `$EDITOR` (no shell quoting, no `dquote>`); a new image on the
clipboard is attached automatically. `FLO_MODEL=opus` picks the model, `FLO_VERBOSE=0` clips the
terminal echo.

## Layout

```
~/Documents/flo/
  bin/flo  bin/flo-capture  bin/flo-migrate   skill/ command/ repos/<slug>.md
  workflows/<TICKET>/
    context.md          THE record — every ask and what came back. USER-OWNED
    logs/<ts>.md        one per `do`      logs/<ts>.trace.log   raw run, gitignored
    assets/             pasted screenshots        trees/<slug>/  worktrees, gitignored
```

There is no `requirements.md` and no `Rn` id. Both were deleted — the measurement is in DESIGN.md.
If you find one in a ticket, run `bin/flo-migrate <ticket>`; do not hand-write one back.

## Invariants

1. **`context.md` belongs to the user.** Append entries; never rewrite their prose.
2. **Report disagreement, never resolve it.** Propose a better headline; never edit theirs.
3. **Newest first** — dates in the file, entries within a date.
4. **Every entry heading carries its own summary** (`### <time> · <verb> · <summary>`). That heading
   is the index the CLI's preambles are built from, so never write an entry without one.
5. **Commit only paths you wrote.** Never stage the user's unrelated edits.
6. **Private remote only. Never paste customer data, credentials or PII into a ticket** —
   reference the case id and link. A ticket file is a pointer, not a copy.
7. **Never store external documents.** Record url + `as-of` + `hash`.
8. **Stop rather than guess.** Every gate needs a human.

## Reading budget

1. Survey with `grep -n '^### ' context.md`. **Never read the file to see what it holds** — every
   entry has a line in that index, with the line number to expand it: `sed -n 'A,Bp' context.md`.
2. **Newest entries only**, unless the question reaches back to earlier work.
3. **Newest log only.** Older logs are an archive, opened on demand.
4. Never traverse `trees/` — `grep --exclude-dir=trees`, `find . -not -path '*/trees/*'`.
5. **Delegate bulk retrieval to a haiku subagent** returning a digest, not file contents — git
   state, upstream diffs, "where is X defined". Keep judgement in the main model: a confident wrong
   premise from a cheap summariser is paid for twice.

## When you are in a ticket folder

The Stop hook runs `bin/flo-capture`, which appends the human's turns to `context.md` as `note`
entries. It skips flo's own `claude -p` prompts (they carry a `[flo]` marker) — otherwise a
preamble gets captured back into the file it was built from.

A session cannot relocate itself: its transcript directory is fixed at launch from the cwd. So when
the cwd is not inside the ticket, don't just warn — give the exact command:
`cd ~/Documents/flo/workflows/<ticket> && claude`. Capture writes into the wrong project until then.
