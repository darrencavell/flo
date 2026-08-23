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

## Reporting per repo

`execute` ends at a **local commit in each repo it changed** — never a push, never an MR. Multi-repo
units need no repo selection: report every touched repo in one table, so the next action is obvious
without inspecting anything.

| repo | branch | commit | ahead of upstream | next |
|---|---|---|---|---|
| `<slug>` | `<branch>` | `<sha>` | `<n>` | the exact push command |

Give the literal command per repo, ready to copy:

```bash
git -C <WF>/workflows/<unit>/trees/<slug> push -u origin <branch>
```

Push and MR creation stay the human's. State clearly that nothing was pushed, and if repos are
ordered by dependency, say which must land first.
