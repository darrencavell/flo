---
name: flo
description: Ticket memory and workflow for this machine, shared by Claude Code, Cursor and Codex. Use whenever the user says /flo, names a ticket id like PROJ-1234, asks to start/open/resume a ticket, asks what was done or decided on a ticket before, or works inside ~/Documents/flo. flo is a CLI; run it rather than reimplementing what it does.
---

# flo

**flo is a CLI.** `~/Documents/flo/bin/flo` does the file surgery, the `claude -p` calls and the
commits. Run it. `flo help` lists everything with examples. Reasons for each rule are in
`~/Documents/flo/DESIGN.md`; read it only when a rule seems arbitrary.

```
flo [-a <agent>] [-m <model>] [<NAME>] ["<anything>"]   read-only answer; plan + y/N + changes
flo new <NAME> ["<brief>"]      scaffold a ticket (optional: flo <NAME> creates it too)
flo brief [<NAME>]              the ticket's index and newest entries
flo config [<key> <value>]      settings: agent (claude|cursor), model, summary_model, brain_model
flo sync [--daily|--backfill]   record a chat (hooks); daily pass (launchd); onboarding backfill
flo clip                        clipboard image into assets/, prints a reference
```

A ticket `<NAME>` is an id (`PROJ-1234`) or any name the user picks
(`billing-portal-migration`). `ask` and `do` are retired: both are `flo "<text>"` now. Say so if asked for them.

## Resuming a ticket

Run `flo brief <TICKET>` first. Its index is complete: open one older entry with
`sed -n 'A,Bp' context.md`, or one session by the path its entry gives. Never read `context.md`,
`sessions/` in full, and never traverse `trees/`.

## Invariants

1. **`context.md` belongs to flo and the user.** Never edit it by hand; flo appends entries.
2. **Sessions are recorded automatically** by the Stop hook. Do not write into `sessions/` or
   `workflows/_inbox/`, and do not tell the user to change where they start a chat.
3. **Private remote only.** The repo holds raw transcripts, credentials and PII included.
4. **Stop rather than guess.** Every change needs a human yes.
