"""flo: one repository for every agent chat, and one command for working a piece of work.

Dispatch lives here, with the help text next to the code it describes so the two cannot drift.
"""
import json
import os
import re
import shutil
import sys
from pathlib import Path

from . import agents, config, record, runner, sync, terminal
from .terminal import die

HELP = {
    "flo": """\
flo: every agent chat in one repo, and one command for working a piece of work.

usage:
  flo [-a <agent>] [-m <model>] [<NAME>] ["<anything>"]   ask or change; read-only unless you approve
  flo new <NAME> ["<brief>"]      start a chat folder and cd into it (optional: flo <NAME> does it)
  flo brief [<NAME>]              print what an agent should know before working on it
  flo thread <CHAT> [<THREAD>]    show, set or clear (-) the thread a chat belongs to
  flo related <CHAT> <OTHER>...   cross-reference chats, both ways
  flo config [<key> <value>]      show or change settings: agent, model, summary_model, brain_model
  flo sync [--daily|--backfill]   record the chat that just ended (Stop hooks); --daily: summarise
                                  and file the last days' chats (launchd); --backfill: onboarding
  flo clip                        save the clipboard image into the chat and print a reference
  flo help [<command>]            this text, or one command's

<NAME> is a chat (one folder: `billing-portal-css-20261108`) or a thread that groups chats (a ticket
id such as PROJ-2041, or a slug such as security-audit-findings). It comes from the first
argument, else the chat folder you are in, else your git branch. A thread resolves to its newest
chat. Leave the text off to write it in $EDITOR; a screenshot copied just before is attached.

examples:
  flo PROJ-2041 "why does the invoice export POST return 409?"
  flo billing-portal-css-loading "where do we start?"
  flo -m opus PROJ-2041 "review the whole approach"
  flo -a cursor PROJ-2041 "same question, through cursor-agent"
  flo "make the summary card sticky on the settings page"   (inside a chat or on a branch)
  flo thread billing-portal-css-20261108 PROJ-2041
  flo config agent cursor

Chats from Claude Code, Cursor (IDE and cursor-agent) and Codex are all recorded; -a picks which
agent runs flo's own calls (claude or cursor).

environment: FLO_DATA=<path>[:<path>] where workflows/ live, overriding config.toml's `data`
             FLO_AGENT / FLO_MODEL / FLO_SUMMARY_MODEL override config.toml for one shell
             FLO_VERBOSE=0 clips terminal output
             FLO_TICKET_PREFIXES=ABC,XYZ adds ticket prefixes recognised in chat text""",
    "run": """\
usage: flo [-a <agent>] [-m <model>] [<NAME>] ["<anything>"]

<NAME> counts as a name when it already exists, is a ticket id, or contains - _ . or a digit, so
`flo why does it fail` stays a question. A plain-word chat is made with: flo new <word>.

One read-only call answers. If the request needs file changes it shows a plan and asks y/N; only a
yes starts a second call with Edit/Write, which makes a rollback ref, edits, runs the repo's checks
and commits in each repo it touched. It never pushes. The exchange lands in context.md.

examples:
  flo PROJ-2041 "which service owns INVOICE_PDF_EXPORT_CREATE?"
  flo "add a unit test for the 409 case"        (chat from the folder or branch you are in)
  flo PROJ-2041                              (opens $EDITOR for the text)
  flo PROJ-2041 < notes.md                   (text from a file)
  flo -m opus my-spike "is this design sound?"  (model for this run only)
  flo -a cursor my-spike "try it with cursor"   (agent for this run only)

Read-only is enforced by the agent: Claude gets no Edit/Write tools, Cursor runs in --mode ask.""",
    "config": """\
usage: flo config [<key> <value>]

Settings live in config.toml at the code repo's root, committed so every machine shares them.
  agent           runs flo's calls and summaries: claude or cursor     default: claude
  model           flo's own calls        default: sonnet on claude, the agent's own elsewhere
  summary_model   session summaries      default: haiku on claude, the agent's own elsewhere
  brain_model     filing and state of play  default: opus on claude, the agent's own elsewhere

One key is machine-local, kept in config.local.toml, which is gitignored and never committed:
  data            where workflows/ live: one path, or several separated by ':' (reads span all of
                  them, writes go to the first). Unset means the code repo itself.
It has to be local, because which data repo a machine writes to is a property of the machine: the
office Mac writes to flo-work and this one to flo-personal.

First match wins: a flag (-a, -m), FLO_DATA / FLO_AGENT / FLO_MODEL / FLO_SUMMARY_MODEL /
FLO_BRAIN_MODEL, config.local.toml, config.toml, default.
Model names are per agent (claude: sonnet, opus; cursor: see cursor-agent --list-models), so
set model again after switching agent. An empty value goes back to the default.

examples:
  flo config                     (show current values and where each comes from)
  flo config model opus
  flo config data ~/Documents/flo-personal
  flo config data ~/Documents/flo-personal:~/Documents/flo-work   (write first, read both)
  flo config model ""            (back to the default)""",
    "new": """\
usage: flo new <NAME> ["<brief>"]

Creates workflows/<NAME>/ with context.md in the first data root, records the brief as the first
note, commits, and prints the folder (the installed shell function cd's you there). A name you type
is used as you typed it; only the names flo mints itself carry a -YYYYMMDD suffix. A name is
letters, digits, - _ and . only.

examples:
  flo new PROJ-1234 "summary card is not sticky"
  flo new customer-cannot-export              (brief in $EDITOR)""",
    "brief": """\
usage: flo brief [<NAME>] [--hook]

Prints what any agent should read before working on it, about 1.5k tokens. For a chat: its index,
and the rolling "where this stands" block, or its newest entries when it has none yet. For a thread:
the derived list of its chats with a one-line summary each, so the cost stays flat however many
chats the thread accrues. --hook prints it as SessionStart hook JSON, and nothing outside a chat.

examples:
  flo brief PROJ-2041                        (the thread: every chat about that ticket)
  flo brief billing-portal-css-20261108            (one chat)
  flo brief                                     (from the folder or branch you are in)""",
    "thread": """\
usage: flo thread <CHAT> [<THREAD> | -]

A thread groups the chats about one piece of work without nesting them: the chat keeps its own
folder and names its thread, and flo derives workflows/_threads/<THREAD>.md from them on every
sync. A thread is a ticket id (PROJ-2041) or a slug (security-audit-findings).

With no <THREAD>, prints the chat's thread and the other chats in it. `-` removes it.

examples:
  flo thread billing-portal-css-20261108 PROJ-2041
  flo thread wezterm-tuning-20261103 wezterm-config-tuning
  flo thread billing-portal-css-20261108 -         (out of the thread)
  flo thread billing-portal-css-20261108           (what thread is it in?)""",
    "related": """\
usage: flo related <CHAT> <OTHER>...

Cross-references chats that are not the same work but bear on each other. Written into both
context.md files as a relative link, so following it works when browsing on GitHub too. Use a
thread instead when the chats really are one piece of work.

examples:
  flo related billing-portal-css-20261108 login-redirect-401-20261020""",
    "sync": """\
usage: flo sync [--daily | --backfill [--yes]] [--quiet]

Each pass copies chats into workflows/<name>/sessions/ in the first data root, filed by rule (the
chat folder you were in, your branch, or a ticket id mentioned) or into workflows/_inbox/, and
commits. One chat gets one folder; threads group them.

  (no flag)    The chat that just ended, no model calls. Run by a Stop hook it records only the
               chat that hook is about (its JSON on stdin); run by hand, every new or grown chat.
  --daily      The once-a-day pass (the LaunchAgent at 09:00, or on wake if the Mac slept through
               it): every chat a hook missed, a summary_model (Haiku) summary and title of at most
               5 words for each finished chat of the last 3 days, then brain_model (Opus) files the
               inbox, 40 chats per call, and refreshes the "where this stands" block of up to 6
               chats that moved.
  --backfill   Onboarding, once per machine: every chat already on it, then brain_model files the
               ones no rule placed from their titles. History is never summarised. Says how many
               calls that is and asks first; --yes skips the question.

examples:
  flo sync
  flo sync --daily
  flo sync --backfill""",
    "clip": """\
usage: flo clip

Saves the clipboard image into the chat's assets/ and prints a markdown reference to it, for an
editor mapping such as:  nnoremap <leader>p :r !~/Documents/flo/bin/flo clip<CR>""",
}

RETIRED = {
    "ask": 'use flo "<question>": it is read-only unless you approve a plan',
    "do": 'use flo "<what to do>": it plans, asks y/N, then makes the change',
    "execute": 'use flo "<what to do>"',
}
for retired in ("requirement", "review", "revise", "commit"):
    RETIRED[retired] = 'gone; flo "<text>" covers it'


def wants_help(args):
    return any(arg in ("-h", "--help") for arg in args)


def reject_unknown_flags(command, args, allowed=()):
    """An unknown `-x` is an error, never a name or a question."""
    for arg in args:
        if arg.startswith("-") and arg != "-" and arg not in allowed:
            die(f"unknown option '{arg}' for {command}. See: flo help {command}")


def resolve_target_or_die(explicit=None):
    name = explicit or record.resolve_target(Path.cwd())
    if not name:
        die("nothing named here. Name a chat or thread (flo PROJ-1234 \"...\" or flo my-topic "
            "\"...\"), cd into workflows/<name>, or check out a branch that carries the ticket id.")
    return name


def chat_for_run(name):
    """(the chat folder a run records into, its thread). A thread is not a folder: a run on one
    continues its newest chat, or opens a new folder inside it when it has none yet."""
    if record.chat_exists(name):
        return name, record.thread_of(name)
    if record.is_thread(name):
        members = record.thread_members(name)
        return (members[0], name) if members else (record.mint_name(name), name)
    return name, None


def runnable_agent_or_die(name):
    agent = agents.named(name)
    if not agent:
        die(f"unknown agent '{name}'. flo can run: {', '.join(agents.runnable_names())}")
    if not getattr(agent, "RUNNABLE", True):
        die(f"{name} chats are recorded, but flo cannot run calls through {name} yet. "
            f"Use one of: {', '.join(agents.runnable_names())}")
    return agent


def check_name(name):
    if not record.NAME.fullmatch(name):
        die(f"'{name}' is not a usable name: letters, digits, - _ and . only, and it cannot start "
            f"with '_' (which is reserved for _inbox and _threads)")
    if name in COMMANDS or name in RETIRED or name == "help":
        die(f"'{name}' is a flo command, so it cannot be a chat name")
    return name


def looks_like_name(word):
    """Whether the first word of `flo <word> ...` names a chat or thread rather than starting a
    question. Plain words never do unless that chat already exists, so `flo why does it fail` is a
    question."""
    if not record.NAME.fullmatch(word) or word in COMMANDS:
        return False
    return (word in record.chat_names() or record.is_thread(word)
            or bool(re.search(r"[-_.0-9]", word)))


# --- commands --------------------------------------------------------------------------------

def cmd_new(args):
    reject_unknown_flags("new", args)
    if not args:
        die('usage: flo new <NAME> ["<brief>"]')
    name = check_name(args[0])
    folder = record.chat_dir(name)
    if folder.exists():
        die(f"{folder} already exists")
    (folder / "assets").mkdir(parents=True)
    try:
        brief = terminal.text_from(args[1:], "new", folder / "assets")
    except SystemExit:
        shutil.rmtree(folder)
        raise
    with record.locked():
        record.ensure_chat(name, brief)
        record.commit([folder / "context.md", *record.assets_in(brief, folder)],
                      f"flo new {name}: {record.first_line(brief)}")
    print(folder)   # stdout is exactly the path: the shell function cd's into it


def cmd_brief(args):
    hook = "--hook" in args
    reject_unknown_flags("brief", args, allowed=("--hook",))
    names = [arg for arg in args if not arg.startswith("-")]
    if hook:
        payload = {}
        try:
            payload = json.load(sys.stdin) if not sys.stdin.isatty() else {}
        except json.JSONDecodeError:
            pass
        name = record.resolve_target(Path(payload.get("cwd") or Path.cwd()))
        if name and record.has_record(name):
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": "SessionStart", "additionalContext": record.brief(name)}}))
        return
    name = resolve_target_or_die(names[0] if names else None)
    if not record.has_record(name):
        die(f"no record for {name} yet. It appears after the first chat about it, or: flo new {name}")
    print(record.brief(name))


def cmd_thread(args):
    reject_unknown_flags("thread", args, allowed=("-",))
    if not args:
        die("usage: flo thread <CHAT> [<THREAD> | -]")
    name = args[0]
    if not record.chat_exists(name):
        die(f"no chat called {name}. Chats are folders under workflows/; threads group them, so "
            f"name the chat first: flo thread <CHAT> {name}")
    if len(args) == 1:
        thread = record.thread_of(name)
        if not thread:
            print(f"{name} is in no thread")
            return
        others = [member for member in record.thread_members(thread) if member != name]
        print(f"{name} is in thread {thread}")
        for member in others:
            print(f"  {member} — {record.chat_summary(member)}")
        return
    if len(args) != 2:
        die("usage: flo thread <CHAT> [<THREAD> | -]")
    thread = "" if args[1] == "-" else check_name(args[1])
    with record.locked():
        changed, removed = record.set_thread(name, thread)
        record.commit(changed, f"flo thread: {name} -> {thread or '(none)'}", removed=removed)
    print(f"{name} is now in thread {thread}" if thread else f"{name} is in no thread")


def cmd_related(args):
    reject_unknown_flags("related", args)
    if len(args) < 2:
        die("usage: flo related <CHAT> <OTHER>...")
    for name in args:
        if not record.chat_exists(name):
            die(f"no chat called {name}")
    with record.locked():
        changed = record.add_related(args[0], args[1:])
        record.commit(changed, f"flo related: {args[0]} <-> {', '.join(args[1:])}")
    print(f"{args[0]} <-> {', '.join(args[1:])}")


def cmd_sync(args):
    reject_unknown_flags("sync", args, allowed=("--daily", "--backfill", "--yes", "--quiet"))
    quiet = "--quiet" in args
    if "--daily" in args and "--backfill" in args:
        die("pick one: --daily or --backfill")
    if "--daily" in args:
        sync.sync(quiet=quiet)
        sync.summarise(quiet=quiet)
        sync.file_inbox(quiet=quiet)
        sync.restate(quiet=quiet)
    elif "--backfill" in args:
        backfill(confirmed="--yes" in args)
    else:
        payload = {}
        if not sys.stdin.isatty():
            try:
                payload = json.load(sys.stdin)
            except json.JSONDecodeError:
                pass
        sync.sync(quiet=quiet, only=sync.hook_transcripts(payload))


def backfill(confirmed):
    sync.sync()
    waiting = len(sync.inbox_waiting())
    if not waiting:
        print("flo backfill: nothing in the inbox to file")
        return
    calls = -(-waiting // sync.FILINGS_PER_CALL)
    question = (f"File {waiting} inbox chat(s) with {config.get('brain_model') or 'the default model'}: "
                f"{calls} call(s). Go ahead? [y/N]")
    if not confirmed and terminal.ask_human(question).lower() != "y":
        print("flo backfill: recorded, not filed. They wait in workflows/_inbox/ for the daily pass.")
        return
    sync.file_inbox()


def cmd_config(args):
    reject_unknown_flags("config", args)
    if not args:
        for key in config.KEYS:
            value, source = config.lookup(key)
            print(f"{key} = {value or '-'}   ({source})")
        print(f"data = {os.pathsep.join(str(root) for root in record.DATA_ROOTS)}"
              f"   ({config.lookup('data')[1]})")
        return
    if len(args) == 1 and args[0] in config.ALL_KEYS:
        # one key, bare value: what a script wants, such as install.sh checking the data roots
        print(os.pathsep.join(str(root) for root in record.DATA_ROOTS) if args[0] == "data"
              else config.get(args[0]) or "")
        return
    if len(args) != 2 or args[0] not in config.ALL_KEYS:
        die(f"usage: flo config <key> <value>, keys: {', '.join(config.ALL_KEYS)}")
    key, value = args
    if key == "agent" and value:
        runnable_agent_or_die(value)
    if key == "data" and value:
        for entry in value.split(os.pathsep):
            if not Path(entry).expanduser().is_dir():
                die(f"no such directory: {entry}")
    config.set_value(key, value)
    where = ("config.local.toml, not committed: it is per machine"
             if key in config.LOCAL_KEYS else "config.toml and committed")
    print(f"{key} = {value or '(default)'} (saved to {where})"
          + ("\n      FLO_DATA is set in this shell and wins; unset it or open a new shell"
             if key == "data" and os.environ.get("FLO_DATA") else ""))


def cmd_clip(args):
    reject_unknown_flags("clip", args)
    if os.environ.get("FLO_ASSETS"):
        assets = Path(os.environ["FLO_ASSETS"])
    else:
        name, _ = chat_for_run(resolve_target_or_die())
        assets = record.chat_dir(name) / "assets"
    image = terminal.clipboard_image(assets, force=True)
    if not image:
        die("no image on the clipboard")
    print(f"![pasted]({image})")


ANSWER_PROMPT = """{brief}

You are running `flo` for {name}. Your cwd is its folder. An `assets/...` path is a real file \
relative to your cwd, a pasted screenshot: Read it, it is part of what was asked.

This call is read-only: investigate and answer, never change anything.
If the request needs files changed, give the answer so far, then a plan as markdown (readiness \
findings, what is in scope, what is deferred and why, risk), then a line of exactly CHANGES_NEEDED.
End with a final line of exactly:
SUMMARY: <under 100 chars: what you concluded. It becomes this entry's heading, the only index \
anyone reads, so say the finding, not the topic.>

{need_input} (use that instead of SUMMARY if you need to ask, never both.)

The request:
{text}"""

CHANGE_PROMPT = """{brief}

The plan below was approved by a human at a terminal prompt just now. Carry it out.

Approved plan:
---
{plan}
---

Rules:
- Make a rollback ref (a tag or a branch at HEAD) in each repo before you change it.
- Make the edits, run that repo's checks, commit in each touched repo in its commit style. Never \
push, never open an MR.
- Do not edit this chat's context.md: report what happened and flo records it.

Structure your output under ## Execution, ## Checks, ## Outcome. End with a final line of exactly:
SUMMARY: <under 100 chars: what actually changed.>

{need_input} (use that instead of SUMMARY if you need to ask, never both.)

What was asked:
{text}"""


def record_answer_to(folder):
    """Records a NEED_INPUT exchange the moment it happens, so it survives a run that later fails."""
    def record_answer(question, answer):
        record.write_entry(folder / "context.md",
                           f"{record.now_parts()[1]} · note · asked: {record.headline(question)}",
                           f"{record.quote(question)}\n\n{record.quote(answer)}",
                           "flo: recorded an answer", record.assets_in(answer, folder))
    return record_answer


def write_log(path, outcome, request, plan, execution=""):
    path.write_text(
        f"---\noutcome: {outcome}\n---\n\n# flo change\n\n## Asked\n\n{record.quote(request)}\n\n"
        f"## Plan\n\n{plan}\n\n{execution.rstrip()}\n")


def cmd_run(args):
    """The one command: read-only answer, and a write call only after a human approves a plan."""
    overrides = {}
    while args and args[0] in ("-a", "--agent", "-m", "--model"):
        if len(args) < 2:
            die(f"{args[0]} needs a value, such as: flo -a cursor -m opus \"...\"")
        overrides["agent" if args[0] in ("-a", "--agent") else "model"] = args[1]
        args = args[2:]
    reject_unknown_flags("flo", args)
    agent = runnable_agent_or_die(config.get("agent", overrides.get("agent")))
    if "model" in overrides:
        model = overrides["model"]
    elif agent.NAME != config.get("agent"):
        # -a switched agent for this run: the configured model names a model of the other agent.
        model = config.MODEL_DEFAULTS.get(agent.NAME, {}).get("model")
    else:
        model = config.get("model")
    explicit = args[0] if args and looks_like_name(args[0]) else None
    name, thread = chat_for_run(resolve_target_or_die(explicit))
    with record.locked():
        folder, created = record.ensure_chat(name, thread=thread)
        if created or thread:
            changed, removed = record.refresh_threads([thread])
            record.commit([folder / "context.md", *changed], f"flo new {name}", removed=removed)
    context = folder / "context.md"
    text = terminal.text_from(args[1:] if explicit else args, "request", folder / "assets")

    stamp = record.utc_stamp()
    (folder / "logs").mkdir(exist_ok=True)
    trace = folder / "logs" / f"{stamp}.trace.log"
    on_answer = record_answer_to(folder)
    roots = [str(record.ROOT), *(str(root) for root in record.DATA_ROOTS)]
    label = f"{name} (thread {thread})" if thread else name
    shared = {"name": label, "text": text, "need_input": runner.NEED_INPUT_RULE}

    terminal.status(f"flo: working on {label} with {agent.NAME} ({model or 'default model'})... "
                    f"(live trace: tail -f {trace})")
    answer, error = runner.run_until_answered(
        agent, ANSWER_PROMPT.format(brief=record.brief(name), **shared), folder, False,
        roots, trace, model, on_answer, folder / "assets")
    if answer is None:
        die(f"the call failed:\n{error}")
    body, summary = runner.split_trailer(answer, "SUMMARY", record.headline(text))
    summary = record.headline(summary)
    needs_changes = "\nCHANGES_NEEDED" in f"\n{body}"
    body = "\n".join(line for line in body.splitlines() if line.strip() != "CHANGES_NEEDED").strip()
    print("\n" + terminal.banner(" ANSWER ", terminal.ANSWER_BAR) + "\n\n" + body + "\n")
    question_assets = record.assets_in(text, folder)

    if not needs_changes:
        record.write_entry(context, f"{record.now_parts()[1]} · ask · {summary}",
                           f"{record.quote(text)}\n\n{body}", f"flo ask: {summary}",
                           [trace, *question_assets])
        return

    log = folder / "logs" / f"{stamp}.md"
    if terminal.ask_human("Make these changes? [y/N]").lower() != "y":
        write_log(log, "declined", text, body)
        record.write_entry(context, f"{record.now_parts()[1]} · ask · {summary} (changes declined)",
                           f"{record.quote(text)}\n\n{body}", f"flo ask: {summary}",
                           [log, trace, *question_assets])
        print(f"flo: declined, nothing changed. {log}")
        return

    # One change run per chat at a time: two would edit the same checkouts. Reads never wait.
    try:
        with record.locked(f"change-{name}", wait=False):
            terminal.status(f"flo: making the changes... (live trace: tail -f {trace})")
            result, error = runner.run_until_answered(
                agent, CHANGE_PROMPT.format(brief=record.brief(name), plan=body, **shared), folder,
                True, roots, trace, model, on_answer, folder / "assets")
    except BlockingIOError:
        die(f"another flo run is already changing files for {name}. Wait for it, then rerun.")
    if result is None:
        write_log(log, "abandoned", text, body, error or "")
        record.write_entry(context, f"{record.now_parts()[1]} · do · abandoned: {summary}",
                           f"{record.quote(text)}\n\nlogs/{log.name}", "flo do: abandoned",
                           [log, trace, *question_assets])
        die(f"the change call failed, see {log}")
    execution, change_summary = runner.split_trailer(result, "SUMMARY", summary)
    change_summary = record.headline(change_summary)
    print("\n" + execution + "\n")
    write_log(log, "done", text, body, execution)
    record.write_entry(context, f"{record.now_parts()[1]} · do · {change_summary}",
                       f"{record.quote(text)}\n\nlogs/{log.name}", f"flo do: {change_summary}",
                       [log, trace, *question_assets])
    print(f"flo: done. {log}")


COMMANDS = {"new": cmd_new, "brief": cmd_brief, "config": cmd_config, "sync": cmd_sync,
            "clip": cmd_clip, "thread": cmd_thread, "related": cmd_related}


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("help", "-h", "--help"):
        topic = args[1] if len(args) > 1 else "flo"
        print(HELP.get(topic, HELP["flo"]))
        return
    if args and args[0] in RETIRED:
        die(f"'{args[0]}' is retired: {RETIRED[args[0]]}")
    if args and args[0] in COMMANDS:
        command, rest = args[0], args[1:]
        if wants_help(rest):
            print(HELP[command])
            return
        COMMANDS[command](rest)
        return
    if wants_help(args):
        print(HELP["run"])
        return
    cmd_run(args)
