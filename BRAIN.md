# flo: shared memory across agents

`~/Documents/flo` records every agent session (`sessions/`) and keeps one record per ticket
(`workflows/<ticket>/context.md`). Sessions are copied in automatically; you never write them.

**When a ticket is in play** (an id such as `PROJ-1234` in the request, a branch carrying one, or
a cwd under `~/Documents/flo/workflows/<ticket>`), run this before anything else:

```
~/Documents/flo/bin/flo brief <ticket>
```

It prints the ticket's index and its newest entries: where things stand. That index is complete.
Open one older entry by its line range, or one session transcript by the path its entry gives.
Never read `context.md`, `sessions/` or `journal/` in full.

If the brief says there is no record yet, carry on: the first chat about a ticket creates it.

Do not edit `context.md` by hand, and do not write into `sessions/` or `journal/`: flo owns them.
