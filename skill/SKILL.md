---
name: flo
description: Chat memory for this machine, shared by Claude Code, Cursor, Codex and Antigravity. Use whenever the user says /flo, asks what was done or decided before, asks to resume or open a piece of work, names a ticket id, repo or topic that may have come up before, or works inside flo's own code repo. flo is a CLI; run it rather than reimplementing what it does.
---

# flo

**flo is a CLI.** `flo` (on PATH after install) does the file surgery, the model call and the commits.
Run it. `flo help` lists everything with examples. Reasons for each rule are in
`DESIGN.md` in the code repo (`flo config home` prints where); read it only when a rule seems arbitrary.

```
flo brief [<TERM>]              what was recorded about it; no term: the last two weeks
flo sync [--daily|--backfill]   record a session (hooks); daily pass (launchd); onboarding
flo config [<key> <value>]      settings: agent (claude|cursor), model, summary_model, read, write
flo redact --check [<PATH>]     report credentials in the archive, changing nothing
flo migrate [--apply]           one-time conversion from the old one-folder-per-chat layout
```

## One session, one folder

`workflows/<YYYYMMDD>-<HHMMSS>-<slug>-<sid8>/session.md`. The date sorts it, the slug comes from the
session's own title, the id makes it unique. **Nothing groups folders and nothing is routed** —
there is no thread, no inbox, and no ticket-id rule. A ticket id is a detail inside a transcript,
not a way to organise one.

`workflows/INDEX.md` is one line per session — date, folder, title, summary — regenerated from the
folders on every sync.

Code and data are separate repos. The code is wherever flo was cloned (`flo config home`); `flo config` prints the data roots.
Reads span every root in `read`; everything is recorded into the single `write` root.

## Finding what was said before

```
flo brief <TERM>
```

`<TERM>` matches as a case-insensitive substring of the whole index line, so a ticket id
(`PROJ-1234`), a repo name (`billing-portal`) or one word of a title all work. A term that is
exactly a folder name briefs that one session instead.

You get back index lines, each naming a folder. Open only the ones that look relevant: each holds a
`session.md` whose `## Turns` table lists line ranges, so read one turn with
`sed -n '<first>,<last>p' <the file>`.

If nothing matches, that is a complete answer — nothing about it was recorded. Say so and carry on.

## Invariants

1. **Never read `session.md` or `INDEX.md` in full.** A transcript runs to hundreds of thousands of
   tokens; the index is ~15k at 400 sessions. Search the index, then read one turn by its range.
2. **`INDEX.md` is derived.** Every sync regenerates it; edits there are lost.
3. **Sessions are recorded automatically** by the Stop hook. Never write into `workflows/` by hand,
   and do not tell the user to change where they start a chat — capture is passive by design.
4. **Private remotes only.** The data repos hold raw transcripts; redaction catches credentials, not
   names or PII.
5. **`flo migrate` is a hard cutover.** It renames every folder in a repo. Dry-run it first, and
   never run `--apply` without the user saying yes.
