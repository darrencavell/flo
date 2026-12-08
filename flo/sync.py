"""Capture: copies agent sessions (Claude, Cursor, Codex, Antigravity) into the archive. Three
passes, cheapest first:

  flo sync              the session that just ended (the Claude and Cursor Stop hooks). No model
                        calls at all.
  flo sync --daily      the launchd run, once a day: copy anything a hook missed (Codex has none),
                        and Haiku-summarise the finished sessions of the last few days.
  flo sync --backfill   onboarding: copy every session on the machine. Never summarises history.

**One session, one folder.** A session lands at `workflows/<YYYYMMDD>-<HHMMSS>-<slug>-<sid8>/session.md`,
named from its own title and id. Nothing is routed and nothing is grouped: there is no rule to guess
wrong and so nothing that can be filed in the wrong place. `workflows/INDEX.md` is regenerated from
the folders afterwards and is how anything is found again.

The folder name is pinned in the sync state at first sight. The slug comes from the session's title,
which arrives late and is rewritten when the summary lands, so recomputing it every pass would leave
a trail of orphaned folders.

Parallel safe: a session only ever writes its own transcript, and the index, the sync state and the
commit all happen under the repo lock.

How a session is written is render.py; the daily pass's summaries are summary.py.
"""
import json
import re
from pathlib import Path

from . import agents, record, render

PROMPT_MARK = "[flo]"              # flo's own calls start with it, and flo never records itself


def state_path():
    """Per data root: `.flo/` is gitignored, so the state is machine-local and a second machine
    sharing a data repo keeps its own."""
    return record.roots.state / "sync-state.json"


def load_state():
    try:
        return json.loads(state_path().read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(state):
    record.ensure_state_dir()
    state_path().write_text(json.dumps(state, indent=1, sort_keys=True))


def recorded(path):
    """The path as its own data repo sees it: what goes into the state."""
    return record.relative_to_root(path)


def in_data(name):
    """A recorded relative path back to a real file, resolved across every root: the path is stored
    as its own repo sees it, so the same string can name a file in either one."""
    for root in record.roots.read:
        if (root / name).exists():
            return root / name
    return record.roots.write / name


def folder_for(session, entry):
    """The folder a session records into, decided once and then kept.

    In order: the folder the state already pins, a folder already carrying this session's id (so a
    lost state or a folder that arrived over git is recognised rather than duplicated), else a fresh
    `<YYYYMMDD>-<HHMMSS>-<slug>-<sid8>`."""
    pinned = entry.get("folder")
    if pinned:
        return pinned
    found = record.find_by_id(session.session_id)
    if found:
        return found.name
    return record.folder_name(render.session_title(session), render.local_time(session.started),
                              session.session_id)


def is_flo_run(session):
    prompts = session.prompts
    return bool(prompts) and prompts[0].startswith(PROMPT_MARK)


def session_file(folder):
    return record.session_dir(folder) / record.SESSION_FILE


def hook_transcripts(payload):
    """The transcript a Stop hook is about, as a one-item list, or None when the payload does not
    say (then every transcript is checked, which costs a stat each). Claude sends `transcript_path`,
    agy `transcriptPath`; Cursor sends `conversation_id`, which names its chat folder."""
    path = payload.get("transcript_path") or payload.get("transcriptPath")
    if path:
        return [Path(path).expanduser()]
    chat = payload.get("conversation_id")
    if chat and re.fullmatch(r"[\w-]+", chat):
        found = [p for p in agents.cursor.transcript_paths() if p.stem == chat]
        return found or None
    return None


def sources(only=None):
    """(reader, transcript) pairs: every main transcript on the machine, or just `only`."""
    wanted = None if only is None else {Path(path).resolve() for path in only}
    for reader in agents.ALL:
        for source in reader.transcript_paths():
            if wanted is None or source.resolve() in wanted:
                yield reader, source


def sync(quiet=False, only=None):
    """Copies new or grown sessions into the write root and commits them: every transcript, or just
    `only`. Makes no model calls. Returns the number synced."""
    with record.locked():
        state = load_state()
        changed_paths, removed_paths, synced = [], [], 0
        changed_paths += [path for path in [record.ensure_data_root()] if path]
        for reader, source in sources(only):
            stat = source.stat()
            key = str(source)
            seen = state.get(key, {})
            if seen.get("size") == stat.st_size and seen.get("mtime") == stat.st_mtime:
                continue
            session = reader.read_session(source)
            entry = {"size": stat.st_size, "mtime": stat.st_mtime, **{
                k: seen[k] for k in ("file", "folder", "title", "summarised_mtime") if k in seen}}
            state[key] = entry
            if not session or not session.prompts or is_flo_run(session):
                continue
            folder = folder_for(session, entry)
            path = session_file(folder)
            if not record.writable(path):
                continue              # a session recorded by the other machine: read it, never edit
            summary = render.existing_summary(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(render.render(session, summary, entry.get("title")))
            entry["folder"], entry["file"] = folder, recorded(path)
            changed_paths.append(path)
            synced += 1
        record.forget()
        index = record.write_index()
        if changed_paths or removed_paths:
            record.commit([*changed_paths, *([index] if index else [])],
                          f"flo sync: {synced} session(s)", removed=removed_paths)
        save_state(state)
    if not quiet:
        if synced:
            print(f"flo sync: {synced} session(s) recorded")
        if record.roots.write == record.roots.code:
            # The unconfigured fallback. Harmless on a deliberate single-repo install, an accident
            # on a split one: config.local.toml is gitignored, so a fresh clone of the code has no
            # data root and records transcripts into the code clone itself.
            print(f"flo sync: recording into the code repo ({record.roots.code}), because no data root "
                  f"is configured. Set one with: flo config write <path>")
    return synced
