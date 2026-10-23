---
description: Ticket memory and workflow. flo [<TICKET>] "<anything>" | new | brief | help
argument-hint: [<TICKET>] [text] | new <TICKET> | brief [<TICKET>] | help
---

Invoke the `flo` skill via the Skill tool, passing this argument string verbatim:

$ARGUMENTS

**flo is a CLI.** Run `~/Documents/flo/bin/flo` with these arguments rather than reimplementing
it. A bare ticket id with no text means resume it: run `flo brief <TICKET>` and summarise where
things stand in a few lines. `ask`, `do`, `requirement`, `review`, `revise` and `commit` are
retired; say so and offer `flo "<text>"`.

**If the argument string is empty or is literally `$ARGUMENTS`**, run `flo help` and ask what the
user wants. Do not guess.
