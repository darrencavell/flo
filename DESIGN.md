# flo design

flo is one repository holding every agent chat (Claude Code, Cursor, Codex), filed by ticket, plus
one command for working a ticket through whichever agent you choose. This document describes the current design only; `git log` on it is the changelog. The
spec that led here is `docs/superpowers/specs/2026-10-18-flo-brain-design.md`.

## The rule everything follows

**No new habit.** The first version asked you to `cd` into a ticket, start the agent there, and pick
`ask` or `do`. Over the 45 days before this redesign, 194 of about 220 sessions started in `~`, none
in a ticket folder, so capture never saw real work. Anything that depends on you remembering a step
does not happen. So capture is passive, routing is automatic, recall is injected, and the command
is optional.

## Layers

| Layer | Path | Written by | Loaded |
|---|---|---|---|
| Ticket record | `workflows/<ticket>/context.md` | flo | its index, via `flo brief` |
| Session | `workflows/<name>/sessions/<date>-<sid8>.md` | `flo sync` | only when opened |
| Inbox | `workflows/_inbox/sessions/<date>-<sid8>.md` | `flo sync` | never automatically |
| Change log | `workflows/<ticket>/logs/<ts>.md` | `flo` | only when opened |
| Trace | `workflows/<ticket>/logs/<ts>.trace.log` | `flo` | only when opened |

**Flat, never chained.** A ticket's record points straight at each session. Sessions never point at
each other, so an agent following references cannot walk the whole history.

## `context.md`

```markdown
# <TICKET>

## <date>

### <time> · <verb> · <one-line summary>
> what you asked, quoted line by line

what came back
```

Verbs: `ask` (an answer, inline), `do` (a change: pointer to its log), `note` (a brief, or your
answer to a NEED_INPUT question), `session` (a captured chat: its summary's first paragraph and the
path to the transcript).

Newest first at both levels. **The heading's summary is load-bearing:** `grep -n '^### '` is then a
complete index of the file. flo asks the model for a trailing `SUMMARY:` line and falls back to your
first line when it is missing.

Append-only, with one exception: a `session` entry's heading and first paragraph are rewritten once
when its summary arrives. That only ever touches an entry flo wrote.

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
2. Render to markdown: a header (agent, session id, cwd, branch, ticket, times, source), a Summary
   section, then every prompt, reply, thinking block, tool call with its full arguments, and tool
   result. Harness noise (system reminders, hook output, skill bodies) is dropped. One tool result
   is capped at 64 KB with a pointer to the source jsonl.
3. Route, first match wins: cwd inside `workflows/<ticket>`; a ticket id in the git branch; the
   ticket the prompts mention most. A prompt mention is an id whose prefix an existing ticket
   already uses (or listed in `FLO_TICKET_PREFIXES`), or the exact name of an existing ticket
   folder. A plain `[A-Z]+-\d+` would file chats under `UTF-8`. A ticket id creates its folder.
4. Routed: the file goes to `workflows/<ticket>/sessions/` with a `session` entry in that ticket.
   Unrouted: the file waits in `workflows/_inbox/sessions/` (`_inbox` is not a valid workflow name,
   so it never collides with one). A session that later meets a rule leaves the inbox for that
   ticket; one that later mentions another ticket keeps its file and gets an entry there too.

One folder per piece of work, whichever agent the chat ran in: the agent is in each file's header,
not its path, so a ticket worked in both Claude and Cursor reads as one history.

Subagent transcripts are skipped (Claude and Cursor both keep them in a `subagents/` folder); their
results already sit in the parent's tool results.

**Three passes, cheapest first.** Model calls are the cost, so each pass makes only the ones it
needs:

| Pass | Run by | Records | Model calls |
|---|---|---|---|
| `flo sync` | Claude Stop hook, Cursor `stop` hook | the chat the hook is about | none |
| `flo sync --daily` | the LaunchAgent at 09:00 (on wake if missed) | every new or grown chat | Haiku per recent chat, Opus per 40 inbox chats |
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
(Opus on Claude), 40 per call. Each call carries the existing workflows with their newest headings,
and each chat's date, cwd, title and summary first line, never the transcript. It answers
`<id> <workflow>` per chat, an existing name or a new kebab-case one of at most 5 words; flo moves
the file and adds the entry. A malformed line, an unknown id or a longer name is dropped and that
chat waits for the next daily pass.

**No tokens on history:** a chat last changed more than 3 days ago is never summarised; the brain
files it from its own title (and the first line of a summary it already has). Resuming an old chat
changes its transcript, which makes it new again. Each session gets at most 3 summary calls and 3
filing calls (`summary_tries`, `filing_tries` in the sync state); a sync drops both counts when the
transcript changes, so a failing call is not retried every day forever.
Three models, three jobs: Haiku reads each recent transcript once, Opus only ever sees short
digests, Sonnet does the work in `flo "<text>"`.

**Old layout:** a sync that finds `sessions/<agent>/` or `journal/` moves each recorded session to
its first ticket's `sessions/` (or the inbox), repoints the `context.md` entries naming the old path,
and deletes both folders, in one commit.

**Commits:** every pass commits what it wrote, only those paths, itself. A clean `git status` after
a sync is expected: the record is in `git log`, not in uncommitted changes.

## Recall: `flo brief`

The brief is the ticket title, the heading index (newest 40 lines, with a count of older ones), and
the newest entries in full under a 4 KB budget (the newest always whole: a cut answer is worse than
none). About 1.5k tokens. It ends with the rule that the index is complete and how to open exactly
one entry or one session.

Two rules keep it small:

1. **Never invite a full read.** It does not say "the rest is in context.md"; it says the index is
   complete and gives `sed -n 'A,Bp'`. Pasting the whole file was measured at 99.5% of an `ask`;
   the index cut eight tickets from 52,809 to 7,494 tokens.
2. **Stable part first, question last,** so a prefix that does not change between runs can be cached.

Delivered per agent:

- **Claude**: `BRAIN.md` is imported from `~/.claude/CLAUDE.md`, the flo skill is in
  `~/.claude/skills`, and the SessionStart hook injects the brief when a session starts in a ticket
  folder or on a ticket branch.
- **Cursor**: reads the same `~/.claude/skills/flo`, whose description fires on a ticket id.
- **Codex**: `BRAIN.md` copied into a block in `~/.codex/AGENTS.md`, skill linked into
  `~/.codex/skills`, once Codex is installed and `install.sh` rerun.
- **flo itself** sends the brief ahead of every request.

## The one command: `flo [-a <agent>] [-m <model>] [<NAME>] ["<text>"]`

A ticket is any folder name: an id like `PROJ-2041` or a name you pick, such as
`billing-portal-migration-create-invoice-pdf-export`. Names are letters, digits, `-`, `_` and `.`, and
flo's own command words are refused. The ticket is the first argument when that word already exists
as a ticket, is a ticket id, or contains `-`, `_`, `.` or a digit; else the folder you are in; else
the git branch. Plain words never count unless the ticket exists, so `flo why does it fail` stays a
question; `flo new <word>` makes a plain-word ticket. A new name creates its folder on first use.

1. **Read-only call**: Read, Grep, Glob, Bash, no Edit or Write. It answers. If the request needs
   changes it adds a plan and a line `CHANGES_NEEDED`.
2. **y/N** only when changes are needed. No records `ask · … (changes declined)`.
3. **Write call** on yes: the approved plan, Edit/Write, every registered checkout on `--add-dir`.
   It makes a rollback ref, edits, runs the repo's checks, commits per repo. Never pushes.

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

Committed at the repo root, so every machine shares it. Keys: `agent` (runs flo's calls and
summaries, default `claude`), `model`, `summary_model` and `brain_model`. Each is, first match
wins: a flag (`-a`, `-m`), `FLO_AGENT` / `FLO_MODEL` / `FLO_SUMMARY_MODEL` / `FLO_BRAIN_MODEL`,
`config.toml`, the default. Model defaults depend on the agent: `sonnet`, `haiku` and `opus` on
Claude, the agent's own default elsewhere,
because model names do not carry between agents. For the same reason `-a` without `-m` uses the
switched-to agent's default rather than the configured model. `flo config` shows each value and
where it came from; `flo config <key> <value>` writes and commits it.

## Parallel safety

- A session writes only its own file.
- Every shared write (`context.md`, sync state) and every commit runs under one `flock`
  on `.flo/repo.lock`, re-reading the file inside the lock.
- `git commit -- <paths>` commits exactly the paths that operation wrote, so a parallel writer's
  staged files are never swept in.
- A write call holds `.flo/change-<ticket>.lock`; a second one on the same ticket is refused, since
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
| `record.py` | paths, ticket resolution, entry format, brief, lock, commit |
| `runner.py` | the headless call (stream, heartbeat, timeout), NEED_INPUT loop |
| `agents/` | one module per agent: transcript reader, command line, stream parser |
| `sync.py` | routing, session rendering, summaries, inbox filing, layout migration |
| `terminal.py` | editor, clipboard, human prompts, role-tagged output |

An unknown `-x` option is an error for every command, so `flo new --help` prints help instead of
scaffolding a ticket called `--help`.

## Non-goals

- **Redaction.** Tokens rotate and PII is wanted as context; the remote is private.
- **Auto push.** Commits are local.
- **Running flo's calls through Codex.** Its sessions are captured; a runner comes when it is installed.
- **Pushing or opening MRs from a change call.**
- **Autonomous iteration.** Every change needs a human at a terminal.
- **Requirement ids, statuses, a second record file.** Measured and deleted: of 49 recorded commands
  one was a new requirement, and six of nine requirements never left `proposed`.
