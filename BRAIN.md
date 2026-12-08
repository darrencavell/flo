# flo: shared memory across agents

flo records every agent session (Claude Code, Cursor, Codex, Antigravity) into a folder of its own. The
code lives wherever flo was cloned (`flo config home`); the records live in whichever data repo this
machine is configured for — `flo config` prints the paths. Sessions are copied in automatically; you never write them.

**One session, one folder**, at `workflows/<YYYYMMDD>-<HHMMSS>-<slug>-<sid8>/session.md`. Nothing groups
folders and nothing is routed. `workflows/INDEX.md` is one line per session, regenerated on every
sync.

**When a piece of work is in play** — a name, a repo, a ticket id, a topic the user says has come up
before — find what was already said about it before anything else:

```
flo brief <TERM>
```

`<TERM>` is matched as a case-insensitive substring of the whole index line, so a ticket id
(`PROJ-1234`), a repo name (`billing-portal`), or one word of a title all work. With no term it
prints the last two weeks. If a term is exactly a folder name, it briefs that one session.

What comes back is a list of index lines, each naming a folder. Open only the ones that look
relevant. Each holds a `session.md` whose `## Turns` table lists line ranges — read one turn with
`sed -n '<first>,<last>p' <the file>`.

**Never read `session.md` or `INDEX.md` in full.** A transcript runs to hundreds of thousands of
tokens, and the index grows with every session. Search the index, then read one turn.

If a brief finds nothing, that is a complete answer: nothing about it was recorded. Carry on — this
session becomes the first, and flo records it when it ends.

Do not edit `INDEX.md` (derived, overwritten on every sync) or write into `workflows/` by hand: flo
owns them.
