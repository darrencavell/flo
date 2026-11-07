# flo: shared memory across agents

flo records every agent session into the chat it belongs to and keeps one record per chat
(`workflows/<chat>/context.md`). Code lives in `~/Documents/flo`; the chats themselves live in
whichever data repo this machine is configured for — `flo config` prints the paths. Sessions are
copied in automatically; you never write them.

**One chat, one folder.** A folder is named `<slug>-<YYYYMMDD>`. Folders about the same piece of
work name the same **thread** — a ticket id such as `PROJ-1234`, or a slug such as
`security-audit-findings`.

**When a piece of work is in play** (a ticket id in the request, a branch carrying one, or a cwd
under a `workflows/<chat>` folder), run this before anything else:

```
~/Documents/flo/bin/flo brief <NAME>
```

`<NAME>` is a thread or a single chat; flo works out which. On a thread it prints the list of chats
with a one-line summary each — open the one that looks relevant, then brief that. On a chat it
prints the chat's index and either its rolling "where this stands" block or its newest entries.

That index is complete. Open one older entry by its line range (`sed -n 'A,Bp' context.md`), or one
session transcript by the path its entry gives. Every transcript carries a `## Turns` table of line
ranges at the top, so read one turn with `sed -n` rather than reading the file — they run to
hundreds of thousands of tokens. Never read `context.md` or a transcript in full.

If the brief says there is no record yet, carry on: the first chat about it creates one.

Do not edit `context.md` by hand, and do not write into `sessions/` or `workflows/_threads/`
(derived, overwritten on every sync): flo owns them.
