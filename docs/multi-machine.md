# Using flo on more than one machine

Code and data are separate repositories, so one code clone can serve a work data repo on one machine
and a personal one on another. To search another machine's archive, clone its data repo (from your
private remote) and add it to `read`:

```bash
flo config read ~/Documents/flo-work:~/Documents/flo-personal   # searched, in order
flo config write ~/Documents/flo-work                            # this machine records here
```

`read` is an ordered list and every lookup spans all of it — that is how a machine searches the
other machine's archive without ever writing to it. `write` is **one** path, the root this machine
records into, and is always readable whether or not it is listed. `FLO_DATA` overrides both for one
shell.

These are the only settings **not** committed: they live in `config.local.toml`, which is gitignored,
because which data repo a machine records into is a property of the machine. Everything else in
`config.toml` is shared.

Each root keeps its own `.flo/sync-state.json`, so two machines sharing one data repo never clobber
each other's idea of what has been recorded.
