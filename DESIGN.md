# Workflow — a human-in-the-loop iteration framework

A bash CLI for carrying a piece of work — a feature, a bug fix, an incident, a support case —
through as many iterations as it needs, over days or months, where each iteration is proposed,
confirmed, and recorded. Repo-agnostic and task-agnostic: facts about a repository live in the repo
registry; facts about a piece of work live in its ticket folder.

For the reasoning behind any given decision here, `git log` on this file — that's the changelog.
This document only ever describes the current design.

## Three layers

| Layer | Lives in | Holds | Knows about |
|---|---|---|---|
| **Framework** | `~/Documents/flo/bin/flo`, this document | the loop, the commands, the file formats | nothing about any repo |
| **Repo registry** | `repos/<slug>.md` | checkout path, upstream, check commands, bootstrap | one repository |
| **Ticket** | `<TICKET>/` | context, requirements, iteration logs | one piece of work, across one or more repos |

A ticket references repos by slug. A command reads all three layers and writes only to the ticket.

## Layout

```
~/Documents/flo/workflows/          the repo — several units in flight at once
    bin/flo                    the CLI (single script, subcommands)
    repos/<slug>.md            repo registry
    install.sh                 installs the CLI and its shell-function wrapper
    DESIGN.md  README.md

    <TICKET>/                  a unit — ticket, incident, research, brainstorm
        context.md                  THE record — every ask and what came back, dated entries
        logs/<ts>.md                one per `do`: the plan and the execution transcript
        .flo-clip                   digest of the last pasted image, gitignored
        logs/<ts>.trace.log         raw run record, gitignored — see below
        assets/                     on demand — pasted screenshots, diagrams
        trees/<repo-slug>/          on demand — gitignored, never committed
```

**Units live at the repo root; system directories carry a `_` prefix.** No container directory —
the repo is the container, each subfolder is one workflow. **Tickets are top level, not nested
under a repo** — a ticket can span repositories, so nesting under one slug would be false as soon
as a second repo joins.

## Who writes what

| File | Written by | The CLI may change |
|---|---|---|
| `context.md` | you, via the CLI's own commands, plus the answer to each one | appends only — a new dated entry. Never rewrites an existing one |
| `logs/` | the CLI | everything, until `outcome` is set — then nothing |

Your words are the source of truth for intent, taken verbatim as the argument you typed (or wrote
in `$EDITOR`) — no reconstruction, no normalise step, no drift to detect.

There used to be a second file, `requirements.md`, holding the ask, its `Rn` id and a
`proposed → active → done` status, with the answers landing in `context.md`. Two files meant you
could not read one exchange without opening both, and the measurement was decisive: of 49 recorded
commands 36 were `ask` and exactly **one** was `new requirement`, and six of nine requirements
never left `proposed`. It was a state machine with one state. `bin/flo-migrate` folded all eight
tickets into `context.md`; there is one file now.

## `context.md`

```markdown
# <TICKET>

## <date>

### <time> · <verb> · <one-line summary>
> what you asked, quoted line by line, images included

what came back
```

Three verbs appear in a heading: `ask` (a read-only answer, inline), `do` (an edit — a pointer to
its log, since nobody re-reads a plan), and `note` (your words, from a `NEED_INPUT` answer, a new
ticket's brief, or the Stop-hook capture).

**The summary in the heading is the load-bearing part.** `grep -n '^### ' context.md` is then a
complete index of the file — every entry, one numbered line — which is what a preamble sends instead
of the file itself. A heading of `### 04:30 PM` (what the old format had) says nothing, so the only
way to find anything was to read everything. `ask` and `do` therefore end their output with a
`SUMMARY:` line, lifted into the heading and stripped from the stored body; if the model forgets it,
the heading falls back to the first line of what you asked, so nothing depends on the contract
holding.

Newest first, at both levels: newest date section at the top of the file, newest entry at the top
within its date.

## `logs/<ts>.md`

Timestamped, one per iteration, never edited once `outcome` is set:

```markdown
---
flo-version: 0.3.0
repos: [<slug>]
outcome: done | declined | abandoned
---

# <one-line title>

## Plan        — readiness findings, what is in, what is deferred and why, risk
## Execution   — judgment calls and their reasoning
## Checks      — real command output
## Outcome     — commit, rollback ref
```

`outcome: declined` means the plan was generated and shown, but the answer at the confirmation
prompt was no — nothing executed, nothing to roll back. `outcome: abandoned` means execution had
already started (a rollback ref exists) before something forced a hold.

## `logs/<ts>.trace.log`

The unabridged record of one run, written live as it happens: session id and model, every line of
the model's own prose and thinking, every tool call **with all of its arguments**, every tool
result, the child's stderr, and the full error text on failure. Gitignored — it's scratch for
debugging a run, not a durable artifact; `logs/<ts>.md` is the artifact.

Nothing is ever truncated in this file, and the terminal echo is unclipped too by default —
clipping the echo meant the half of a run worth reading (the model's prose, a failing command's
output) was routinely cut mid-sentence. `FLO_VERBOSE=0 flo …` puts the per-line caps back
(12 lines / 2000 chars, with a `[clipped …]` marker) for a long run you only want to watch tick
over; `tail -f` on the path each phase announces reads the full record either way.

Every line — terminal and file — carries a role gutter, `[HH:MM:SS] <role> …`, so the three things
that used to look identical are separable at a glance:

| role | what it is | terminal |
| --- | --- | --- |
| `you` | your own words: an answer to a `NEED_INPUT` question | yellow — the only yellow in the stream |
| `claude` | the model's prose, and any question it asks you | cyan label, body left in your terminal's own color (it holds code) |
| `think` | its thinking | dimmed — there, but recedes |
| `call` | a tool and **every** argument it was given | blue label, body uncolored |
| `result` | that tool's output, or `error` if it failed | dim / red |
| `flo` | session id, model, heartbeat, bookkeeping | dim |

The human's input prompt is `you > `, the same label the stream uses for those lines.

## Commands

One script, `~/Documents/flo/bin/flo`, dispatching on the first argument. Every subcommand resolves
its target ticket the same way: an explicit `<TICKET>` argument if the command takes one, otherwise
read from the current directory — walking up to find a `context.md`.

### Writing the text: `$EDITOR`, not the shell

`new`, `ask` and `do` all take their text as one quoted argument — which is fine for a
line and hostile for a paragraph: zsh drops into `dquote>`, Enter is ambiguous (`^J` is
`accept-line`, not "newline"), and a stray one submits half a question. So **omit the quoted
argument** and flo opens `$FLO_EDITOR`/`$VISUAL`/`$EDITOR` (default `vi`) on a temp file instead,
git-commit style: write as many lines as you like, `#` lines are ignored, save and quit to submit,
save nothing to abort. Non-tty stdin is read straight through, so `flo ask < notes.md` and heredocs
also work.

The editor is wired to `/dev/tty`, not to this process's stdout — `flo new` runs inside `$(...)` in
the shell wrapper, and an editor drawing into a captured stdout paints nothing. For the same reason
a `NEED_INPUT` prompt falls back to reading `/dev/tty` when stdin was a pipe, instead of taking an
`EOFError` after the investigation has already been paid for.

Multi-line text stays single-line where it has to: the `## Rn - …` heading and the commit subject
take the first line, the body keeps all of it, and a multi-line question is quoted line by line in
`context.md`.

**Pasting an image**: the image on the clipboard is written
to `<ticket>/assets/<ts>.png` and referenced from the text as `![pasted](assets/<ts>.png)` — visible
below the cursor while you write, appended to the question when you passed one inline. The `ask` and
`execute` prompts both say that such a path is a real file relative to the model's cwd, and
`assets_in` stages the referenced files with the commit so the reference doesn't rot. Extraction is
`osascript` reading `«class PNGf»` — nothing to install. There is no flag: a *new* image attaches, and the
digest of the last one taken is kept in `.flo-clip` so the same image never rides along twice.
That distinction is the whole reason a flag isn't needed — there is almost always *some* image on a
clipboard, and one left over from an hour ago must not follow an unrelated question, but a
screenshot you just took is unambiguous.

The clipboard is checked **twice**: once before the editor opens (the reference is seeded below the
cursor, where you can see it and delete the line if you don't want it) and again when you save.
Checking only at launch was wrong in the ordinary case — you think of the screenshot while you are
already writing the question, and copying it then did nothing, because pasting an image into a
terminal editor cannot work: it isn't text. The digest makes the second look free; it fires only if
a new image appeared. The editor's hint says so, since "copy it now, then save" is not guessable.

**`flo clip`** is the same read as a command, for pasting *interactively* while the editor is open.
A terminal cannot hand an image to a text editor — a TTY carries text, and ⌘V sends the clipboard's
*text* flavour, which an image-only clipboard does not have. Claude Code's own ⌘V works by reading
the pasteboard itself, not by receiving anything through the terminal, and this is that read:

```vim
" one line in ~/.vimrc — \p inserts a reference to whatever image is on the clipboard
nnoremap <leader>p :r !$HOME/Documents/flo/bin/flo clip<CR>
```

The script path, not `flo`: the installed `flo` is a shell *function*, and `:r !` runs a
non-interactive shell that never sources `.zshrc`. `FLO_ASSETS` is exported into the editor's
environment so the mapping needs no argument — the file the editor has open is a temp file, nowhere
near the ticket. stdout is the reference and nothing else; pressing the mapping twice for the same
image reuses the file already written rather than duplicating the bytes.

### `flo new <TICKET> ["<brief>"]`
Scaffolds `context.md`, `logs/`, `assets/`, and records `<brief>` as the first `note` entry.
Commits the scaffold. Prints the folder's path and nothing else, so the installed shell function
(see *Install*) can `cd` you there.

### `flo ask ["<question>"]`
One `claude -p` call with **Read/Grep/Glob/Bash and no Edit/Write** — read-only by construction, not
by instruction, which is what makes it safe to fire off without ceremony. Ticket inferred from cwd.
The question and the answer land in `context.md` as one entry, headed by the model's `SUMMARY:` line.

### `flo do ["<what to do>"]`
The write verb. Two calls with a human between them:

1. **Plan call** — same read-only tool list, told to plan and not act. Its output goes to the
   terminal and to the log's `## Plan`.
2. **Confirm** — a real y/N prompt in your terminal. On no: the log is written with
   `outcome: declined` and nothing else happens.
3. **Execute call** — on yes, a second call with Edit/Write and every registered repo checkout on
   `--add-dir`, to make the rollback ref, the edits, run that repo's checks, and commit in each
   touched repo. Never pushes, never opens an MR.

`context.md` gets one entry: what you asked, and a pointer to `logs/<ts>.md`. The plan and the
execution transcript stay in the log, which is never sent in a preamble — nobody re-reads a plan,
and it would dominate every later question.

## The preamble

Everything sent ahead of your own words. It was **99.5%** of an `ask` when it pasted `context.md`
whole: ~5,900 tokens of history wrapped around a 25-token question, re-sent and re-paid on every
run. So it doesn't send the file any more:

| part | at 40 entries |
|---|---|
| the index (`grep -n '^### '`, line numbers included) | ~900 tok |
| the newest entries, in full, capped by a byte budget | ~750 tok |
| **total** | **~1.7k tok**, against ~15k for the whole file |

Measured across all eight tickets after the migration: **52,809 → 7,494 tokens, 86% smaller.**

Three rules hold it there:

1. **Never invite a full read.** The prompt does not say "older history is in context.md" — that is
   an invitation to `cat` it, which moves the cost into a tool result and adds a round trip. It says
   the index is *complete*, and gives the way to expand exactly one entry: `sed -n 'A,Bp'`.
2. **Latest only unless the question says otherwise.** Ranking headings by relevance is a guess, and
   a model guessing wrong reads more, not less. The newest entries are assumed relevant; anything
   older needs the question to reach back for it. No flag — you say "like we decided earlier" and it
   has license.
3. **Volatile part last.** Boilerplate, then index, then recent entries, then your question. A
   prefix that stays byte-identical between runs can be cached; one that changes at the top pays
   full price every time.

The honest limit: an instruction is not a guarantee, and nothing in flo can stop a model reading the
file — it has Bash. What the index does is remove every *reason* to, by making the cheap path the
complete one. The hard ceiling, when the index itself gets long (~150 entries, ~13KB), is to archive
the oldest entries into `context-<n>.md` and leave one index line pointing at it. Not before.

**`FLO_MODEL`** picks the model for the call (`FLO_MODEL=opus flo ask …`). Unset means whatever
`claude` itself defaults to, so flo holds no opinion that can go stale. A cheap model is worth it
for mechanical lookups; it is not worth it for judgment, because a confident wrong premise from a
cheap summariser is paid for twice.

## Install

`install.sh` installs both the script and a shell function into your `.zshrc`/`.bashrc`:

```sh
flo() {
  local out
  out=$(~/Documents/flo/bin/flo "$@") || { echo "$out" >&2; return 1; }
  echo "$out"
  [ -d "$out" ] && cd "$out"      # only `flo new` prints a path
}
```

Only `flo new`'s stdout is the created folder's path and nothing else, so the function can `cd`
into it without guessing. Every other subcommand's output is just echoed. The function exists
because a script run as a normal subprocess can never change its parent shell's directory, no
matter what it prints.

## Non-goals

- **A separate approve command.** Cut — the y/N prompt inside `do` is the approval.
- **A commit-type vocabulary.** Every command writes a plain one-line description of what it did.
- **Requirement ids and statuses.** Deleted, with the file that held them — see *Who writes what*.
- **A second record file.** `context.md` holds the ask and what came back, in one entry. A
  `findings.md` or a `requirements.md` alongside it just splits one exchange across two files.
- **Pushing or opening MRs.** `do`'s hard boundary.
- **Autonomous iteration.** The CLI cannot proceed past a judgment call it can't resolve — "reach a
  human" means a real terminal prompt inside the `flo do` invocation.
- **A review-then-execute gate.** No separate plan/act pair with a hash check between them — `do`
  runs both back to back, so there's no gap to guard.
- **Folding `do` into `ask`.** Tempting (`ask` is 73% of use), and wrong: `ask` is safe to fire off
  without thinking *because* it is mechanically read-only — no Edit/Write in its tool list, so no
  prompt can talk it into changing a file. Give it write access and every question needs the plan
  gate and a rollback ref, and you stop asking questions.
- **Mining a chat transcript for intent.** Every command takes the human's words as a real CLI
  argument. There is nothing to reconstruct.

## Known risks

1. **`claude -p`'s permission model for the two headless calls needs a real decision, not a
   default.** The plan call should be read-only-safe by construction; the execute call needs write
   access to target repos and possibly to sensitive read paths. Decide a scoped permission mode
   deliberately in the implementation plan.
2. **Repo inference from prose is unproven at scale.** Fine for a single repo found from one clear
   sentence; a ticket touching several repos with sparser prose might not resolve as cleanly — worth
   watching, not worth a structured fallback until a real case proves it's needed.
3. **The y/n prompt assumes a human is watching in real time.** If `flo do` is ever run
   unattended (cron, CI), the prompt has no one to answer it. Out of scope — this design is for a
   person at a terminal.
