---
description: Chat memory. flo brief [<TERM>] | sync | config | redact --check | migrate | help
argument-hint: brief [<TERM>] | sync [--daily] | config [<key> <value>] | redact --check | help
---

Invoke the `flo` skill via the Skill tool, passing this argument string verbatim:

$ARGUMENTS

**flo is a CLI.** Run `~/Documents/flo/bin/flo` with these arguments rather than reimplementing it.

A bare word, ticket id, repo name or topic with no command means search: run `flo brief <TERM>` and
summarise what comes back in a few lines, opening at most the one or two sessions that look
relevant. `new`, `thread`, `related`, `clip`, `ask`, `do` and `execute` are gone; `flo <name>` says
so and points at `flo brief`.

**If the argument string is empty or is literally `$ARGUMENTS`**, run `flo brief` (the last two
weeks) and ask what the user is looking for. Do not guess.
