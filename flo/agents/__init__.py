"""One module per agent: the only code that knows that agent's transcript format and command line.

Every module exposes:
  NAME, transcript_paths(), owns(path), read_session(path)    capture: flo sync
  BINARY, run_command(), stream_lines(), summary_command()    running: flo "..." and summaries
A module without the second group sets RUNNABLE = False and is capture only.
"""
import re
from dataclasses import dataclass, field
from pathlib import Path

# The harness's own UI commands, shared because every agent has roughly these and none of them is
# work. The archive held 90 `/clear`, 39 `/model` and a scatter of `/login`, `/mcp`, `/usage` and
# `/resume` recorded as if someone had asked for them, plus three sessions that were nothing else. A
# skill invocation is kept: `/code-review` or `/flo` is a real instruction.
UI_COMMANDS = frozenset("""
    add-dir agents approvals bashes clear compact config context cost diff doctor exit export fast
    feedback help hooks ide init install-github-app login logout mcp memory mention
    migrate-installer mode model new output-style permissions privacy-settings quit release-notes
    resume review rewind status statusline terminal-setup todos undo upgrade usage vim
""".split())

BARE_COMMAND = re.compile(r"/([\w:-]+)\s*\Z")


def is_ui_command(name):
    """Whether a slash-command name drives the harness rather than the work. A plugin or namespaced
    command is judged by its last segment, so `plugin:clear` counts too."""
    return str(name or "").lstrip("/").split(":")[-1] in UI_COMMANDS


def bare_ui_command(text):
    """Whether a prompt is nothing but one UI command, which is how the agents that do not tag their
    commands (Cursor, Codex) surface them. A real prompt is never exactly `/clear`."""
    found = BARE_COMMAND.fullmatch((text or "").strip())
    return bool(found) and is_ui_command(found.group(1))


@dataclass
class Turn:
    role: str          # you, agent, think, call, result, error
    text: str          # a call's tool name
    timestamp: str
    call_id: str = ""  # pairs a result with its call; "" when the agent gives none
    arguments: object = None   # a call's input: a dict, or the raw string when it is not JSON


@dataclass
class Session:
    agent: str
    session_id: str
    source: Path
    cwd: str = ""
    branch: str = ""
    title: str = ""
    last_activity: str = ""     # set when the format has no per-turn times after the last prompt
    turns: list = field(default_factory=list)

    @property
    def started(self):
        return self.turns[0].timestamp if self.turns else ""

    @property
    def ended(self):
        return self.last_activity or (self.turns[-1].timestamp if self.turns else "")

    @property
    def prompts(self):
        return [turn.text for turn in self.turns if turn.role == "you"]


from . import antigravity, claude, codex, cursor  # noqa: E402  (they import Turn and Session from here)

ALL = [claude, cursor, codex, antigravity]


def named(name):
    return next((agent for agent in ALL if agent.NAME == name), None)


def runnable_names():
    return [agent.NAME for agent in ALL if getattr(agent, "RUNNABLE", True)]


def owner_of(path):
    return next((agent for agent in ALL if agent.owns(Path(path))), None)
