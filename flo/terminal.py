"""Everything that talks to the human at the terminal: composing text in $EDITOR, attaching a
clipboard screenshot, asking a question that cannot be missed, and the role-tagged output stream.
"""
import datetime as dt
import hashlib
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

VERBOSE = os.environ.get("FLO_VERBOSE", "1") not in ("", "0", "false", "no")
MAX_LINES, MAX_CHARS = 12, 2000      # the FLO_VERBOSE=0 clip, terminal only

DIM, RESET = "\033[2m", "\033[0m"
ANSWER_BAR = "\033[46;30;1m"         # cyan: here is the deliverable
QUESTION_BAR = "\033[43;30;1m"       # yellow: stop, this needs you

# role -> (gutter label, label color, body color). Bodies that carry code keep the terminal's own
# color, because tinted code is unreadable.
ROLES = {
    "you":    ("you   ", "\033[1;33m", "\033[33m"),
    "claude": ("claude", "\033[1;36m", ""),
    "think":  ("think ", "\033[35m", DIM),
    "call":   ("call  ", "\033[1;34m", ""),
    "result": ("result", "\033[34m", DIM),
    "error":  ("error ", "\033[1;31m", "\033[31m"),
    "flo":    ("flo   ", DIM, DIM),
}

COMPOSE_HINT = ("# Write above, as many lines as you like. Enter is just a newline here.\n"
                "# Lines starting with # are ignored. Save and quit to submit; empty aborts.\n"
                "# To attach a screenshot, copy it now (⌘⇧⌃4), then save: an image cannot be\n"
                "# pasted into a text editor, so flo reads the clipboard when you save.")


def die(message):
    print(f"flo: {message}", file=sys.stderr)
    sys.exit(1)


def colored(stream):
    return stream.isatty() and not os.environ.get("NO_COLOR")


def status(message):
    print(f"{DIM}{message}{RESET}" if colored(sys.stderr) else message, file=sys.stderr)


def banner(label, color, stream=sys.stdout):
    if colored(stream):
        return f"{color}{label.center(shutil.get_terminal_size((70, 20)).columns)}{RESET}"
    return f"--- {label.strip()} ---"


def open_tty():
    """The terminal itself, for when stdin is a pipe or stdout is captured by the shell wrapper."""
    try:
        return open("/dev/tty", "r+")
    except OSError:
        return None


def clip(text):
    """Shortens terminal echo only when FLO_VERBOSE=0, and says so."""
    if VERBOSE:
        return text
    lines = text.splitlines()
    short = "\n".join(lines[:MAX_LINES])[:MAX_CHARS]
    if short == text:
        return text
    return short + "\n[clipped by FLO_VERBOSE=0, full text in the trace log]"


def log_line(message, trace=None, role="flo", quiet=False):
    """Writes one role-tagged line to the trace file in full, and echoes it to the terminal.
    `quiet` lines (the child's stderr) reach the terminal only when FLO_VERBOSE is on."""
    label, label_color, body_color = ROLES.get(role, ROLES["flo"])
    stamp = dt.datetime.now().strftime("%H:%M:%S")

    def gutter(text):
        head, *rest = str(text).splitlines() or [""]
        return head, [f"  {line}" for line in rest]

    head, rest = gutter(message)
    if trace:
        trace.write("\n".join([f"[{stamp}] {label} {head}", *rest]) + "\n")
        trace.flush()
    if quiet and not VERBOSE:
        return
    head, rest = gutter(clip(str(message)))
    if colored(sys.stderr):
        line = (f"{DIM}[{stamp}]{RESET} {label_color}{label}{RESET} "
                + body_color + "\n".join([head, *rest]) + RESET)
    else:
        line = "\n".join([f"[{stamp}] {label} {head}", *rest])
    print(line, file=sys.stderr, flush=True)


# --- clipboard screenshots -----------------------------------------------------------

CLIPBOARD_SCRIPT = '''set p to POSIX file "{path}"
try
    set d to (the clipboard as «class PNGf»)
on error
    return "none"
end try
set f to open for access p with write permission
set eof f to 0
write d to f
close access f
return "ok"'''


def clipboard_image(assets, force=False):
    """Saves a *new* clipboard image into assets/ and returns its ticket-relative path.

    New is what makes a flag unnecessary: some image is almost always on the clipboard, and one from
    an hour ago must not ride along with an unrelated question. The digest of the last image taken
    is kept in the ticket's .flo-clip. `force` (flo clip) returns the already-saved copy instead of
    None when the image is the same one."""
    if sys.platform != "darwin":
        return None
    handle, scratch = tempfile.mkstemp(suffix=".png")
    os.close(handle)
    try:
        result = subprocess.run(["osascript", "-e", CLIPBOARD_SCRIPT.format(path=scratch)],
                                capture_output=True, text=True)
        data = Path(scratch).read_bytes()
    finally:
        os.unlink(scratch)
    if result.stdout.strip() != "ok" or not data:
        return None
    digest = hashlib.sha256(data).hexdigest()[:16]
    seen_file = assets.parent / ".flo-clip"
    seen_digest, _, seen_path = (seen_file.read_text().strip().partition(" ")
                                 if seen_file.exists() else ("", "", ""))
    if seen_digest == digest:
        if force and seen_path and (assets / Path(seen_path).name).exists():
            return seen_path
        return None
    name = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + ".png"
    assets.mkdir(parents=True, exist_ok=True)
    (assets / name).write_bytes(data)
    relative = f"{assets.name}/{name}"
    seen_file.write_text(f"{digest} {relative}\n")
    return relative


def attach_image(assets):
    image = clipboard_image(assets) if assets else None
    if image:
        status(f"flo: new clipboard image attached -> {image}")
    return image


# --- composing text ----------------------------------------------------------------------

def text_from(args, kind, assets):
    """The quoted argument if given, else text composed in $EDITOR. A new clipboard image is
    appended either way."""
    image = attach_image(assets)
    reference = f"![pasted]({image})" if image else ""
    if args:
        return "\n\n".join(part for part in (" ".join(args), reference) if part)
    return compose(kind, reference, assets)


def compose(kind, seed="", assets=None):
    """Multi-line input without shell quoting: $EDITOR on a temp file, git-commit style. Piped
    stdin is read straight through, so `flo < notes.md` works too. The clipboard is checked again
    after the editor closes, because you usually take the screenshot while already writing."""
    if not sys.stdin.isatty():
        piped = sys.stdin.read().strip()
        return "\n\n".join(part for part in (piped, seed) if part)
    editor = (os.environ.get("FLO_EDITOR") or os.environ.get("VISUAL")
              or os.environ.get("EDITOR") or "vi")
    handle, path = tempfile.mkstemp(prefix=f"flo-{kind}-", suffix=".md")
    os.close(handle)
    try:
        Path(path).write_text(f"\n\n{seed}\n\n{COMPOSE_HINT}\n" if seed else f"\n\n{COMPOSE_HINT}\n")
        tty = open_tty()
        try:
            # FLO_ASSETS lets an editor mapping run `flo clip` without knowing the ticket.
            env = {**os.environ, "FLO_ASSETS": str(assets)} if assets else None
            code = subprocess.run(shlex.split(editor) + [path], env=env,
                                  stdin=tty, stdout=tty, stderr=tty).returncode
        finally:
            if tty:
                tty.close()
        if code != 0:
            die(f"{editor} exited {code}, nothing submitted")
        text = Path(path).read_text()
    finally:
        os.unlink(path)
    body = "\n".join(line for line in text.splitlines() if not line.startswith("#")).strip()
    if not body:
        die(f"empty {kind}, nothing submitted")
    late_image = attach_image(assets)
    return f"{body}\n\n![pasted]({late_image})" if late_image else body


# --- asking the human ------------------------------------------------------------------------

def ask_human(question, assets=None):
    """A decision point that cannot be blown past: a bell, a full-width bar, and a read from the
    terminal itself when stdin is a pipe. Stops rather than guesses when there is no terminal."""
    bar = banner(" flo needs your input ", QUESTION_BAR, sys.stderr)
    print(f"\a\n{bar}\n{question}\n{bar}", file=sys.stderr, flush=True)
    answer = None
    if sys.stdin.isatty():
        try:
            answer = input("you > ")
        except EOFError:
            answer = None
    if answer is None:
        tty = open_tty()
        if tty:
            with tty:
                tty.write("you > ")
                tty.flush()
                answer = tty.readline()
        if not answer:
            die(f"needs an answer but has no terminal to ask on, nothing was executed.\n"
                f"  question: {question}")
    image = attach_image(assets)
    return f"{answer.strip()}\n\n![pasted]({image})" if image else answer.strip()
