"""The little that flo says to a human at the terminal: an error that stops it, and a question that
cannot be blown past.

This used to be most of flo's surface, back when `flo "<what to do>"` drove an agent and streamed
its output here. That command is gone — every log it ever wrote is from August and September — so
what is left is the two things a recorder still needs: `die` and `ask_human`.
"""
import os
import shutil
import sys

QUESTION_BAR = "\033[43;30;1m"       # yellow: stop, this needs you
RESET = "\033[0m"


def die(message):
    print(f"flo: {message}", file=sys.stderr)
    sys.exit(1)


def colored(stream):
    return stream.isatty() and not os.environ.get("NO_COLOR")


def banner(label, color, stream=sys.stdout):
    if colored(stream):
        return f"{color}{label.center(shutil.get_terminal_size((70, 20)).columns)}{RESET}"
    return f"--- {label.strip()} ---"


def open_tty():
    """The terminal itself, for when stdin is a pipe or stdout is captured by a shell wrapper."""
    try:
        return open("/dev/tty", "r+")
    except OSError:
        return None


def ask_human(question):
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
            die(f"needs an answer but has no terminal to ask on, nothing was changed.\n"
                f"  question: {question}")
    return answer.strip()
