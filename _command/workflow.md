---
description: Human-in-the-loop iteration framework for tickets (scaffold, requirement, review, execute, revise, commit)
argument-hint: <TICKET-ID> | requirement [summary] | review | execute | revise | commit [message]
---

Invoke the `workflow` skill via the Skill tool, passing this argument string verbatim:

$ARGUMENTS

Then **carry out** the dispatched action. Dispatch: a token matching `^[A-Z][A-Z0-9]+-[0-9]+$`
scaffolds or opens that ticket; otherwise it is one of `requirement`, `review`, `execute`,
`revise`, `commit`.

**Act, do not narrate.** Do not summarise, restate, or explain the skill's contents. Create or edit
the files the action calls for, commit the paths you wrote, then report what changed in a few lines —
file paths, ids assigned, and the single next step. If the action is `review`, the log you wrote is
the deliverable; present its findings and stop.

**If the argument string above is empty or appears literally as the characters `$ARGUMENTS`,** the
client did not substitute it. Say exactly that and ask which subcommand was meant. Do not guess, and
do not fall back to scaffolding something.

Honour the skill's invariants without exception — in particular: never rewrite the user's prose in
`context.md` or `requirements.md`, never read a whole requirements file when `grep -n '^### R'` will
do, commit only the paths you wrote, and stop at every gate rather than proceeding on assumption.
