"""The session.md format: writing one from a Session, and reading one back.

A session.md is frontmatter, a title, the summary, a table of every turn's line range, then the
transcript. Every transcript passes through redact.scrub() on its way out, before the turn table is
counted, because collapsing a key block changes how many lines there are.

Everything here is a pure function of its input, apart from reading a file back: nothing here knows
about the sync state, the lock or git.
"""
import datetime as dt
import json
import re
import shlex
from pathlib import Path

from . import agents, record, redact

MAX_TEXT_BYTES = 64 * 1024         # per prompt, reply or thought
MAX_RESULT_BYTES = 16 * 1024       # per tool output or written file: results were 58% of the archive
RESULT_LINES = 15                  # lines of tool output shown before the rest folds away
TURN_LINES = 300                   # past this, the agent's next call opens a new turn to read alone


def local_time(timestamp):
    try:
        return dt.datetime.fromisoformat(timestamp.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return dt.datetime.now().astimezone()


# --- markdown building blocks -----------------------------------------------------------------

def fence(text, info=""):
    """A code fence longer than any backtick run inside, so a transcript can never break out of it."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    ticks = "`" * max(3, longest + 1)
    return f"{ticks}{info}\n{text}\n{ticks}"


def cap(text, limit, source):
    if len(text.encode()) <= limit:
        return text
    return (text.encode()[:limit].decode(errors="ignore")
            + f"\n[cut at {limit // 1024} KB, full text in {source}]")


def inline(text, limit=300):
    """A one-line code span that no backtick inside can close."""
    text = " ".join(str(text).split())
    text = text if len(text) <= limit else text[:limit] + "…"
    ticks = "`" * (max((len(run) for run in re.findall(r"`+", text)), default=0) + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{ticks}{pad}{text}{pad}{ticks}"


def folded(text, info=""):
    """The first RESULT_LINES lines in a fence, and the rest folded away beneath them."""
    lines = text.split("\n")
    shown = [fence("\n".join(lines[:RESULT_LINES]), info), ""]
    rest = lines[RESULT_LINES:]
    if not rest:
        return shown
    return shown + [f"<details><summary>{len(rest)} more lines</summary>", "",
                    fence("\n".join(rest), info), "", "</details>", ""]


# --- tool calls -------------------------------------------------------------------------------

# Keys an agent adds to steer its own harness, which say nothing about what the call did.
NOISE_KEYS = frozenset({"WaitMsBeforeAsync", "toolSummary", "BypassSandbox", "timeout",
                        "block_until_ms", "notify_on_output", "request_smart_mode_approval",
                        "smart_mode_block_reason"})


def first(arguments, *keys):
    return next((arguments[key] for key in keys if arguments.get(key) not in (None, "", [])), None)


def call_lines(name, arguments, source):
    """A tool call the way a chat shows it: one header naming what it acted on, then a body only
    where there is something to read (a command, a diff, written content). What a tool does comes
    from the agent that names it: see agents.tool_role()."""
    role = agents.tool_role(name)
    if isinstance(arguments, str):
        info = "diff" if name == "apply_patch" else ""
        return [f"**{name}**", "", fence(cap(arguments, MAX_RESULT_BYTES, source), info), ""]
    arguments = arguments if isinstance(arguments, dict) else {}
    path = first(arguments, "file_path", "path", "Path", "AbsolutePath", "target_file")
    command = first(arguments, "command", "CommandLine", "cmd")
    if role == "shell" and command:
        if isinstance(command, list):
            command = (command[2] if len(command) == 3 and command[1] in ("-c", "-lc")
                       else shlex.join(str(part) for part in command))
        workdir = first(arguments, "workdir", "working_directory", "Cwd")
        about = first(arguments, "description", "toolSummary")
        header = " · ".join(filter(None, [f"**{name}**", about and " ".join(str(about).split()),
                                          workdir and f"in {inline(workdir)}"]))
        return [header, "", fence(str(command), "sh"), ""]
    if role == "read" and path:
        start = first(arguments, "offset", "StartLine")
        end = first(arguments, "EndLine") or (start and arguments.get("limit")
                                              and int(start) + int(arguments["limit"]) - 1)
        where = f" · lines {start}–{end}" if start and end else f" · from line {start}" if start else ""
        return [f"**{name}** {inline(path)}{where}", ""]
    content = first(arguments, "content", "Content", "contents", "CodeContent")
    if role == "write" and path and content is not None:
        suffix = Path(str(path)).suffix[1:]
        info = suffix if suffix.isalnum() and len(suffix) <= 10 else ""
        return [f"**{name}** {inline(path)}", "", *folded(cap(str(content), MAX_RESULT_BYTES, source), info)]
    edits = arguments.get("edits") if isinstance(arguments.get("edits"), list) else [arguments]
    pairs = [(first(edit, "old_string", "Target", "TargetContent", "old_str"),
              first(edit, "new_string", "Replacement", "ReplacementContent", "new_str"))
             for edit in edits if isinstance(edit, dict)]
    if role == "edit" and path and any(old or new for old, new in pairs):
        diff = "\n@@\n".join("\n".join([*(f"-{line}" for line in str(old).split("\n") if old),
                                         *(f"+{line}" for line in str(new).split("\n") if new)])
                              for old, new in pairs)
        every = " · all occurrences" if arguments.get("replace_all") else ""
        return [f"**{name}** {inline(path)}{every}", "",
                fence(cap(diff, MAX_RESULT_BYTES, source), "diff"), ""]
    pattern = first(arguments, "pattern", "Pattern", "Query", "query", "glob_pattern")
    if role == "search" and pattern:
        where = first(arguments, "path", "SearchPath", "SearchDirectory", "target_directory")
        return [f"**{name}** {inline(pattern)}" + (f" in {inline(where)}" if where else ""), ""]
    if name == "Skill" and arguments.get("skill"):
        extra = f" · {' '.join(str(arguments['args']).split())}" if arguments.get("args") else ""
        return [f"**Skill** {inline(arguments['skill'])}{extra}", ""]
    if role == "agent":
        about = [str(arguments[key]) for key in ("subagent_type", "description") if arguments.get(key)]
        prompt = str(arguments.get("prompt") or "")
        return [" · ".join([f"**{name}**", *about]), "",
                *(folded(cap(prompt, MAX_RESULT_BYTES, source)) if prompt.strip() else [])]
    if name.startswith("mcp__") and name.count("__") >= 2:
        name = ".".join(name.split("__", 2)[1:])
    elif name == "CallMcpTool" and arguments.get("toolName"):
        name = f"{arguments.get('server') or 'mcp'}.{arguments['toolName']}"
        arguments = arguments.get("arguments") if isinstance(arguments.get("arguments"), dict) else {}
    kept = {key: value for key, value in arguments.items() if key not in NOISE_KEYS}
    if not kept:
        return [f"**{name}**", ""]
    compact = json.dumps(kept, ensure_ascii=False)
    if len(compact) <= 160:
        return [f"**{name}** {inline(compact)}", ""]
    whole = json.dumps(kept, indent=1, ensure_ascii=False)
    return [f"**{name}**", "", fence(cap(whole, MAX_RESULT_BYTES, source), "json"), ""]


def result_lines(text, label, source):
    """Tool output: a label only when it is an error or cannot sit beside its call."""
    text = cap(text, MAX_RESULT_BYTES, source)
    head = [f"**{label}**", ""] if label else []
    return head + (["_(no output)_", ""] if not text.strip() else folded(text))


# --- the file ---------------------------------------------------------------------------------

NEEDS_QUOTE = re.compile(r"^$|^[-?:,\[\]{}#&*!|>'\"%@`]|: |:$| #")


def yaml_value(value):
    """A frontmatter scalar a YAML parser accepts. A bare `-` opens a block sequence, so `branch: -`
    makes the whole file invalid and GitHub's preview fails on line 4; anything that could start a
    structure is quoted instead."""
    text = "" if value is None else str(value)
    if NEEDS_QUOTE.search(text):
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return text


def session_title(session):
    """The session's own title, else its first prompt. Scrubbed, because this string becomes a
    folder name and a committed heading, and a first prompt is raw text off the terminal."""
    raw = session.title or (session.prompts or ["untitled session"])[0]
    return record.headline(redact.scrub(raw))


def existing_summary(path):
    """The summary already in a transcript, so a re-render never loses it. The turn index sits
    between the summary and the transcript, so either can end the section."""
    if not Path(path).exists():
        return record.SUMMARY_PENDING
    found = re.search(r"^## Summary\n\n(.*?)\n\n(?=## |<!-- flo-toc -->)", Path(path).read_text(),
                      re.S | re.M)
    return found.group(1).strip() if found else record.SUMMARY_PENDING


# --- the turn table ---------------------------------------------------------------------------

TOC_START = "<!-- flo-toc -->"
TOC_END = "<!-- /flo-toc -->"
TOC_LEAD = 7                       # the block's own lines above the first row
TURN_HEADING = re.compile(r"^### (you|[a-z-]+) · (\d{4}-\d{2}-\d{2} \d{2}:\d{2})$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def fenced_lines(lines):
    """Indexes of the lines inside a code fence, or None when a fence never closes."""
    inside, opener = set(), None
    for index, line in enumerate(lines):
        found = FENCE.match(line)
        if opener is None:
            opener = found.group(1) if found else None
            continue
        inside.add(index)
        run = found.group(1) if found else ""
        if run[:1] == opener[0] and len(run) >= len(opener) and not line[found.end():].strip():
            opener = None
    return inside if opener is None else None


def turn_ranges(lines):
    """(label, first line, last line) per turn, 1-based and inclusive. A turn runs up to the next
    one, so its tool calls, results and thinking all sit inside its range. Only real turn headings
    count: an agent's own `### Decisions` is prose, and the timestamp is what tells them apart. A
    heading inside a fence is tool output (flo's own sessions `sed` session files), unless a fence
    never closes: then every heading counts, rather than losing every turn after it."""
    inside = fenced_lines(lines) or set()
    marks = [(i, found.group(1), found.group(2)) for i, line in enumerate(lines)
             if i not in inside and (found := TURN_HEADING.match(line))]
    return [(f"{role} · {stamp}", at + 1, marks[index + 1][0] if index + 1 < len(marks) else len(lines))
            for index, (at, role, stamp) in enumerate(marks)]


def toc_block(ranges, offset):
    """The `## Turns` table, with every line number shifted by the block's own length."""
    rows = [f"| {start + offset}–{end + offset} | {label} |" for label, start, end in ranges]
    return [TOC_START, "## Turns", "",
            "_Line ranges in this file. Read one turn with `sed -n '<first>,<last>p' <this file>`,"
            " rather than reading the transcript. List a turn's tool calls first with"
            " `awk 'NR>=<first> && NR<=<last> && /^\\*\\*/ {print NR\": \"$0}' <this file>`._", "",
            "| lines | turn |", "| --- | --- |", *rows, TOC_END, ""]


def strip_toc(lines):
    """Drops an existing block, so re-rendering or backfilling twice is a no-op."""
    if TOC_START not in lines or TOC_END not in lines:
        return lines
    start, end = lines.index(TOC_START), lines.index(TOC_END)
    tail = lines[end + 1:]
    return lines[:start] + (tail[1:] if tail and not tail[0].strip() else tail)


def with_toc(lines):
    """Inserts the turn index above `## Transcript`. A 764 KB session is 12,000 lines, and an agent
    should read one 200-line turn out of it, not 190k tokens."""
    lines = strip_toc(list(lines))
    ranges = turn_ranges(lines)
    if not ranges or "## Transcript" not in lines:
        return lines
    at = lines.index("## Transcript")
    block = toc_block(ranges, TOC_LEAD + len(ranges) + 2)
    return lines[:at] + block + lines[at:]


def render(session, summary, title=None):
    lines = [
        "---",
        f"agent: {yaml_value(session.agent)}",
        f"session: {yaml_value(session.session_id)}",
        f"cwd: {yaml_value(session.cwd)}",
        f"branch: {yaml_value(session.branch or '-')}",
        f"started: {yaml_value(local_time(session.started).isoformat(timespec='seconds'))}",
        f"ended: {yaml_value(local_time(session.ended).isoformat(timespec='seconds'))}",
        f"source: {yaml_value(session.source)}",
        "---",
        "",
        f"# {title or session_title(session)}",
        "",
        "## Summary",
        "",
        summary,
        "",
        "## Transcript",
        "",
    ]
    # A result is written beside the call it answers, so parallel calls do not read as N calls and
    # then N results. An agent that gives no ids keeps transcript order.
    answers = {turn.call_id: turn for turn in session.turns
               if turn.role in ("result", "error") and turn.call_id}
    asked = {turn.call_id for turn in session.turns if turn.role == "call" and turn.call_id}
    section, since = None, 0
    for turn in session.turns:
        if turn.role in ("result", "error") and turn.call_id in asked:
            continue
        stamp = local_time(turn.timestamp).strftime("%Y-%m-%d %H:%M")
        if turn.role == "you":
            lines += [f"### you · {stamp}", "", record.quote(cap(turn.text, MAX_TEXT_BYTES, session.source)), ""]
            section = "you"
            continue
        # agy rarely writes between calls, so without a split one turn held 12,000 lines.
        too_long = (turn.role == "call" and section == "agent"
                    and "\n".join(lines[since:]).count("\n") > TURN_LINES)
        if turn.role == "agent" or section != "agent" or too_long:
            since = len(lines)
            lines += [f"### {session.agent} · {stamp}", ""]
            section = "agent"
        if turn.role == "agent":
            lines += [cap(turn.text, MAX_TEXT_BYTES, session.source), ""]
        elif turn.role == "think":
            lines += ["<details><summary>thinking</summary>", "",
                      cap(turn.text, MAX_TEXT_BYTES, session.source), "", "</details>", ""]
        elif turn.role == "call":
            lines += call_lines(turn.text, turn.arguments, session.source)
            answer = answers.get(turn.call_id) if turn.call_id else None
            if answer:
                lines += result_lines(answer.text, "error" if answer.role == "error" else None,
                                      session.source)
        else:
            lines += result_lines(turn.text, turn.role, session.source)
    # One list entry can hold many lines (a quoted prompt, a fence), so the file's real lines are
    # what the index must count: join first, then number. Redaction runs before the index is built,
    # because collapsing a key block changes how many lines there are to count.
    body = redact.scrub("\n".join(lines).rstrip())
    return "\n".join(with_toc(body.split("\n"))) + "\n"


def replace_summary(text, summary, title):
    """Swaps the summary and title of a transcript flo already wrote, leaving the turns alone. Used
    when the source transcript is gone, so re-rendering is impossible."""
    text = re.sub(r"^# .*$", lambda _: f"# {title}", text, count=1, flags=re.M)
    text = re.sub(r"(^## Summary\n\n)(.*?)(\n\n(?=## |<!-- flo-toc -->))",
                  lambda found: found.group(1) + summary.strip() + found.group(3),
                  text, count=1, flags=re.S | re.M)
    # The summary sits above the turns, so a longer one moves every range.
    return "\n".join(with_toc(text.rstrip("\n").split("\n"))) + "\n"


# --- reading a transcript flo already wrote ---------------------------------------------------
# Claude Code prunes its own transcripts: 389 of 417 recorded sessions no longer have a source on
# this machine, and none recorded on the other machine ever will. Re-rendering one must therefore
# work from the copy flo already holds, which is the only copy left.

FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.S)


class Recorded:
    """A session read back out of its own transcript. Everything except the turns: those stay in the
    file, because nothing can rebuild them."""
    turns = None

    def __init__(self, **fields):
        self.__dict__.update(fields)


def front_matter(text):
    found = FRONT_MATTER.match(text)
    return {key: value.strip().strip('"')
            for key, value in re.findall(r"^(\w+): (.*)$", found.group(1), re.M)} if found else {}


def recorded_session(path):
    """The session a rendered transcript describes, or None when it is not one."""
    path = Path(path)
    if not path.is_file():
        return None
    text = path.read_text()
    front = front_matter(text)
    if not front.get("session"):
        return None
    heading = re.search(r"^# (.*)$", text, re.M)
    prompts = re.findall(r"^### you · ", text, re.M) or ["?"]
    plain = {key: (None if front.get(key) in (None, "-") else front[key])
             for key in ("cwd", "branch")}
    return Recorded(agent=front.get("agent") or "claude", session_id=front["session"],
                    started=front.get("started", ""), ended=front.get("ended", ""),
                    source=front.get("source") or str(path), prompts=prompts,
                    title=heading.group(1) if heading else None, **plain)
