# flo design

flo records every agent chat (Claude Code, Cursor, Codex) into a folder of its own, groups the
folders about one piece of work into a thread, and gives you one command for working through
whichever agent you choose. This document describes the current design only; `git log` on it is the
changelog. The spec that led here is `docs/superpowers/specs/2026-10-18-flo-brain-design.md`.

## The rule everything follows

**No new habit.** The first version asked you to `cd` into a ticket, start the agent there, and pick
`ask` or `do`. Over the 45 days before this redesign, 194 of about 220 sessions started in `~`, none
in a ticket folder, so capture never saw real work. Anything that depends on you remembering a step
does not happen. So capture is passive, routing is automatic, recall is injected, and the command
is optional.

## Repositories: code and data are separate

`~/Documents/flo` is the code. `workflows/` lives in one or more **data roots**, set by the `data`
key or `FLO_DATA`: reads span every root, writes go to the first. Unset, data stays in the code
repo — flo's original single-repo shape, and still what a fresh install does.

`data` is the one setting that is not committed. It lives in `config.local.toml`, gitignored,
because which data repo a machine writes to is a property of the machine: the office Mac writes to
`flo-work` and the personal one to `flo-personal`, so a committed value would fight between them.
`bin/reclone-after-split` is what moves a machine over, once.

Why split. The archive is private raw transcripts, and work and personal material do not belong in
one remote. But the forcing reason was a bug: `.flo/` is gitignored, so `sync-state.json` is
per-machine, while `inbox_waiting()` only iterates the sessions the local state knows. With one
data repo shared across two machines, the inbox held 11 sessions and this machine's state knew 4 —
the other 7 had arrived over git and **could never be filed here**. State per data root fixes it,
and the split makes it structural rather than a convention to remember.

A second root is how one machine searches the other's archive without writing to it: reads resolve
across all roots, so `flo brief PROJ-1234` works from either machine, while `restate()` refuses
to rewrite a root it does not own.

## Chats and threads

**One chat, one folder,** named `<slug>-<YYYYMMDD>`. Folders group **by link, not by nesting:** a
chat names its thread in its `context.md`, and `workflows/_threads/<thread>.md` is derived from
those links on every sync. A thread is a ticket id (`PROJ-2039`) or a slug
(`security-audit-findings`).

Two alternatives were measured and rejected:

- **"The ticket id is the folder."** Only 23 of 181 folders were ticket ids; 158 were ad-hoc slugs,
  because most work — customer inquiries, production support, MR reviews — never gets an id.
- **"Only tickets hold more than one session."** Its premise is false: 53 folders held several
  sessions and 30 of those were slugs, not ids — `security-audit-findings` (12),
  `dotfiles-mac-migration` (11), `general-mr-reviews` (10). Collapsing them would break genuine
  ongoing threads.

One concept covers both the 23 ids and the 30 accumulating slugs. And because the index is derived,
a thread brief costs the same whether the thread holds two chats or twenty: the member list with a
one-line summary each, and the agent opens only what it needs.

`flo brief <NAME>` takes either. A thread holding exactly one chat is briefed *as* that chat, so the
ticket folders that predate threads cost no extra hop. A folder literally named after a thread is a
member of it, which is what keeps those 23 folders working untouched.

## Names: why the date suffix

Of the 158 non-ticket names, 142 used four words or fewer and only 13 used all five, so the five-word
limit was never the thing producing catch-all names — the prompt was. The limit stays. `TITLE_WORDS`
used to feed both the folder limit and session headings; it is split into `NAME_WORDS` (folders) and
`TITLE_WORDS` (headings) so the two can move independently.

Names flo mints itself get `-YYYYMMDD`, escalating to `-YYYYMMDD-HHMM` only on a same-day collision.
Not every name, and not a bare counter: always-on uniqueness would add characters to every name you
type into `flo brief`, and the thread link already carries the grouping. A name *you* type is used
as you typed it — you will type it again to come back to it.

## Layers

| Layer | Path | Written by | Loaded |
|---|---|---|---|
| Chat record | `workflows/<chat>/context.md` | flo | its index, via `flo brief` |
| Thread index | `workflows/_threads/<thread>.md` | `flo sync` (derived) | whole, via `flo brief` |
| Session | `workflows/<chat>/sessions/<date>-<sid8>.md` | `flo sync` | one turn at a time |
| Inbox | `workflows/_inbox/sessions/<date>-<sid8>.md` | `flo sync` | never automatically |
| Change log | `workflows/<chat>/logs/<ts>.md` | `flo` | only when opened |
| Trace | `workflows/<chat>/logs/<ts>.trace.log` | `flo` | only when opened |

**Flat, never chained.** A chat's record points straight at each session. Sessions never point at
each other, so an agent following references cannot walk the whole history. The thread index points
only at chats, never at sessions.

## `context.md`

```markdown
# <chat>

**Thread:** [PROJ-2039](../_threads/PROJ-2039.md)
**Related:** [other-chat-20261101](../other-chat-20261101/context.md)

## Where this stands
<!-- flo-state: entries=12 -->

- 2 to 5 bullets: where the work stands now, what was decided, what is open

## <date>

### <time> · <verb> · <one-line summary>
> what you asked, quoted line by line

what came back
```

Everything above the first date section is the **header**: the title, the thread and related links,
and the rolling state-of-play block. A new entry opens a date section directly below the header, so
the header is never displaced.

Verbs: `ask` (an answer, inline), `do` (a change: pointer to its log), `note` (a brief, or your
answer to a NEED_INPUT question), `session` (a captured chat: its summary's first paragraph and the
path to the transcript).

Newest first at both levels. **The heading's summary is load-bearing:** `grep -n '^### '` is then a
complete index of the file. flo asks the model for a trailing `SUMMARY:` line and falls back to your
first line when it is missing.

The links are relative, so following them works when browsing on GitHub. `**Related:**` is written
both ways, so whichever chat you find first leads to the other. Use a thread when the chats are one
piece of work and `related` when they merely bear on each other.

**The state-of-play block** is the one part a model maintains rather than appends to. It is stamped
with the entry count it was written from, so the next sync can tell whether it is still current
without any extra state file — derived, so it cannot silently drift. A chat under three entries
never gets one, because a brief sends the whole of it anyway.

Append-only otherwise, with one exception: a `session` entry's heading and first paragraph are
rewritten once when its summary arrives. That only ever touches an entry flo wrote.

## Agents

Everything that knows one agent lives in one module under `flo/agents/`:

| Agent | Transcripts | Runs flo's calls |
|---|---|---|
| `claude` | `~/.claude/projects/*/<session>.jsonl` | `claude -p` |
| `cursor` | `~/.cursor/projects/<workspace>/agent-transcripts/<chat>/<chat>.jsonl` (IDE and CLI) | `cursor-agent -p` |
| `codex` | `~/.codex/sessions/**/rollout-*.jsonl` | no, capture only |

A module exposes `NAME`, `transcript_paths()`, `owns(path)`, `read_session(path)` for capture, and
`BINARY`, `run_command()`, `stream_lines()`, `summary_command()` for running. A capture-only module
sets `RUNNABLE = False`. Adding an agent is one module plus its entry in `agents.ALL`.

Cursor's transcript has prompts, replies and tool calls but no tool results, no per-line times and
no cwd. Times come from the `<timestamp>` tag Cursor puts on each prompt; the cwd is rebuilt from
the workspace slug by trying `/`, `-`, `.` and `_` against the real filesystem. The Codex reader is
written from Codex's published rollout format; Codex was not installed when it was written.

## Capture: `flo sync`

Reads every agent's transcripts whose size or mtime changed since the last run (state in
`.flo/sync-state.json`). For each session with at least one human prompt:

1. Skip flo's own runs (any agent): their first prompt starts with `[flo]`, and flo records them.
2. Render to markdown: frontmatter (agent, session id, cwd, branch, chat, thread, times, source), a
   Summary section, a `## Turns` index, then every prompt, reply, thinking block, tool call with its
   full arguments, and tool result. Harness noise (system reminders, hook output, skill bodies) is
   dropped. One tool result is capped at 64 KB with a pointer to the source jsonl.
3. Route to `(chat, thread)`, first match wins: cwd inside a chat folder; a ticket id in the git
   branch (which names a *thread*, since the folder is a dated slug); else whichever name the
   prompts mention most. A prompt mention is an id whose prefix an existing chat or thread already
   uses (or listed in `FLO_TICKET_PREFIXES`), or the exact name of an existing chat or thread. A
   plain `[A-Z]+-\d+` would file chats under `UTF-8`. The winning name is a chat if a folder has it,
   else a thread.
4. With a chat: the file goes to `workflows/<chat>/sessions/` with a `session` entry there. With a
   thread but no chat, the folder is minted from the session's own title — the agent has already
   titled it, so this costs no model call, and the name is pinned in the sync state so a resumed
   chat keeps its folder. With neither: the file waits in `workflows/_inbox/sessions/`. `_inbox` and
   `_threads` are not valid names (`NAME` forbids a leading underscore), so neither can ever collide
   with a chat.

The frontmatter is **quoted where it has to be.** A bare `-` opens a YAML block sequence, so
`branch: -` made the whole file invalid and GitHub's preview failed on line 4 — for 397 of 417
transcripts. `yaml_value()` quotes any scalar that could start a structure, which fixes the class
rather than the instance.

One folder per chat, whichever agent it ran in: the agent is in each file's frontmatter, not its
path, so a thread worked in both Claude and Cursor reads as one history.

Subagent transcripts are skipped (Claude and Cursor both keep them in a `subagents/` folder); their
results already sit in the parent's tool results.

**Three passes, cheapest first.** Model calls are the cost, so each pass makes only the ones it
needs:

| Pass | Run by | Records | Model calls |
|---|---|---|---|
| `flo sync` | Claude Stop hook, Cursor `stop` hook | the chat the hook is about | none |
| `flo sync --daily` | the LaunchAgent at 09:00 (on wake if missed) | every new or grown chat | Haiku per recent chat, Opus per 40 inbox chats, Opus per restated chat (≤6) |
| `flo sync --backfill` | you, once per machine | every chat on the machine | Opus per 40 inbox chats, after a y/N |

The hook pass reads the hook's JSON on stdin: Claude sends `transcript_path`, Cursor sends
`conversation_id`, which names its chat folder. Without either (run by hand) it checks every
transcript, a stat each. The daily pass also catches chats no hook saw: Codex has no hook.

**Summaries** (daily pass): every session idle for 30 minutes, changed within the last 3 days, whose
summary is missing or older than the transcript, newest first, through the configured agent's
`summary_command` with `summary_model` (Claude: `claude -p --model haiku --tools ""
--no-session-persistence`). The summary ends with a `TITLE:` of at most 5 words, which becomes the
session's heading in `context.md`. The model call runs outside the lock.

**Filing the inbox** (daily and backfill passes): every settled inbox session goes to `brain_model`
(Opus on Claude), 40 per call. Each call carries the chats' own digests — date, cwd, title and
summary first line, never the transcript — and what they may be filed into. It answers one line per
chat:

```
<id> +<name>            mint a new folder (flo adds the date suffix)
<id> <workflow>         join that existing folder
<id> +<name> @<thread>  and group it under that thread
```

**The `+` is the point.** `misc-quick-questions` absorbed 57 chats since 2026-07-22 because the
prompt said "put a chat into an existing workflow when it is the same piece of work" and then
interpolated a digest containing a folder named *misc quick questions* — so any throwaway question
read as the same work, self-reinforcingly. Three changes: the prompt forbids filing into or minting
a general-purpose folder outright; `+` separates a deliberate join from a name that is merely too
generic, which a date suffix cannot, because that is a judgement error rather than a collision; and
a bare name that is not an existing folder is now dropped rather than created.

Chats about the same new work get the same `@thread`, each with its own `+<name>` — one chat, one
folder, grouping by link. Two chats that mint the same name still get separate folders.

**The digest is scoped.** Flattening took the archive past 230 folders and this digest goes into
every 09:00 call, so an unscoped one only gets more expensive and vaguer as the archive grows: every
thread (a thread is the thing worth joining, so that list stays complete) plus the 50
most-recently-touched folders. A malformed line, an unknown id or a name over `NAME_WORDS` words is
dropped and that chat waits for the next daily pass.

**The state of play** (daily pass): for up to 6 chats whose entry count has moved past what their
block was written from, newest first, `brain_model` rewrites the `## Where this stands` block from
the chat's index and newest entries. Scoped to chats touched inside the 3-day window and capped per
run, because this is one model call each. It never rewrites a data root this machine only reads.

**No tokens on history:** a chat last changed more than 3 days ago is never summarised; the brain
files it from its own title (and the first line of a summary it already has). Resuming an old chat
changes its transcript, which makes it new again. Each session gets at most 3 summary calls and 3
filing calls (`summary_tries`, `filing_tries` in the sync state); a sync drops both counts when the
transcript changes, so a failing call is not retried every day forever.
Three models, three jobs: Haiku reads each recent transcript once, Opus only ever sees short
digests, Sonnet does the work in `flo "<text>"`.

**Old layout:** a sync that finds `sessions/<agent>/` or `journal/` moves each recorded session to
its first chat's `sessions/` (or the inbox), repoints the `context.md` entries naming the old path,
and deletes both folders, in one commit.

**Commits:** every pass commits what it wrote, only those paths, itself. A clean `git status` after
a sync is expected: the record is in `git log`, not in uncommitted changes.

## Recall: `flo brief`

On a **chat**: its title, thread and related links, the heading index (newest 40 lines, with a count
of older ones), and then either the state-of-play block or — when it has none — the newest entries
in full under a 4 KB budget (the newest always whole: a cut answer is worse than none). About 1.5k
tokens. It ends with the rule that the index is complete and how to open exactly one entry or one
turn.

On a **thread**: the derived index, which is the member list with a one-line summary each, and the
rule to open the one chat that looks relevant rather than all of them. Flat however many chats the
thread accrues. A thread of one is briefed as that chat.

Three rules keep it small:

1. **Never invite a full read.** It does not say "the rest is in context.md"; it says the index is
   complete and gives `sed -n 'A,Bp'`. Pasting the whole file was measured at 99.5% of an `ask`;
   the index cut eight tickets from 52,809 to 7,494 tokens.
2. **Stable part first, question last,** so a prefix that does not change between runs can be cached.
3. **Every layer has an index, down to the turn.** `context.md` had one; a transcript did not, so
   "open one session" still meant reading up to 190k tokens.

## The turn index

Every transcript carries a `## Turns` table above `## Transcript`, giving each turn's first and last
line, so an agent reads one turn with `sed -n '864,1060p'`. A turn's range runs to the next turn, so
its thinking, tool calls and results are inside it.

The measurements behind it: the largest session is **764 KB / 11,979 lines**, **68 transcripts
exceed 200 KB**, and in that largest file **84% of the bytes sit inside code fences** — 16% prose,
1% your prompts. Zero loss, unlike capping the fences, which is deferred: transcripts derive from
`session.source` in `~/.claude/projects/`, which Claude Code prunes, and the other machine's sources
are not here, so a lossy pass could not be redone.

Only a real turn heading counts — `### <role> · <YYYY-MM-DD HH:MM>`. An agent's own `### Decisions`
is prose and stays inside its turn. The numbers are computed on the joined text rather than the
list that builds it, because one list entry can hold many lines; and the block's own length is
known from the turn count, so one pass gets the offsets right. `with_toc()` strips any existing
block first, so re-rendering and backfilling are both idempotent — one implementation shared by
`render()` and the migration that backfilled the 417 transcripts already recorded.

Delivered per agent:

- **Claude**: `BRAIN.md` is imported from `~/.claude/CLAUDE.md`, the flo skill is in
  `~/.claude/skills`, and the SessionStart hook injects the brief when a session starts in a chat
  folder or on a ticket branch.
- **Cursor**: reads the same `~/.claude/skills/flo`, whose description fires on a ticket id.
- **Codex**: `BRAIN.md` copied into a block in `~/.codex/AGENTS.md`, skill linked into
  `~/.codex/skills`, once Codex is installed and `install.sh` rerun.
- **flo itself** sends the brief ahead of every request.

## The one command: `flo [-a <agent>] [-m <model>] [<NAME>] ["<text>"]`

`<NAME>` is a chat or a thread. Names are letters, digits, `-`, `_` and `.`, must not start with
`_`, and flo's own command words are refused. It is the first argument when that word already exists
as a chat, is a ticket id, is a known thread, or contains `-`, `_`, `.` or a digit; else the folder
you are in; else the git branch. Plain words never count unless the chat exists, so
`flo why does it fail` stays a question; `flo new <word>` makes a plain-word chat.

A run needs a folder to write into, and a thread is not a folder: a run on a thread continues its
newest chat, or opens a new folder inside it when the thread has none yet. So
`flo PROJ-9999 "..."` on a fresh id opens `proj-9999-<date>` in thread `PROJ-9999`.

1. **Read-only call**: Read, Grep, Glob, Bash, no Edit or Write. It answers. If the request needs
   changes it adds a plan and a line `CHANGES_NEEDED`.
2. **y/N** only when changes are needed. No records `ask · … (changes declined)`.
3. **Write call** on yes: the approved plan, Edit/Write, the code repo and every data root on
   `--add-dir`. It makes a rollback ref, edits, runs the repo's checks, commits per repo. Never
   pushes.

flo no longer knows about code checkouts. There was a `repos/<slug>.md` registry naming each
repository's checkout path, checks and conventions, interpolated into both prompts and added to
`--add-dir`; it is gone, with the directory. flo answers from chat transcripts, which is the thing
only it has.

Why one command and not `ask`/`do`: choosing the verb was a decision made mid-thought, and the model
makes it better. The safety that justified the split is kept by the agent, not by an instruction:
Claude's read call gets only Read, Grep, Glob and Bash and no MCP servers (`--strict-mcp-config`;
`--tools` alone left 119 tools loaded, MCP ones that can write included); Cursor's runs in
`--mode ask`. Write access exists only in the second call, and only a human yes starts it.

NEED_INPUT: either call may end with `NEED_INPUT: <question>`. flo asks you at the terminal (bell,
full-width bar, a read from `/dev/tty` if stdin is a pipe), records the exchange as a `note`
immediately, and resumes the same session with `--resume` so nothing is paid for twice. With no
terminal it stops rather than guesses.

Permission mode is `auto`, so Claude Code's own classifier still applies inside each call.

## Settings: `config.toml`

Committed at the code repo's root, so every machine shares it. Keys: `agent` (runs flo's calls and
summaries, default `claude`), `model`, `summary_model`, `brain_model`, and `data` (where
`workflows/` live: one path, or several separated by `:`). Each is, first match wins: a flag
(`-a`, `-m`), `FLO_AGENT` / `FLO_MODEL` / `FLO_SUMMARY_MODEL` / `FLO_BRAIN_MODEL` / `FLO_DATA`,
`config.toml`, the default. `data` is read by `record.py` directly rather than through `config.py`,
because the roots have to resolve before anything else can import. Model defaults depend on the
agent: `sonnet`, `haiku` and `opus` on Claude, the agent's own default elsewhere,
because model names do not carry between agents. For the same reason `-a` without `-m` uses the
switched-to agent's default rather than the configured model. `flo config` shows each value and
where it came from; `flo config <key> <value>` writes and commits it.

## Parallel safety

- A session writes only its own file.
- Every shared write (`context.md`, a thread index, sync state) and every commit runs under one
  `flock` on `.flo/repo.lock` in the write data root, re-reading the file inside the lock.
- `git commit -- <paths>` commits exactly the paths that operation wrote, so a parallel writer's
  staged files are never swept in. `commit()` groups its paths by the repo that owns each — longest
  path wins, so a data root nested inside another is matched before its parent — and commits once
  per repo, since one sync can touch both the code repo and a data repo.
- A write call holds `.flo/change-<chat>.lock`; a second one on the same chat is refused, since
  both would edit the same checkouts. Read-only calls never wait.

## Input

Leave the text off and flo opens `$FLO_EDITOR`/`$VISUAL`/`$EDITOR` on a temp file, git-commit
style: `#` lines ignored, empty aborts. Piped stdin is read straight through. The editor is wired
to `/dev/tty` because `flo new` runs inside `$(...)` in the shell function.

**Screenshots:** a *new* clipboard image is saved to `assets/<ts>.png` and referenced from the
text. "New" means its digest differs from the last one taken (kept in `.flo-clip`), which is why
there is no flag: some image is almost always on the clipboard. The clipboard is checked before
the editor opens and again when it closes, since you usually copy the screenshot while writing.
`flo clip` is the same read for an editor mapping, as a terminal cannot paste an image into vi:

```vim
nnoremap <leader>p :r !$HOME/Documents/flo/bin/flo clip<CR>
```

## Output

Every streamed line carries a role gutter, `[HH:MM:SS] <role> …`: `you` (yellow), `claude`,
`think` (dim), `call` (the tool and every argument), `result`, `error`, `flo` (bookkeeping). The
trace file gets every line in full; the terminal does too unless `FLO_VERBOSE=0`.

## Code

Stdlib Python, no dependencies. `bin/flo` launches `flo.cli`.

| Module | Holds |
|---|---|
| `cli.py` | dispatch, help text (beside the code it describes), the one command's prompts |
| `config.py` | `config.toml` and the model precedence |
| `record.py` | roots, chat and thread resolution, entry format, brief, lock, commit |
| `runner.py` | the headless call (stream, heartbeat, timeout), NEED_INPUT loop |
| `agents/` | one module per agent: transcript reader, command line, stream parser |
| `sync.py` | routing, session rendering, turn index, summaries, inbox filing, state of play, layout migration |
| `terminal.py` | editor, clipboard, human prompts, role-tagged output |

An unknown `-x` option is an error for every command, so `flo new --help` prints help instead of
scaffolding a chat called `--help`.

The thread scan reads only the first 16 KB of each `context.md` — enough for the header and the
newest heading — and is memoised per process, dropped whenever a root, a folder or a `Thread:` line
changes. 230 header reads per sync, not 45 MB.

## Non-goals

- **Redaction.** Tokens rotate and PII is wanted as context; the remote is private.
- **Auto push.** Commits are local.
- **Running flo's calls through Codex.** Its sessions are captured; a runner comes when it is installed.
- **Pushing or opening MRs from a change call.**
- **Autonomous iteration.** Every change needs a human at a terminal.
- **Requirement ids, statuses, a second record file.** Measured and deleted: of 49 recorded commands
  one was a new requirement, and six of nine requirements never left `proposed`.
