"""flo: every agent chat recorded, and one command for finding what was said before.

Dispatch lives here, with the help text next to the code it describes so the two cannot drift.
"""
import json
import os
import sys
from pathlib import Path

from . import config, migrate, record, redact, sync
from .terminal import ask_human, die

HELP = {
    "flo": """\
flo: every agent chat recorded, and one command for finding what was said before.

usage:
  flo brief [<TERM>]              what was recorded about it; no term: the last two weeks
  flo sync [--daily|--backfill]   record the session that just ended (the Stop hooks)
  flo config [<key> <value>]      show or change settings: agent, model, summary_model, read, write
  flo redact --check [<PATH>]     report credentials in a file or the whole archive, changing nothing
  flo migrate [--apply]           convert an archive from the old one-folder-per-chat layout
  flo help [<command>]            this text, or one command's

One session, one folder: `workflows/<YYYYMMDD>-<HHMMSS>-<slug>-<sid8>/session.md`. Nothing groups
folders and nothing is routed — `workflows/INDEX.md` is regenerated from them on every sync, and `flo brief`
searches it.

examples:
  flo brief                       (what has been going on)
  flo brief billing-portal        (every session that mentions it)
  flo brief PROJ-2041             (a ticket id is just another search term)
  flo brief 20261109-032835-flat-folders-a3f9c1b2   (one session, by its folder)

Chats from Claude Code, Cursor (IDE and cursor-agent), Codex and Antigravity (agy) are all recorded;
the agent is in each file's frontmatter, not its path.

environment: FLO_DATA=<path>[:<path>] where workflows/ live, overriding read/write in config
             FLO_AGENT / FLO_MODEL / FLO_SUMMARY_MODEL override config.toml for one shell
             FLO_REDACT_LITERALS=<path> the denylist of exact values to scrub
             FLO_VERBOSE=0 clips terminal output""",
    "brief": """\
usage: flo brief [<TERM>] [--days <N>] [--hook]

Prints what was recorded about <TERM>: the matching lines of workflows/INDEX.md, newest first, each
naming the folder to open. A term is matched as a case-insensitive substring of the whole line, so a
ticket id, a repo name or one word of a title all find it. With no term, the last 14 days.

A <TERM> that is exactly a folder name briefs that one session: its summary, and the path to its
transcript.

Never prints the index whole — at 400 sessions that is about 15k tokens. Open one session from the
list, read its `## Turns` table, then one turn by its line range.

examples:
  flo brief                       (the last 14 days)
  flo brief --days 90             (further back)
  flo brief billing-portal
  flo brief PROJ-2041
  flo brief 20261109-032835-flat-folders-a3f9c1b2""",
    "config": """\
usage: flo config [<key> <value>]

Settings live in config.toml at the code repo's root, committed so every machine shares them.
  agent           runs flo's summaries: claude or cursor                 default: claude
  model           reserved for flo's own calls   default: sonnet on claude
  summary_model   session summaries              default: haiku on claude

Two keys are machine-local, kept in config.local.toml, which is gitignored and never committed:
  read            where workflows/ live: one path, or several separated by ':'. Every lookup spans
                  all of them, in order.
  write           the one root this machine records into. Always readable, whether listed or not.
They have to be local, because which data repo a machine records into is a property of the machine:
a work machine writes to flo-work and a personal one to flo-personal.

One key is read-only:
  home            where this code clone is (wherever it was cloned)

First match wins: FLO_DATA / FLO_AGENT / FLO_MODEL / FLO_SUMMARY_MODEL, config.local.toml,
config.toml, default. Model names are per agent (claude: sonnet, haiku; cursor: see
cursor-agent --list-models), so set model again after switching agent. An empty value restores the
default.

examples:
  flo config                      (show current values and where each comes from)
  flo config summary_model haiku
  flo config home                 (the code clone's path)
  flo config read ~/Documents/flo-personal:~/Documents/flo-work
  flo config write ~/Documents/flo-personal
  flo config model ""             (back to the default)""",
    "sync": """\
usage: flo sync [--daily | --backfill] [--quiet]

Copies sessions into workflows/<YYYYMMDD>-<HHMMSS>-<slug>-<sid8>/session.md in the write root,
regenerates workflows/INDEX.md, and commits. Nothing is routed: a session's folder is named from
its own title and id, and pinned so it never moves.

  (no flag)    The session that just ended, no model calls. Run by a Stop hook it records only the
               session that hook is about (its JSON on stdin); run by hand, every new or grown one.
  --daily      The once-a-day pass (the LaunchAgent at 09:00, or on wake if the Mac slept through
               it): every session a hook missed, then a summary_model (Haiku) summary and title for
               each session finished in the last 3 days. The summary's title replaces the one taken
               from the first prompt; the folder keeps the name it was minted with.
  --backfill   Onboarding, once per machine: every session already on it. History is not summarised.

examples:
  flo sync
  flo sync --daily
  flo sync --backfill""",
    "redact": """\
usage: flo redact --check [<PATH>]

Reports every credential redaction would replace, and changes nothing. With no path, scans every
session.md in every read root. Exits 1 when it finds something, so a hook or a script can gate on it.

Redaction itself is not a command: it runs inside `flo sync`, when a transcript is rendered, which is
before the value ever reaches a file in the data repo. Scrubbing later would be too late — by then
the secret is in a commit, and taking it out means rewriting every SHA after it.

Patterns cover provider tokens (ghp_, glpat-, sk-ant-, AKIA, xoxb-, AIza), JWTs, PEM private keys,
Authorization headers, URL passwords, and secret-ish keys assigned a literal. A value only a human
would recognise goes in the denylist, one per line, outside every repo:
  ~/.config/flo/redact-literals.txt   (or $FLO_REDACT_LITERALS)

examples:
  flo redact --check
  flo redact --check workflows/20261109-032835-flat-folders-a3f9c1b2/session.md""",
    "migrate": """\
usage: flo migrate [--apply] [--yes] [--root <PATH>]

Converts a data repo from the old layout — one folder per chat, many sessions inside it, grouped by
`_threads/` and with unrouted sessions in `_inbox/` — to one folder per session.

Each session becomes workflows/<YYYYMMDD>-<HHMMSS>-<slug>-<sid8>/session.md, named from its own title.
Every transcript is re-rendered on the way through, so redaction and the current frontmatter both apply.
`_threads/` and the old context.md files are removed, INDEX.md is written, and the sync state is
repointed. One commit.

Prints what it would do and changes nothing unless you pass --apply, which asks before writing;
--yes skips the question, for a run with no terminal to answer on. Old folder names do not survive:
find a session by topic with `flo brief <term>` instead. The old paths stay in git history, so tag
the repo first if you want a named point to come back to.

examples:
  flo migrate                                     (dry run: what would change)
  flo migrate --apply
  flo migrate --root ~/Documents/flo-personal --apply""",
}


def wants_help(args):
    return any(arg in ("-h", "--help") for arg in args)


def reject_unknown_flags(command, args, allowed=()):
    """An unknown `-x` is an error, never a term."""
    for arg in args:
        if arg.startswith("-") and arg != "-" and arg not in allowed:
            die(f"unknown option '{arg}' for {command}. See: flo help {command}")


def flag_value(args, name, convert=int):
    """The value of `--name <value>`, removed from `args`. Returns (args, value or None)."""
    if name not in args:
        return args, None
    at = args.index(name)
    if at + 1 >= len(args):
        die(f"{name} needs a value")
    try:
        value = convert(args[at + 1])
    except ValueError:
        die(f"{name} needs a number, not '{args[at + 1]}'")
    return args[:at] + args[at + 2:], value


# --- commands --------------------------------------------------------------------------------

def cmd_brief(args):
    hook = "--hook" in args
    args = [arg for arg in args if arg != "--hook"]
    args, days = flag_value(args, "--days")
    reject_unknown_flags("brief", args)
    term = args[0] if args else None
    if hook:
        # SessionStart. There is deliberately nothing here: BRAIN.md already tells the agent to run
        # `flo brief <term>` when a piece of work is named, and that is what produced every real use
        # of it. The old hook injected a brief only when the cwd sat inside a chat folder or the
        # branch carried a ticket id, which matched 11 of 433 sessions — and in a flat archive it
        # would match none. Injecting the recent list into every throwaway session instead would be
        # a fixed cost on all of them to serve the few where it matters.
        return
    print(record.brief(term, days=days or record.BRIEF_DAYS))


def cmd_sync(args):
    reject_unknown_flags("sync", args, allowed=("--daily", "--backfill", "--quiet"))
    quiet = "--quiet" in args
    if "--daily" in args and "--backfill" in args:
        die("pick one: --daily or --backfill")
    if "--daily" in args:
        sync.sync(quiet=quiet)
        sync.summarise(quiet=quiet)
    elif "--backfill" in args:
        synced = sync.sync(quiet=quiet)
        if not quiet:
            print(f"flo backfill: {synced} session(s) recorded. History is not summarised; "
                  f"`flo brief <term>` searches it.")
    else:
        payload = {}
        if not sys.stdin.isatty():
            try:
                payload = json.load(sys.stdin)
            except json.JSONDecodeError:
                pass
        sync.sync(quiet=quiet, only=sync.hook_transcripts(payload))


def cmd_config(args):
    reject_unknown_flags("config", args)
    if not args:
        for key in config.ALL_KEYS:
            value, source = config.lookup(key)
            print(f"{key} = {value or '-'}   ({source})")
        print(f"home = {record.ROOT}   (this code clone; read-only)")
        return
    if args[0] == "home":
        # Read-only: where this clone is, so docs and agents never need a hard-coded path.
        if len(args) > 1:
            die("home is where this clone is; move the clone and rerun install.sh to change it")
        print(record.ROOT)
        return
    if len(args) == 1 and args[0] in config.ALL_KEYS:
        # one key, bare value: what a script wants, such as install.sh checking the roots
        print(config.get(args[0]) or "")
        return
    if len(args) != 2 or args[0] not in config.ALL_KEYS:
        die(f"usage: flo config <key> <value>, keys: {', '.join(config.ALL_KEYS)}")
    key, value = args
    if key == "agent" and value:
        from . import agents
        if not agents.named(value):
            die(f"unknown agent '{value}'. flo can run: {', '.join(agents.runnable_names())}")
    if key in config.LOCAL_KEYS and value:
        for entry in record.as_paths(value):
            if not entry.is_dir():
                die(f"no such directory: {entry}")
        if key == "write" and len(record.as_paths(value)) > 1:
            die("write takes one path. Two write roots would duplicate every session — put the "
                "rest in read.")
    config.set_value(key, value)
    where = ("config.local.toml, not committed: it is per machine"
             if key in config.LOCAL_KEYS else "config.toml and committed")
    print(f"{key} = {value or '(default)'} (saved to {where})"
          + ("\n      FLO_DATA is set in this shell and wins; unset it or open a new shell"
             if key in config.LOCAL_KEYS and os.environ.get("FLO_DATA") else ""))


def cmd_redact(args):
    reject_unknown_flags("redact", args, allowed=("--check",))
    if "--check" not in args:
        die("usage: flo redact --check [<PATH>]. Redaction itself runs inside flo sync.")
    paths = [Path(arg) for arg in args if not arg.startswith("-")]
    if not paths:
        paths = [folder / record.SESSION_FILE for folder in record.session_dirs()]
    total = 0
    for path in paths:
        if not path.is_file():
            die(f"no such file: {path}")
        found = redact.findings(path.read_text(errors="replace"))
        for kind, line in found:
            print(f"{path}:{line}: {kind}")
        total += len(found)
    print(f"flo redact: {total} finding(s) in {len(paths)} file(s)")
    if total:
        sys.exit(1)


def cmd_migrate(args):
    root = None
    if "--root" in args:
        at = args.index("--root")
        if at + 1 >= len(args):
            die("--root needs a path")
        root = Path(args[at + 1]).expanduser().resolve()
        if not (root / "workflows").is_dir():
            die(f"no workflows/ in {root}")
        args = args[:at] + args[at + 2:]
    reject_unknown_flags("migrate", args, allowed=("--apply", "--yes"))
    plan = migrate.plan(root)
    if not plan.sessions and not plan.removals:
        print(f"flo migrate: {plan.root} is already one folder per session, nothing to do")
        return
    migrate.report(plan)
    if "--apply" not in args:
        print("\nflo migrate: dry run, nothing changed. Re-run with --apply to do it.")
        return
    question = (f"Rewrite {len(plan.sessions)} session(s) into {len(plan.sessions)} folder(s) and "
                f"remove {len(plan.removals)} old file(s) in {plan.root}, as one commit? [y/N]")
    if "--yes" not in args and ask_human(question).lower() != "y":
        print("flo migrate: nothing changed")
        return
    migrate.apply(plan)


COMMANDS = {"brief": cmd_brief, "sync": cmd_sync, "config": cmd_config, "redact": cmd_redact,
            "migrate": cmd_migrate}

RETIRED = {
    "new": "folders are minted from the session itself; there is nothing to create by hand",
    "thread": "threads are gone: one session is one folder, and `flo brief <term>` searches them",
    "related": "threads are gone: `flo brief <term>` finds every session that mentions it",
    "clip": "gone, unused: every assets/ folder in the archive was empty",
    "ask": 'gone: flo records agent sessions, it no longer runs them',
    "do": 'gone: flo records agent sessions, it no longer runs them',
    "execute": 'gone: flo records agent sessions, it no longer runs them',
}


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if record.ROOT_ERROR:
        die(record.ROOT_ERROR)
    if args and args[0] in ("help", "-h", "--help"):
        topic = args[1] if len(args) > 1 else "flo"
        print(HELP.get(topic, HELP["flo"]))
        return
    if args and args[0] in RETIRED:
        die(f"'{args[0]}' is gone: {RETIRED[args[0]]}")
    if args and args[0] in COMMANDS:
        command, rest = args[0], args[1:]
        if wants_help(rest):
            print(HELP[command])
            return
        COMMANDS[command](rest)
        return
    if wants_help(args) or not args:
        print(HELP["flo"])
        return
    die(f"unknown command '{args[0]}'. Did you mean: flo brief {args[0]}? See: flo help")
