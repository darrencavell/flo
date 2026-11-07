---
description: Chat memory and workflow. flo [<NAME>] "<anything>" | new | brief | thread | help
argument-hint: [<NAME>] [text] | new <NAME> | brief [<NAME>] | thread <CHAT> [<THREAD>] | help
---

Invoke the `flo` skill via the Skill tool, passing this argument string verbatim:

$ARGUMENTS

**flo is a CLI.** Run `~/Documents/flo/bin/flo` with these arguments rather than reimplementing
it. `<NAME>` is a chat (one folder) or a thread that groups chats (a ticket id, or a slug); flo
works out which. A bare ticket id with no text means resume it: run `flo brief <NAME>` and
summarise where things stand in a few lines. `ask`, `do`, `requirement`, `review`, `revise` and
`commit` are retired; say so and offer `flo "<text>"`.

**If the argument string is empty or is literally `$ARGUMENTS`**, run `flo help` and ask what the
user wants. Do not guess.
