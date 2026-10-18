"""flo's settings, in config.toml at the repo root: committed, so every machine shares them.

Precedence for the model of a run: `flo -m <model>`, then FLO_MODEL, then config.toml, then DEFAULTS.
"""
import os
import tomllib

from . import record

DEFAULTS = {
    "model": "sonnet",          # flo's own calls
    "summary_model": "haiku",   # session summaries written by `flo sync --summarize`
}
ENVIRONMENT = {"model": "FLO_MODEL", "summary_model": "FLO_SUMMARY_MODEL"}


def path():
    return record.ROOT / "config.toml"


def load():
    try:
        with open(path(), "rb") as handle:
            stored = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError):
        stored = {}
    return {**DEFAULTS, **{key: str(value) for key, value in stored.items() if key in DEFAULTS}}


def get(key, override=None):
    return override or os.environ.get(ENVIRONMENT[key], "").strip() or load()[key]


def set_value(key, value):
    """Writes one setting and commits config.toml."""
    if key not in DEFAULTS:
        raise KeyError(key)
    with record.locked():
        settings = {**load(), key: value}
        path().write_text("".join(f'{name} = "{settings[name]}"\n' for name in DEFAULTS))
        record.commit([path()], f"flo config: {key} = {value}")
