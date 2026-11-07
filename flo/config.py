"""flo's settings, in config.toml at the code repo's root: committed, so every machine shares them.

Each value is, first match wins: a flag on the run (-a, -m), the environment, config.toml, then the
default. Model defaults depend on the agent: Claude gets sonnet, haiku and opus; any other agent uses
its own default model unless one is set, since model names are not portable between agents.

`data` is the exception that is not a model: it says where workflows/ live, so one code clone can
serve a work data repo on one machine and a personal one on another. record.py reads it directly,
because it has to be resolved before anything else can import.
"""
import os
import tomllib

from . import record

KEYS = ("agent", "model", "summary_model", "brain_model")
PATH_KEYS = ("data",)
ALL_KEYS = KEYS + PATH_KEYS
ENVIRONMENT = {"agent": "FLO_AGENT", "model": "FLO_MODEL", "summary_model": "FLO_SUMMARY_MODEL",
               "brain_model": "FLO_BRAIN_MODEL", "data": "FLO_DATA"}
DEFAULT_AGENT = "claude"
MODEL_DEFAULTS = {"claude": {"model": "sonnet", "summary_model": "haiku", "brain_model": "opus"}}


def path():
    return record.ROOT / "config.toml"


def stored():
    try:
        with open(path(), "rb") as handle:
            values = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError):
        values = {}
    return {key: str(values[key]) for key in ALL_KEYS if values.get(key)}


def lookup(key, override=None):
    """(value, where it came from). The value is None when the agent's own default applies."""
    if override:
        return override, "flag"
    env = os.environ.get(ENVIRONMENT[key], "").strip()
    if env:
        return env, ENVIRONMENT[key]
    if key in stored():
        return stored()[key], "config.toml"
    if key == "agent":
        return DEFAULT_AGENT, "default"
    if key in PATH_KEYS:
        return None, "default"
    agent = get("agent")
    value = MODEL_DEFAULTS.get(agent, {}).get(key)
    return value, f"{agent} default" if value else f"{agent}'s own default"


def get(key, override=None):
    return lookup(key, override)[0]


def set_value(key, value):
    """Writes one setting and commits config.toml. An empty value removes it."""
    if key not in ALL_KEYS:
        raise KeyError(key)
    with record.locked():
        values = {**stored(), key: value}
        path().write_text("".join(f'{name} = "{values[name]}"\n'
                                  for name in ALL_KEYS if values.get(name)))
        record.commit([path()], f"flo config: {key} = {value or '(default)'}")
