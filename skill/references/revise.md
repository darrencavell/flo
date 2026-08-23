## `/flo revise <Rn>`

Aims capture at a requirement, so everything you say from then on is filed there — no guessing.

```bash
bin/flo-capture --target R1          # validates R1 exists, writes .capture-target
```

1. Take the id from the argument (`r1` and `R1` both work). **If none is given, ask** — do not infer
   from recency. Show the index so the choice is easy:
   `grep -n '^### R' requirements.md`
2. Run `flo-capture --target <Rn>`. It refuses an id that does not exist rather than creating one.
3. If the requirement was `done`, reopen it to `active` and bump `updated:`. **`done` is not
   terminal** — this is what makes standing work possible, such as a recurring "keep branch current
   with master".
4. Confirm the aim out loud: *"capturing into R1"*. A silent target is one that files your words
   somewhere you did not expect.
5. The hash has changed, so the next step is `review`. Say so.

Everything after that — your instructions, your answers to clarifying questions, the commands you
type — lands under `Rn` with a `##### <TIME>` heading, automatically, via the `Stop` hook. **That is
the point:** the requirement accumulates the reasoning that produced the solution, not just the
final statement of it.

The aim persists until another `revise` moves it. `execute` clears it when the requirement reaches
`done`, so stray input never lands in finished work.
