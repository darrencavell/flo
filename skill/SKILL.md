---
name: flo
description: Chat memory and workflow for this machine, shared by Claude Code, Cursor and Codex. Use whenever the user says /flo, names a ticket id like PROJ-1234, asks to start/open/resume a piece of work, asks what was done or decided before, or works inside ~/Documents/flo. flo is a CLI; run it rather than reimplementing what it does.
---

# flo

**flo is a CLI.** `~/Documents/flo/bin/flo` does the file surgery, the `claude -p` calls and the
commits. Run it. `flo help` lists everything with examples. Reasons for each rule are in
`~/Documents/flo/DESIGN.md`; read it only when a rule seems arbitrary.

```
flo [-a <agent>] [-m <model>] [<NAME>] ["<anything>"]   read-only answer; plan + y/N + changes
flo new <NAME> ["<brief>"]      scaffold a chat (optional: flo <NAME> creates it too)
flo brief [<NAME>]              the chat's index, or a thread's list of chats
flo thread <CHAT> [<THREAD>]    show, set or clear (-) the thread a chat belongs to
flo related <CHAT> <OTHER>...   cross-reference chats, both ways
flo config [<key> <value>]      settings: agent (claude|cursor), model, summary_model, brain_model, data
flo sync [--daily|--backfill]   record a chat (hooks); daily pass (launchd); onboarding backfill
flo clip                        clipboard image into assets/, prints a reference
```

## Chats and threads

**One chat, one folder**, named `<slug>-<YYYYMMDD>`. Folders group by link, not by nesting: a chat
names its **thread**, and flo derives `workflows/_threads/<thread>.md` from them on every sync. A
thread is a ticket id (`PROJ-1234`) or a slug for work that keeps coming back
(`security-audit-findings`).

`flo brief <NAME>` takes either. On a thread it prints the chat list with one-line summaries, so
the cost stays flat however many chats it accrues; on a chat it prints that chat.

Code and data are separate repos. `~/Documents/flo` is the code; `flo config` prints where
`workflows/` live. Reads span every data root, writes go to the first.

## Resuming

Run `flo brief <NAME>` first. Its index is complete: open one older entry with
`sed -n 'A,Bp' context.md`, or one session by the path its entry gives — each transcript has a
`## Turns` table of line ranges at the top, so read one turn with `sed -n`. Never read
`context.md` or a transcript in full, and never traverse `trees/`.

## Invariants

1. **`context.md` belongs to flo and the user.** Never edit it by hand; flo appends entries. Use
   `flo thread` and `flo related` rather than writing the header links yourself.
2. **`workflows/_threads/` is derived.** Every sync regenerates it; edits there are lost.
3. **Sessions are recorded automatically** by the Stop hook. Do not write into `sessions/` or
   `workflows/_inbox/`, and do not tell the user to change where they start a chat.
4. **Private remotes only.** The data repos hold raw transcripts, credentials and PII included.
5. **Stop rather than guess.** Every change needs a human yes.
