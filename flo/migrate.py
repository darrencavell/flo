"""The one-time conversion from the old layout to one folder per session.

The old shape put many sessions inside one chat folder, grouped those folders with `_threads/`, kept
a `context.md` per chat as its front page, and parked anything no rule could route in `_inbox/`.
This turns all of it into `workflows/<YYYYMMDD>-<HHMMSS>-<slug>-<sid8>/session.md`, one per session, plus the
derived `INDEX.md`.

It runs per data root, because a root is a git repo and a machine only owns one of them: converting
flo-personal from this machine must not touch flo-work's folders, even though both are readable.

Three things make it safe to run on a live archive:

- **Dry run by default.** `plan()` decides everything up front and touches nothing; `apply()` is the
  only function that writes, and it does so as one commit per root.
- **Re-render, never reformat in place.** Each transcript goes back through `sync.render()`, so
  redaction, the current frontmatter and the turn index all apply. Where the source transcript is
  gone — true of 389 of 417 sessions, since Claude Code prunes its own — the copy flo holds is
  re-rendered from its own frontmatter instead.
- **The old names do not survive.** A folder named after a ticket or a slug becomes one folder per
  session, so `flo brief <term>` is how those are found afterwards. The old paths stay in git
  history; nothing is deleted outside the repo.
"""
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import record, sync


@dataclass
class Move:
    """One session's conversion: where its transcript is now, and the folder it becomes."""
    old: Path
    folder: str
    title: str
    started: str


@dataclass
class Plan:
    root: Path
    sessions: list = field(default_factory=list)      # [Move]
    removals: list = field(default_factory=list)      # context.md, _threads/, empty old folders
    unreadable: list = field(default_factory=list)    # files that are not sessions at all
    noise: list = field(default_factory=list)         # sessions that were only a UI command
    folders: list = field(default_factory=list)       # the old chat folders, to remove when emptied


OLD_SESSION_DIRS = ("sessions",)
DERIVED = ("_threads",)

# A prompt as a rendered transcript holds it: the turn heading, then the prompt quoted line by line.
PROMPT_BLOCK = re.compile(r"^### you · [^\n]*\n\n((?:>[^\n]*\n)+)", re.M)


def prompts_in(text):
    """The prompts a rendered transcript holds, unquoted."""
    for found in PROMPT_BLOCK.finditer(text):
        body = "\n".join(line[2:] if line.startswith("> ") else ""
                         for line in found.group(1).splitlines()).strip()
        if body:
            yield body


def ui_only(value):
    from . import agents
    return bool(value) and (agents.bare_ui_command(value) or agents.is_ui_command(value))


def title_for(session, text, fallback):
    """The title to name a session's folder from, or None when the session is only a UI command.

    A recorded heading that is one of the harness's UI commands has to be replaced: `/clear` and
    `/model` used to count as prompts, so 90 and 39 of them respectively became the heading of
    whatever session they opened. The first prompt that is not one of those is what the session was
    actually about — and when there is no such prompt, the session is not one: it is someone
    clearing the screen, and the archive is better off without it."""
    title = record.headline(session.title or "", fallback="")
    if title and not ui_only(title):
        return title
    better = next((prompt for prompt in prompts_in(text) if not ui_only(prompt)), "")
    if better:
        return record.headline(better, fallback=fallback)
    return None if ui_only(title) else record.headline(title or fallback, fallback=fallback)


def old_chat_dirs(workflows):
    """Every old-layout chat folder: one holding `sessions/` or a `context.md`. A folder already in
    the new shape holds `session.md` and is left alone."""
    for path in sorted(workflows.iterdir()):
        if not path.is_dir() or (path / record.SESSION_FILE).is_file():
            continue
        if (path / "context.md").is_file() or (path / "sessions").is_dir() or path.name in DERIVED:
            yield path


def transcripts_in(folder):
    for name in OLD_SESSION_DIRS:
        if (folder / name).is_dir():
            yield from sorted(path for path in (folder / name).glob("*.md") if path.is_file())


def plan(root=None):
    """What the conversion would do, deciding every folder name up front so collisions are resolved
    before anything is written. Touches nothing."""
    root = Path(root or record.WRITE)
    workflows = root / "workflows"
    found = Plan(root=root)
    taken = {path.name for path in workflows.iterdir()
             if path.is_dir() and (path / record.SESSION_FILE).is_file()} if workflows.is_dir() else set()
    if not workflows.is_dir():
        return found
    for folder in old_chat_dirs(workflows):
        found.folders.append(folder)
        for old in transcripts_in(folder):
            session = sync.recorded_session(old)
            if not session:
                found.unreadable.append(old)
                continue
            started = sync.local_time(session.started)
            title = title_for(session, old.read_text(errors="replace"), folder.name)
            if title is None:
                found.noise.append(old)
                continue
            name = record.folder_name(title, started, session.session_id)
            while name in taken:
                # Two transcripts of one session id in one root: keep both rather than lose one.
                name = f"{name}-2"
            taken.add(name)
            found.sessions.append(Move(old=old, folder=name, title=title,
                                       started=started.strftime("%Y-%m-%d")))
        kept = {move.old for move in found.sessions}
        found.removals += [path for path in folder.rglob("*")
                           if path.is_file() and path not in kept]
    return found


def report(found):
    """What `plan()` decided, newest first, as the dry run prints it."""
    print(f"flo migrate: {found.root}")
    print(f"  {len(found.sessions)} session(s) -> one folder each")
    print(f"  {len(found.removals)} old file(s) removed (context.md, _threads/, logs, assets)")
    if found.noise:
        print(f"  {len(found.noise)} session(s) dropped: nothing but a UI command "
              f"({', '.join(path.name for path in found.noise[:4])})")
    if found.unreadable:
        print(f"  {len(found.unreadable)} file(s) are not sessions and would be removed:")
        for path in found.unreadable[:5]:
            print(f"      {path.relative_to(found.root)}")
    print()
    for move in sorted(found.sessions, key=lambda m: m.folder, reverse=True)[:20]:
        print(f"  {move.old.parent.parent.name}/{move.old.name}")
        print(f"    -> {move.folder}/")
    if len(found.sessions) > 20:
        print(f"  … and {len(found.sessions) - 20} more")


def rerender(move):
    """The session's new text. Re-rendered from the source transcript when it is still on the
    machine, so the current frontmatter and redaction both apply; otherwise from the copy flo holds,
    which is then the only copy there is."""
    text = move.old.read_text(errors="replace")
    session = sync.recorded_session(move.old)
    from . import agents
    reader = agents.owner_of(session.source) if session.source else None
    if reader and Path(session.source).is_file():
        live = reader.read_session(Path(session.source))
        if live and live.turns:
            return sync.render(live, sync.existing_summary(move.old), move.title)
    return reframe(text, move.title)


OLD_KEYS = re.compile(r"^(?:chat|thread|ticket): .*\n", re.M)


def reframe(text, title):
    """An old transcript brought up to date in place: the routing keys dropped from its frontmatter,
    its title restated, and the whole thing scrubbed again under the current rules."""
    from . import redact
    found = sync.FRONT_MATTER.match(text)
    if found:
        front = OLD_KEYS.sub("", found.group(1))
        text = f"---\n{front.strip()}\n---\n" + text[found.end():]
    text = re.sub(r"^# .*$", lambda _: f"# {title}", text, count=1, flags=re.M)
    return "\n".join(sync.with_toc(redact.scrub(text.rstrip()).split("\n"))) + "\n"


def apply(found):
    """Carries the plan out as one commit in `found.root`, then repoints the sync state."""
    written, removed = [], []
    with record.locked():
        for move in found.sessions:
            folder = found.root / "workflows" / move.folder
            folder.mkdir(parents=True, exist_ok=True)
            (folder / record.SESSION_FILE).write_text(rerender(move))
            written.append(folder / record.SESSION_FILE)
            # The transcript has been copied to its own folder; the original is now a duplicate.
            move.old.unlink()
            removed.append(move.old)
        for path in dict.fromkeys([*found.removals, *found.unreadable, *found.noise]):
            if path.is_file():
                path.unlink()
                removed.append(path)
        # The old chat folders are now empty of files: drop the directory trees they leave behind.
        # These come from the plan rather than from a second scan, because a folder is recognised as
        # old by holding a `context.md` or a `sessions/` — and those are exactly what was just
        # deleted. Rescanning left 6 empty shells behind in flo-work, each an old `flo "..."` folder
        # that had a context.md and logs/ but never a session.
        for folder in found.folders:
            if folder.is_dir() and not any(path.is_file() for path in folder.rglob("*")):
                shutil.rmtree(folder)
        record.forget()
        index = record.write_index(found.root)
        repoint(found)
        record.commit([*written, *([index] if index else [])],
                      f"flo migrate: {len(found.sessions)} session(s), one folder each",
                      removed=removed)
    print(f"flo migrate: {len(found.sessions)} session(s) in {len(found.sessions)} folder(s), "
          f"{len(removed)} old file(s) removed, INDEX.md written, committed.")
    return len(found.sessions)


def repoint(found):
    """Rewrites the sync state so the next `flo sync` recognises these sessions instead of recording
    them all over again under new folders. Keyed by source transcript, as the state always is."""
    if record.WRITE != found.root:
        return                      # the state lives with the write root, not the one converted
    state = sync.load_state()
    by_id = {}
    for move in found.sessions:
        session = sync.recorded_session(found.root / "workflows" / move.folder
                                        / record.SESSION_FILE)
        if session:
            by_id[session.session_id] = move.folder
    for entry in state.values():
        old = entry.get("file", "")
        if not sync.OLD_LAYOUT.match(old):
            continue
        name = by_id.get(entry.get("session_id")) or folder_of(old, by_id)
        if name:
            entry["folder"] = name
            entry["file"] = f"workflows/{name}/{record.SESSION_FILE}"
            entry.pop("tickets", None)
        else:
            entry.pop("file", None)   # unknown: let the next sync record it fresh
            entry.pop("tickets", None)
    sync.save_state(state)


def folder_of(old_file, by_id):
    """The new folder for an old `workflows/<chat>/sessions/<date>-<sid8>.md` path, matched on the
    `sid8` the old filename ended with — which is exactly what the new folder name ends with too."""
    found = re.search(r"-([0-9a-fA-F]{8})\.md$", old_file)
    if not found:
        return None
    suffix = f"-{found.group(1).lower()}"
    return next((name for name in by_id.values() if name.endswith(suffix)), None)
