## `/flo commit [message]`

**Commits notes, never code.** This stages `context.md` and `requirements.md` in the `flo` repo
only. Code is committed by `execute`, inside each worktree, per repo. If the user asks to "commit
the work", ask which they mean — the two are different repositories.

Commits the user's hand edits to `context.md` / `requirements.md` with `[message]` **verbatim**.
No type vocabulary — DESIGN.md records that two were tried and both cut. If no message is given,
show the diff and ask for one.

---
