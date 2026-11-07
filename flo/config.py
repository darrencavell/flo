"""flo's settings, in config.toml at the code repo's root: committed, so every machine shares them.

Each value is, first match wins: a flag on the run (-a, -m), the environment, `config.local.toml`,
`config.toml`, then the default. Model defaults depend on the agent: Claude gets sonnet, haiku and
opus; any other agent uses its own default model unless one is set, since model names are not
portable between agents.

`data` is the exception twice over. It is not a model, and it is **machine-local**: it says where
workflows/ live, and the office Mac writes to flo-work while the personal one writes to
flo-personal, so a committed value would fight between them. It lives in `config.local.toml`, which
is gitignored and never committed. record.py reads it directly, because the roots have to resolve
before anything else can import.
"""
import os
import tomllib

from . import record

KEYS = ("agent", "model", "summary_model", "brain_model")   # committed in config.toml
LOCAL_KEYS = ("data",)                                      # config.local.toml, never committed
ALL_KEYS = KEYS + LOCAL_KEYS
ENVIRONMENT = {"agent": "FLO_AGENT", "model": "FLO_MODEL", "summary_model": "FLO_SUMMARY_MODEL",
               "brain_model": "FLO_BRAIN_MODEL", "data": "FLO_DATA"}
DEFAULT_AGENT = "claude"
MODEL_DEFAULTS = {"claude": {"model": "sonnet", "summary_model": "haiku", "brain_model": "opus"}}


def path(local=False):
    return record.ROOT / ("config.local.toml" if local else "config.toml")


def read(where):
    try:
        with open(where, "rb") as handle:
            return tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def stored():
    values = {**read(path()), **read(path(local=True))}
    return {key: str(values[key]) for key in ALL_KEYS if values.get(key)}


def lookup(key, override=None):
    """(value, where it came from). The value is None when the agent's own default applies."""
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
    if key in LOCAL_KEYS:
        return None, "default"
    agent = get("agent")
    value = MODEL_DEFAULTS.get(agent, {}).get(key)
    return value, f"{agent} default" if value else f"{agent}'s own default"


def get(key, override=None):
    return lookup(key, override)[0]


def set_value(key, value):
    """Writes one setting. An empty value removes it. A committed key is committed; a machine-local
    one is not, so two machines never disagree over which data repo this one writes to."""
    if key not in ALL_KEYS:
        raise KeyError(key)
    local = key in LOCAL_KEYS
    target, keys = path(local), (LOCAL_KEYS if local else KEYS)
    with record.locked():
        values = {**read(target), key: value}
        text = "".join(f'{name} = "{values[name]}"\n' for name in keys if values.get(name))
        if local and not text:
            target.unlink(missing_ok=True)
        else:
            target.write_text(text)
        if not local:
            record.commit([target], f"flo config: {key} = {value or '(default)'}")
