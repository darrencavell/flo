# flo design

flo records every agent chat (Claude Code, Cursor, Codex, Antigravity) into a folder of its own and gives you one
command for finding what was said before. This document describes the current design only; `git log`
on it is the changelog.

Figures quoted here (session counts, invocations, sizes) are a snapshot of the author's own archive
at the time each decision was made. They explain why the decision went the way it did; they are not
kept up to date.

## The rule everything follows

**No new habit.** The first version asked you to `cd` into a ticket folder, start the agent there,
and pick `ask` or `do`. Over the 45 days before that was redesigned, 194 of about 220 sessions
started in `~`, none in a ticket folder, so capture never saw real work. Anything that depends on
you remembering a step does not happen. So capture is passive and automatic, and the only command
you type is the one that reads it back.

## Repositories: code and data are separate

The flo clone is the code, wherever it was cloned (`flo config home`). `workflows/` lives in one or more **data roots**:

```toml
# config.local.toml — gitignored, machine-local
read  = ["~/Documents/flo-personal", "~/Documents/flo-work"]
write = "~/Documents/flo-personal"
```

`read` is ordered and every lookup spans all of it. `write` is **exactly one path** — two would
either duplicate every session or silently pick one — and is always readable whether or not it is
listed. The older `data = "a:b"` key still works and means read all, write the first. Unset, data
stays in the code repo: flo's original single-repo shape, and still what a fresh install does.

These are the one setting that is not committed, because which data repo a machine records into is a
property of the machine: a work machine writes to flo-work and a personal one to flo-personal, so a
committed value would fight between them.

**Why split.** The archive is private raw transcripts, and work and personal material do not belong
in one remote. But the forcing reason was a bug: `.flo/` is gitignored, so `sync-state.json` is
per-machine, while filing only iterated the sessions the local state knew. With one data repo shared
across two machines, 11 sessions were waiting and this machine's state knew 4 — the other 7 could
never be filed here. One write root per machine makes that structural rather than a convention.

A second root is how one machine searches the other's archive without writing to it: reads resolve
across all roots, and `record.writable()` is the single predicate every writer checks.

## One session, one folder

```
workflows/
├── 20261109-032835-redaction-and-flat-folders-a3f9c1b2/
│   └── session.md
├── 20261108-214410-search-for-text-in-dotfiles-9b378ebe/
│   └── session.md
└── INDEX.md
```

The date and the local start time come first so `ls` is a timeline, within a day too. The slug comes from the session's own title. `sid8` is
the first eight alphanumeric characters of the agent's session id, which makes the name unique
without a counter and traceable back to the source transcript. Folders minted before the time was
added are `<YYYYMMDD>-<slug>-<sid8>`; they keep that name (see pinning below), and every reader accepts
both shapes, since only the date and the id are ever read back out of a name.

**Nothing groups folders, and nothing is routed.** An earlier design filed many sessions into one
chat folder, linked those folders into threads, and routed by cwd, git branch, or a ticket id guessed
out of the prompt text. What the archive said about it:

- **Routing had nothing to work from.** 412 of 433 sessions had `branch: "-"` and 403 started in a
  bare home directory. The only rule that ever fired was the ticket id in the prompt.
- **Threads were almost all singletons.** 27 thread indexes existed; 22 held exactly one chat. The
  layer cost an index rewrite on every sync to serve 5 pairs.
- **Grouping was mostly absent anyway.** 169 of 219 chat folders held exactly one session.

Where grouping did work it worked well — one folder held 26 sessions of genuine `PROJ-2041` work
across four repos. That is the real cost of this change, and it is paid deliberately: the grouping
existed only because a ticket id happened to be in the prompts, there was no fallback when the guess
missed, and a wrong guess buried a session among 26 others. A ticket id is a detail of the work, not
a way to organise it.

**The folder name is pinned** in the sync state at first sight, and recoverable from the id in the
name when that state is lost. The slug comes from a title that arrives late — Claude sets it
asynchronously, and the summary rewrites it — so recomputing the name every pass would leave a trail
of orphaned folders. A better title updates `session.md` and `INDEX.md`; the folder keeps the name it
was minted with, because a folder that renamed itself would break every path already written down.

## Recall is search, not structure

`workflows/INDEX.md` is derived from the folders on every sync, so it cannot drift:

```markdown
- 2026-11-09 · `20261109-032835-redaction-and-flat-folders-a3f9c1b2` · Redaction and flat folders — Moved
  scrubbing into render(); planned the migration.
```

It is a **search index, not context.** At 417 sessions it is 60 KB, about 15k tokens — three times a
whole brief's budget — so nothing prints it whole. `flo brief <term>` greps it and returns the
matching lines; the cost is set by how many hits you get, not by how large the file is.

| Layer | Path | Written by | Loaded |
|---|---|---|---|
| Session | `workflows/<YYYYMMDD>-<HHMMSS>-<slug>-<sid8>/session.md` | `flo sync` | one turn at a time |
| Index | `workflows/INDEX.md` | `flo sync` (derived) | searched, never whole |

**Flat, never chained.** Sessions never point at each other, so an agent following references cannot
walk the whole history.

## `session.md`

````markdown
---
agent: claude
session: 00000000-0000-0000-0000-000000000000
cwd: /Users/alice
branch: "-"
started: 2026-11-08T03:28:35+07:00
ended: 2026-11-08T03:32:40+07:00
source: /Users/alice/.claude/projects/-Users-alice/00000000-….jsonl
---

# Redaction and flat folders

## Summary

Moved scrubbing into render(); planned the migration.

**Decisions** · **Open questions** · **Files touched** · **Commands worth rerunning**

<!-- flo-toc -->
## Turns

| lines | turn |
| --- | --- |
| 35–38 | you · 2026-11-08 03:28 |
| 39–973 | claude · 2026-11-08 03:29 |
<!-- /flo-toc -->

## Transcript

### you · 2026-11-08 03:28

> what you asked, quoted line by line

### claude · 2026-11-08 03:29

**Bash** · Run the suite

```sh
python3 -m unittest discover -s tests
```

```
the first 15 lines of output
```

<details><summary>40 more lines</summary>

(the rest, in a fence)

</details>
````

The frontmatter is **quoted where it has to be.** A bare `-` opens a YAML block sequence, so
`branch: -` made the whole file invalid and GitHub's preview failed on line 4 — for 397 of 417
transcripts. `yaml_value()` quotes any scalar that could start a structure, which fixes the class
rather than the instance.

**The `## Turns` table is the point of the file.** A 764 KB session is 12,000 lines; an agent should
read one 200-line turn out of it with `sed -n`, not 190k tokens. Redaction runs before the table is
built, because collapsing a key block changes how many lines there are to count. A heading inside a
code fence is tool output, not a turn (flo's own sessions `sed` session files), so the table skips
it; a file whose fence never closes counts every heading instead of losing the turns after it.

**A tool call reads the way the chat showed it.** A file is rarely opened, and when it is, it is
being reviewed, so each call is one unit:

- **One header line** naming what the call acted on: a shell call's description, then its command in
  an `sh` fence; a path for Read, Write and Edit; the pattern for a search; the skill; the subagent
  and its task; `server.tool` for MCP. Anything else gets its arguments as compact JSON, minus the
  keys an agent adds to steer its own harness (`WaitMsBeforeAsync`, `toolSummary`, and so on).
- **Its own result directly beneath**, paired by call id, so parallel calls do not read as N calls
  and then N results. An error is labelled `**error**`; empty output is one line.
- **Short by default.** Fifteen lines of output show, the rest fold into `<details>`. An edit is a
  `diff` fence; written content folds like output.

Pairing needs ids. Claude and Codex give them; Antigravity answers a response's calls with one step
each, in order, so position is its id. Cursor records no results at all. Without ids, calls and
results keep transcript order and each result keeps a `**result**` label. A call made before any
reply opens the agent's turn, so a `you` range holds only the prompt.

**A turn stays small enough to read alone.** An agent turn splits at its next call once it passes 300
lines, because agy rarely writes between calls and one unsplit turn held 12,000 lines. The table's
hint lists one turn's calls with their line numbers (an `awk` over the range), so an agent reads the
summary and table, then a turn's outline, then only the call it needs.

Only the transcript section changed shape, so every parser of these files (`existing_summary()`,
`recorded_session()`, the index digest) reads old and new files alike. That
matters because most sessions cannot be re-rendered: their source transcript is gone.

There is no `context.md`. It used to be each chat's front page, carrying `ask`, `do` and `note`
entries plus a rolling state-of-play block — but 412 of 496 entries in the archive were `session`
entries wrapping a pointer to a transcript, and the other 84 came from a command that is gone. One
session to a folder leaves nothing for a front page to add.

## Agents

Everything that knows one agent lives in one module under `flo/agents/`:

| Agent | Transcripts | Hook |
|---|---|---|
| `claude` | `~/.claude/projects/*/<session>.jsonl` | `Stop` → `flo sync --quiet` |
| `cursor` | `~/.cursor/projects/<workspace>/agent-transcripts/<chat>/<chat>.jsonl` | `stop` → same |
| `codex` | `~/.codex/sessions/**/rollout-*.jsonl` | none; the daily pass catches it |
| `antigravity` | `~/.gemini/antigravity-cli/brain/<conversation>/.system_generated/logs/transcript_full.jsonl` | `Stop` in `~/.gemini/config/hooks.json` → same |

A module exposes `NAME`, `transcript_paths()`, `owns(path)`, `read_session(path)`, `TOOLS` (its
tool names, each mapped to shell, read, write, edit, search or agent, which is what decides how a
call renders), and `summary_command()` for the one model call flo still makes. Adding an agent is
one module plus its entry in `agents.ALL`.

Cursor's transcript has prompts, replies and tool calls but no tool results, no per-turn times and
no cwd. Times come from the `<timestamp>` tag Cursor puts on each prompt; the cwd is rebuilt from
the workspace slug by trying `/`, `-`, `.` and `_` against the real filesystem.

Subagent transcripts are skipped (Claude and Cursor both keep them in a `subagents/` folder); their
results already sit in the parent's tool results.

### A typed command is not always a prompt

`human_text()` recovers a typed slash command, because `/code-review` or `/flo` is a real
instruction. But the harness's **own** UI commands are not: the archive held 90 `/clear`, 39
`/model` and a scatter of `/login`, `/mcp`, `/usage` and `/resume` recorded as things someone had
asked for, plus three sessions that were nothing else. `agents.UI_COMMANDS` drops them, which is
shared across the three readers because every harness has roughly the same set. A session left with
no prompts is not recorded at all.

## Capture: `flo sync`

Reads every agent's transcripts whose size or mtime changed since the last run (state in
`.flo/sync-state.json`, per data root). For each session with at least one human prompt:

1. Skip flo's own runs: their first prompt starts with `[flo]`.
2. Render to markdown: frontmatter, a Summary section, the `## Turns` index, then every prompt,
   reply, thinking block, and tool call paired with its result. Harness noise (system reminders,
   hook output, skill bodies) is dropped. Tool output and written content are capped at 16 KB each
   (results were 58% of the archive's bytes), prose at 64 KB, with a pointer to the source jsonl.
3. Write it to its own folder and regenerate `INDEX.md`.

A session whose folder belongs to a root this machine only reads is left alone.

**Two passes, cheapest first.** Model calls are the cost, and there is now only one kind:

| Pass | Run by | Model calls |
|---|---|---|
| `flo sync` | the Claude and Cursor Stop hooks | none |
| `flo sync --daily` | the LaunchAgent at 09:00 (on wake if missed) | Haiku per recent session |
| `flo sync --backfill` | you, once per machine | none |

The hook pass reads the hook's JSON on stdin: Claude sends `transcript_path`, Cursor sends
`conversation_id`. Without either (run by hand) it checks every transcript, a stat each.

Removing routing removed every Opus call: filing the inbox was 40 chats per call, and the
state-of-play block was up to 6 calls a day.

**Summaries** (daily pass): every session idle for 30 minutes, changed within the last 3 days, whose
summary is missing or older than the transcript, newest first, through `summary_command` with
`summary_model` (Claude: `claude -p --model haiku --tools "" --no-session-persistence`). The call
runs outside the lock, so a slow summary never blocks a Stop hook. The summary ends with a `TITLE:`
of at most 7 words, which replaces the title taken from the first prompt.

Parallel safe: a session only ever writes its own transcript, and the index, the sync state and the
commit all happen under the repo lock.

## Redaction

A transcript is a verbatim record of a terminal, so on a bad day it carries an Authorization header
or a token echoed by a CLI. The records outlive the laptop and get pushed to a remote, so a secret
in one is a leak whether the remote is public or not.

**Redaction happens at render time, not push time.** `render.render()` is the single funnel every
transcript passes through, so the value never reaches disk inside the data repo. Scrubbing later
would be too late: by then the secret is in a commit, and removing it means rewriting every SHA
after it. Summaries are derived from the written file, so they inherit it; `session_title()` scrubs
too, because its fallback is the first prompt and that string becomes a **folder name**.

Three mechanisms, in order:

1. **A literals denylist** — `~/.config/flo/redact-literals.txt`, created 0600, outside every repo.
   For values only a human can recognise: one quoted bare in prose, or a chat about the leak itself.
   Nothing in that text marks it as a secret, so no pattern can catch it.
2. **Self-identifying provider formats** — GitHub, GitLab, Anthropic, OpenAI, AWS, Stripe, Slack,
   Google, Hugging Face and others (`RULES` in `flo/redact.py` is the list), JWTs, private-key
   blocks including one escaped inside a JSON string, webhook URLs and Azure connection strings.
   These run first, so a GitHub token in `token = "ghp_…"` is labelled as what it is.
3. **Generic assignment rules** — a secret-ish key with a literal on the right, in the shapes a
   transcript quotes: code (`= "…"`), env files (`KEY=…`), YAML (`key: …`), JSON (`"key": "…"`) and
   INI files such as `~/.aws/credentials` (`key = …`, accepted only when the value looks like a
   token).

Two rules, both learned from a scan that produced more noise than signal:

- **Redact values, not mentions.** `password = System.getenv("DB_PASS")` is code and must survive;
  `password = "hunter2"` is a secret. Every assignment rule requires a literal and rejects
  `${VAR}`, `$VAR`, `{{tpl}}`, `<your-token>`, `BARE_ENV_NAME`, dotted references like
  `client.api_key`, and the fixture words.
- **Be idempotent.** Re-rendering re-runs this over text that may already be
  scrubbed, so a replacement must never match a second time.

Names, emails and identifiers are deliberately left alone: they are what makes a record worth
keeping, and a private repo is the right control for them.

`flo redact --check` reports what would be replaced without rewriting anything, and exits non-zero
when it finds something.

## Commands

| Command | Why it is here |
|---|---|
| `flo brief [<TERM>]` | the read path: 86 real invocations across 14 work chats |
| `flo sync` | the engine: 296 of the archive's commits |
| `flo config` | sets `read`, `write` and the models |
| `flo redact --check` | audits without rewriting |

What was removed, and what the archive said about it: `flo new` (2 invocations, both October),
`flo thread` (9), `flo related` (1), `flo clip` (0 — all 62 `assets/` folders were empty), and
`flo "<anything>"`, which drove an agent and wrote a change log (every one of its 55 logs is from
August or September), and took `runner.py` with it. `flo migrate`, the one-time conversion to
this layout, went once every archive had been through it.

**There is no `SessionStart` hook.** `flo brief --hook` injected a brief only when the cwd sat
inside a chat folder or the branch carried a ticket id — at most 11 of 433 sessions, and in a flat
archive its condition never holds at all. `BRAIN.md` is the real injection mechanism: it is loaded
into every session and tells the agent to run `flo brief <term>`, which is what produced all 86
real uses. Injecting a recent list into every session instead would be a fixed cost on the 403 that
start in `~` with no work in play.
