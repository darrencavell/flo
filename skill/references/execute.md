## `/flo execute`

1. Newest log in `logs/`. Refuse if there is none — nothing may run without a review.
2. Recompute `$HASH`. **If it differs from the log's `requirements-hash`, stop** and tell the user to
   re-run `review`. Requirements moved since the plan was written.
3. Create a rollback ref per touched repo, per its registry entry. Record it in the log.
4. Move the requirements being worked to `active`.
5. Do the work. **At any decision the plan did not settle — competing intent, an ambiguous
   conflict — stop and ask**, with a recommendation and your reasoning. Append each decision and its
   reasoning to the log as you go.
6. Run the checks from each touched repo's registry entry. Append **real output**, not a summary.
   One red repo holds the whole iteration.
7. **End at a local commit in the repo, with the diff shown. Do not push. Do not open an MR.**
8. Requirements delivered → `done`, and delete `.capture-target` if it pointed at one of them, so
   later input does not land in finished work. Anything unfinished stays `active` for the next pass.
9. Set the log's `outcome`, append the commit sha and rollback ref, commit the log.

A hold at any point: apply the rollback ref, set `outcome: abandoned`, **keep every finding.** An
abandoned iteration is a record, not a deletion.
