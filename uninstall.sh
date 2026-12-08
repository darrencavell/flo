#!/usr/bin/env bash
# Undoes install.sh: every link, hook, block and LaunchAgent it made, and nothing else.
#
#   ./uninstall.sh            remove flo from this machine
#   ./uninstall.sh --dry-run  print what would be removed, change nothing
#
# Kept on purpose: your data repos, this code clone, and ~/.config/flo/ (the redaction denylist).
# Something flo did not make is never touched: a symlink is removed only when it points into this
# clone, and the /flo command only when it is still flo's own copy.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DRY=0
case "${1:-}" in
  "") ;;
  --dry-run|-n) DRY=1 ;;
  -h|--help) sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  *) echo "usage: $0 [--dry-run]" >&2; exit 2 ;;
esac

if [ "$(id -u)" -eq 0 ]; then
  echo "error: run this without sudo; flo was installed into your own home."
  exit 1
fi

say() { if [ "$DRY" -eq 1 ]; then echo "would $*"; else echo "ok    $*"; fi; }
run() { if [ "$DRY" -eq 0 ]; then "$@"; fi; }

# unlink <path> <expected target>: removes a symlink only when it is the one install.sh made.
unlink_ours() {
  local link="$1" target="$2"
  if [ -L "$link" ]; then
    if [ "$(readlink "$link")" = "$target" ]; then
      run rm "$link"; say "remove link ${link/#$HOME/\~}"
    else
      echo "keep  ${link/#$HOME/\~} points to $(readlink "$link"), not this clone"
    fi
  elif [ -e "$link" ]; then
    echo "keep  ${link/#$HOME/\~} is not a symlink, so flo did not make it"
  fi
}

# --- LaunchAgent -------------------------------------------------------------------------------
PLIST="$HOME/Library/LaunchAgents/com.flo.sync.plist"
if [ -e "$PLIST" ]; then
  if [ "$(uname)" = "Darwin" ]; then
    run launchctl bootout "gui/$(id -u)/com.flo.sync" 2>/dev/null || true
  fi
  run rm "$PLIST"; say "remove LaunchAgent com.flo.sync"
fi

# --- links and the slash command ---------------------------------------------------------------
unlink_ours "$HOME/.local/bin/flo" "$REPO/bin/flo"
unlink_ours "$HOME/.claude/skills/flo" "$REPO/skill"
unlink_ours "$HOME/.codex/skills/flo" "$REPO/skill"
unlink_ours "$HOME/.gemini/config/skills/flo" "$REPO/skill"

COMMAND="$HOME/.claude/commands/flo.md"
if [ -f "$COMMAND" ]; then
  if cmp -s "$COMMAND" "$REPO/command/flo.md"; then
    run rm "$COMMAND"; say "remove ~/.claude/commands/flo.md"
  else
    echo "keep  ~/.claude/commands/flo.md differs from flo's copy (edited?); delete it by hand"
  fi
fi

# --- marker blocks and hooks -------------------------------------------------------------------
# One Python pass, so every file is read and written the same way and a file is only rewritten when
# something in it is flo's. The patterns match install.sh's, including hooks left by older clones.
DRY="$DRY" python3 - "$HOME" "${FLO_RCFILE:-$HOME/.zshrc}" <<'PY'
import json, os, re, sys
home, rcfile = sys.argv[1:]
dry = os.environ["DRY"] == "1"
FLO_HOOK = re.compile(r"Documents/flo/bin/|bin/flo'? sync\b")
shown = lambda path: path.replace(home, "~", 1)

def report(path, what):
    print(f"{'would' if dry else 'ok   '} remove {what} from {shown(path)}")

def write(path, text):
    """Writes through a symlink, as install.sh did. A file left with nothing in it is removed:
    install.sh creates CLAUDE.md, GEMINI.md and the hook files when they are missing."""
    if dry:
        return
    if text.strip() in ("", "{}"):
        os.remove(path)
        return
    with open(path, "w") as handle:
        handle.write(text)

def drop_block(path, name):
    if not os.path.isfile(path):
        return
    text = open(path).read()
    start, end = f"# >>> {name} >>>", f"# <<< {name} <<<"
    new = re.sub(rf"\n*{re.escape(start)}.*?{re.escape(end)}\n?", "\n", text, flags=re.S)
    if new != text:
        write(path, new.strip("\n") + "\n" if new.strip() else "")
        report(path, f"the '{name}' block")

def load(path):
    if not os.path.isfile(path) or not os.path.getsize(path):
        return None
    with open(path) as handle:
        return json.load(handle)

def save(path, data):
    write(path, json.dumps(data, indent=2))

for path in (".claude/CLAUDE.md", ".codex/AGENTS.md", ".gemini/GEMINI.md"):
    drop_block(os.path.join(home, path), "flo brain")
drop_block(rcfile, "flo cli")

# Claude Code: hook groups whose every hook is flo's go; a group shared with other hooks keeps them.
path = os.path.join(home, ".claude/settings.json")
settings = load(path)
if settings and isinstance(settings.get("hooks"), dict):
    hooks, changed = settings["hooks"], False
    for event in list(hooks):
        groups = []
        for group in hooks[event]:
            kept = [h for h in group.get("hooks", []) if not FLO_HOOK.search(h.get("command", ""))]
            changed |= len(kept) != len(group.get("hooks", []))
            if kept:
                groups.append({**group, "hooks": kept})
        if groups:
            hooks[event] = groups
        else:
            del hooks[event]
    if not hooks:
        del settings["hooks"]
    if changed:
        save(path, settings)
        report(path, "flo's hook")

# Cursor
path = os.path.join(home, ".cursor/hooks.json")
config = load(path)
if config and isinstance(config.get("hooks"), dict) and "stop" in config["hooks"]:
    stop = config["hooks"]["stop"]
    kept = [h for h in stop if not FLO_HOOK.search(h.get("command", ""))]
    if len(kept) != len(stop):
        if kept:
            config["hooks"]["stop"] = kept
        else:
            del config["hooks"]["stop"]
        save(path, config)
        report(path, "flo's stop hook")

# Antigravity: install.sh owns exactly one key.
path = os.path.join(home, ".gemini/config/hooks.json")
config = load(path)
if config and "flo" in config:
    del config["flo"]
    save(path, config)
    report(path, "the 'flo' hook key")
PY

echo
if [ "$DRY" -eq 1 ]; then
  echo "Dry run: nothing changed. Run without --dry-run to do it."
else
  echo "Done. Restart Claude Code and Cursor so they drop the hook."
fi
echo "Kept: your data repos, this clone ($REPO), and ~/.config/flo/ (the redaction denylist,"
echo "which holds secrets in the clear: delete it yourself if you no longer need it)."
