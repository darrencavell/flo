"""flo's settings, in config.toml at the code repo's root: committed, so every machine shares them.

Each value is, first match wins: the environment, `config.local.toml`, `config.toml`, then the
default. Model defaults depend on the agent: Claude gets haiku for summaries; any other agent uses
its own default model unless one is set, since model names are not portable between agents.

`read` and `write` are the exceptions. They are not models, and they are **machine-local**: they say
where workflows/ live, and a work machine records into flo-work while a personal one records into
flo-personal, so a committed value would fight between them. They live in `config.local.toml`, which
is gitignored and never committed. record.py reads them directly, because the roots have to resolve
before anything else can import.

    read  = ["~/Documents/flo-personal", "~/Documents/flo-work"]
    write = "~/Documents/flo-personal"

`read` is an ordered list and every lookup spans all of it. `write` is exactly one path, and is
always readable whether or not it is listed. The older `data = "a:b"` key still works and means what
it always did — read all, write the first.
"""
import os
import tomllib

from . import record

KEYS = ("agent", "model", "summary_model")                  # committed in config.toml
LOCAL_KEYS = ("read", "write")                              # config.local.toml, never committed
ALL_KEYS = KEYS + LOCAL_KEYS
ENVIRONMENT = {"agent": "FLO_AGENT", "model": "FLO_MODEL", "summary_model": "FLO_SUMMARY_MODEL"}
DEFAULT_AGENT = "claude"
# `brain_model` used to be here (Opus): it filed the inbox 40 chats at a time and wrote the
# state-of-play blocks. Flat folders need neither, so the summary is the only model call left.
MODEL_DEFAULTS = {"claude": {"model": "sonnet", "summary_model": "haiku"}}


def path(local=False):
    return record.roots.code / ("config.local.toml" if local else "config.toml")


def read(where):
    try:
        with open(where, "rb") as handle:
            return tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def lookup(key, override=None):
    """(value, where it came from). The value is None when the agent's own default applies."""
    if key in LOCAL_KEYS:
        return roots(key)
    if override:
        return override, "flag"
    env = os.environ.get(ENVIRONMENT[key], "").strip()
    if env:
        return env, ENVIRONMENT[key]
    for local in (True, False):
        value = read(path(local)).get(key)
        if value:
            return str(value), path(local).name
    if key == "agent":
        return DEFAULT_AGENT, "default"
    agent = get("agent")
    value = MODEL_DEFAULTS.get(agent, {}).get(key)
    return value, f"{agent} default" if value else f"{agent}'s own default"


def roots(key):
    """(value, source) for `read` or `write`, taken from the roots record.py actually resolved, so
    what `flo config` prints is what flo will use rather than what the file says."""
    value = (os.pathsep.join(str(root) for root in record.roots.read) if key == "read"
             else str(record.roots.write))
    if os.environ.get("FLO_DATA", "").strip():
        return value, "FLO_DATA"
    for local in (True, False):
        stored = read(path(local))
        if key in stored or "data" in stored:
            return value, path(local).name
    return value, "default (the code repo)"


def get(key, override=None):
    return lookup(key, override)[0]


def set_value(key, value):
    """Writes one setting. An empty value removes it. A committed key is committed; a machine-local
    one is not, so two machines never disagree over which data repo this one records into.

    Writing either local key rewrites both, and drops the older `data` key: leaving it behind would
    mean the file said two different things about where workflows/ live."""
    if key not in ALL_KEYS:
        raise KeyError(key)
    local = key in LOCAL_KEYS
    target = path(local)
    with record.locked():
        values = {**read(target), key: value}
        if local:
            values.pop("data", None)
            lines = []
            for name in LOCAL_KEYS:
                entries = record.as_paths(values.get(name))
                if not entries:
                    continue
                lines.append(f"read = [{', '.join(chr(34) + str(p) + chr(34) for p in entries)}]"
                             if name == "read" else f'write = "{entries[0]}"')
            text = "".join(line + "\n" for line in lines)
        else:
            text = "".join(f'{name} = "{values[name]}"\n' for name in KEYS if values.get(name))
        if local and not text:
            target.unlink(missing_ok=True)
        else:
            target.write_text(text)
        if not local:
            record.commit([target], f"flo config: {key} = {value or '(default)'}")
