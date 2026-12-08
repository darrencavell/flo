# Contributing

## Checks

```bash
python3 -m unittest discover -s tests     # the unit tests, about 30 seconds
tests/install_roundtrip.sh                # install.sh then uninstall.sh in a throwaway home
```

CI runs both on every push, on Python 3.11 to 3.13, plus shellcheck on the shell scripts. No test
calls a model: summaries are exercised by hand, because each call costs real money.

## Commit messages

```
<area>: <what changed, in plain words>

<why, when it is not obvious from the change>
```

`<area>` is the part of flo the change is about: `record`, `sync`, `render`, `summary`, `redact`,
`agents`, `cli`, `config`, `install`, `tests` or `docs`. Use the one that matters most when a
change touches several.

## Docs

- **README.md** says what flo does and how to install it.
- **DESIGN.md** says why it works the way it does. A decision that changes goes there.
- **Docstrings and comments** say what a piece of code promises, and why it is not the obvious
  version. The story of how it got that way belongs in the commit message.
