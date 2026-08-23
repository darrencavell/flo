## `/flo requirement [summary]`

1. `grep -n '^### R' requirements.md` for the index. **Do not read the file.**
2. If a headline looks close to `[summary]`, show it and ask: new scope, or a revision of that one?
   If a revision, hand off to `revise`.
3. Next id = highest `R<n>` + 1. Ids are monotonic, never reused, never renumbered.
4. Prepend the block immediately after the file header, using `[summary]` **verbatim** as the
   headline. Status `proposed`. Leave the body empty — it is the user's to write.
5. **Normalise:** reconcile hand edits — missing fields, wrong ordering, absent statuses. Reorder
   newest-first. **Leave all prose exactly as written.**
6. Commit `requirements.md` with a plain description: `add R7 <summary>`
7. Tell the user the block is ready for their body.
