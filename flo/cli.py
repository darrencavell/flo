"""flo: one repository for every agent chat, and one command for working a ticket.

Dispatch lives here, with the help text next to the code it describes so the two cannot drift.
"""
import json
import os
import re
import shutil
import sys
from pathlib import Path

from . import record, runner, sync, terminal
from .terminal import die

HELP = {
    "flo": """\
flo: every agent chat in one repo, and one command for working a ticket.

usage:
  flo [<TICKET>] ["<anything>"]   ask or change something; read-only unless you approve a plan
  flo new <TICKET> ["<brief>"]    start a ticket folder and cd into it (optional: chats create it)
  flo brief [<TICKET>]            print what an agent should know before working the ticket
  flo sync [--summarize]          record agent sessions into the repo (hooks run this for you)
  flo clip                        save the clipboard image into the ticket and print a reference
  flo help [<command>]            this text, or one command's

The ticket comes from the first argument, else the ticket folder you are in, else your git branch.
Leave the text off to write it in $EDITOR. A screenshot copied just before is attached.

examples:
  flo PROJ-2041 "why does the invoice export POST return 409?"
  flo "make the summary card sticky on the settings page"    (inside a ticket or branch)
  flo                                                               (opens $EDITOR)
  flo brief PROJ-2041

environment: FLO_MODEL=opus picks the model · FLO_VERBOSE=0 clips terminal output
             FLO_TICKET_PREFIXES=ABC,XYZ adds ticket prefixes recognised in chat text""",
    "run": """\
usage: flo [<TICKET>] ["<anything>"]

One read-only call answers. If the request needs file changes it shows a plan and asks y/N; only a
yes starts a second call with Edit/Write, which makes a rollback ref, edits, runs the repo's checks
and commits in each repo it touched. It never pushes. The exchange lands in context.md.

examples:
  flo PROJ-2041 "which service owns INVOICE_PDF_EXPORT_CREATE?"
  flo "add a unit test for the 409 case"        (ticket from the folder or branch you are in)
  flo PROJ-2041                              (opens $EDITOR for the text)
  flo PROJ-2041 < notes.md                   (text from a file)""",
    "new": """\
usage: flo new <TICKET> ["<brief>"]

Creates workflows/<TICKET>/ with context.md, records the brief as the first note, commits, and
prints the folder (the installed shell function cd's you there). Optional: any chat that mentions a
ticket id creates its folder on the next sync.

examples:
  flo new PROJ-1234 "summary card is not sticky"
  flo new customer-cannot-export              (a name works too, brief in $EDITOR)""",
    "brief": """\
usage: flo brief [<TICKET>] [--hook]

Prints the ticket's index and newest entries, about 1.5k tokens: what any agent should read before
working on it. --hook prints it as SessionStart hook JSON, and prints nothing outside a ticket.

examples:
  flo brief PROJ-2041
  flo brief                                     (ticket from the folder or branch you are in)""",
    "sync": """\
usage: flo sync [--summarize] [--quiet]

Copies new or grown agent sessions into sessions/, files each under its ticket (folder, branch, or
ticket id mentioned) or the day's journal/, and commits. --summarize also writes summaries for
finished sessions (up to 10 per run). The Stop hook and the LaunchAgent run this for you.

examples:
  flo sync
  flo sync --summarize""",
    "clip": """\
usage: flo clip

Saves the clipboard image into the ticket's assets/ and prints a markdown reference to it, for an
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
    """An unknown `-x` is an error, never a ticket name or a question."""
    for arg in args:
        if arg.startswith("-") and arg not in allowed:
            die(f"unknown option '{arg}' for {command}. See: flo help {command}")


def resolve_ticket_or_die(explicit=None):
    name = explicit or record.resolve_ticket(Path.cwd())
    if not name:
        die("no ticket here. Name one (flo PROJ-1234 \"...\"), cd into workflows/<ticket>, "
            "or check out a branch that carries the ticket id.")
    return name


def looks_like_ticket(word):
    return bool(record.TICKET_ID.fullmatch(word)) or word in record.ticket_names()


# --- commands --------------------------------------------------------------------------------

def cmd_new(args):
    reject_unknown_flags("new", args)
    if not args:
        die('usage: flo new <TICKET> ["<brief>"]')
    name = args[0]
    folder = record.ticket_dir(name)
    if folder.exists():
        die(f"{folder} already exists")
    (folder / "assets").mkdir(parents=True)
    try:
        brief = terminal.text_from(args[1:], "new", folder / "assets")
    except SystemExit:
        shutil.rmtree(folder)
        raise
    with record.locked():
        record.ensure_ticket(name, brief)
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
        name = record.resolve_ticket(Path(payload.get("cwd") or Path.cwd()))
        if name and (record.ticket_dir(name) / "context.md").exists():
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": "SessionStart", "additionalContext": record.brief(name)}}))
        return
    name = resolve_ticket_or_die(names[0] if names else None)
    if not (record.ticket_dir(name) / "context.md").exists():
        die(f"no record for {name} yet. It appears after the first chat about it, or: flo new {name}")
    print(record.brief(name))


def cmd_sync(args):
    reject_unknown_flags("sync", args, allowed=("--summarize", "--quiet"))
    quiet = "--quiet" in args
    sync.sync(quiet=quiet)
    if "--summarize" in args:
        sync.summarise(quiet=quiet)


def cmd_clip(args):
    reject_unknown_flags("clip", args)
    if os.environ.get("FLO_ASSETS"):
        assets = Path(os.environ["FLO_ASSETS"])
    else:
        assets = record.ticket_dir(resolve_ticket_or_die()) / "assets"
    image = terminal.clipboard_image(assets, force=True)
    if not image:
        die("no image on the clipboard")
    print(f"![pasted]({image})")


ANSWER_PROMPT = """{brief}

You are running `flo` for ticket {ticket}. Your cwd is the ticket folder. Repository facts \
(checkout path, checks, hotspots) are in {repos}/*.md. An `assets/...` path is a real file \
relative to your cwd, a pasted screenshot: Read it, it is part of what was asked.

You have Read/Grep/Glob/Bash and no Edit/Write: investigate and answer, never change anything.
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
- Make a rollback ref in each target repo before changing it (convention in its {repos}/*.md entry).
- Make the edits, run that repo's checks, commit in each touched repo in its commit style. Never \
push, never open an MR.
- Do not edit this ticket's context.md: report what happened and flo records it.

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
    reject_unknown_flags("flo", args)
    explicit = args[0] if args and looks_like_ticket(args[0]) else None
    name = resolve_ticket_or_die(explicit)
    with record.locked():
        folder, _ = record.ensure_ticket(name)
    context = folder / "context.md"
    text = terminal.text_from(args[1:] if explicit else args, "request", folder / "assets")

    stamp = record.utc_stamp()
    (folder / "logs").mkdir(exist_ok=True)
    trace = folder / "logs" / f"{stamp}.trace.log"
    on_answer = record_answer_to(folder)
    shared = {"ticket": name, "repos": record.REPOS, "text": text, "need_input": runner.NEED_INPUT_RULE}

    terminal.status(f"flo: working on {name}... (live trace: tail -f {trace})")
    answer, error = runner.run_until_answered(
        ANSWER_PROMPT.format(brief=record.brief(name), **shared), folder, runner.READ_TOOLS,
        [str(record.ROOT)], trace, on_answer, folder / "assets")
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

    # One change run per ticket at a time: two would edit the same checkouts. Reads never wait.
    try:
        with record.locked(f"change-{name}", wait=False):
            terminal.status(f"flo: making the changes... (live trace: tail -f {trace})")
            result, error = runner.run_until_answered(
                CHANGE_PROMPT.format(brief=record.brief(name), plan=body, **shared), folder,
                runner.WRITE_TOOLS, [str(record.ROOT), *repo_checkouts()], trace, on_answer,
                folder / "assets")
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


def repo_checkouts():
    paths = []
    for entry in sorted(record.REPOS.glob("*.md")):
        found = re.search(r"main checkout.*?`([^`]+)`", entry.read_text())
        if found:
            paths.append(os.path.expanduser(found.group(1)))
    return paths


COMMANDS = {"new": cmd_new, "brief": cmd_brief, "sync": cmd_sync, "clip": cmd_clip}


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
