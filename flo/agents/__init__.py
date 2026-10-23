"""One module per agent: the only code that knows that agent's transcript format and command line.

Every module exposes:
  NAME, transcript_paths(), owns(path), read_session(path)    capture: flo sync
  BINARY, run_command(), stream_lines(), summary_command()    running: flo "..." and summaries
A module without the second group sets RUNNABLE = False and is capture only.
"""
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Turn:
    role: str          # you, agent, think, call, result, error
    text: str
    timestamp: str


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


from . import claude, codex, cursor  # noqa: E402  (they import Turn and Session from here)

ALL = [claude, cursor, codex]


def named(name):
    return next((agent for agent in ALL if agent.NAME == name), None)


def runnable_names():
    return [agent.NAME for agent in ALL if getattr(agent, "RUNNABLE", True)]


def owner_of(path):
    return next((agent for agent in ALL if agent.owns(Path(path))), None)
