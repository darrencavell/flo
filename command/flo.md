---
description: Ticket workflow — new, ask, do (three verbs, one record file per ticket)
argument-hint: <TICKET-ID> | ask [question] | do [what to do]
---

Invoke the `flo` skill via the Skill tool, passing this argument string verbatim:

$ARGUMENTS

**flo is a CLI.** The skill's job is to tell you which command to run; run it rather than
reimplementing its file surgery. Dispatch: a token matching `^[A-Z][A-Z0-9]+-[0-9]+$` is a ticket
(`flo new`, or `cd` into it if it exists); otherwise it is `ask` or `do`.

`requirement`, `review`, `revise` and `commit` no longer exist — say so and offer `ask` or `do`
instead of improvising the old behaviour.

**Act, do not narrate.** Run the command, then report what changed in a few lines — paths, and the
single next step.

**If the argument string above is empty or appears literally as the characters `$ARGUMENTS`,** the
client did not substitute it. Say exactly that and ask which verb was meant. Do not guess.

Honour the skill's invariants without exception — in particular: never rewrite the user's prose in
`context.md`, never read the whole file when `grep -n '^### '` will do, commit only the paths you
wrote, and stop at every gate rather than proceeding on assumption.
