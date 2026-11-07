#!/usr/bin/env bash
# Sets flo up on this machine. Idempotent: safe to rerun after any change to the repo.
#   git clone git@github.com:darrencavell/flo.git ~/Documents/flo && ~/Documents/flo/install.sh
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
EXPECTED="$HOME/Documents/flo"
FLO="$REPO/bin/flo"

if [ "$REPO" != "$EXPECTED" ]; then
  echo "error: the clone must live at $EXPECTED (found $REPO). Move it and rerun."
  exit 1
fi

# Everything below writes into your own home; as root the files end up root-owned and the
# LaunchAgent is loaded into gui/0, which does not exist.
if [ "$(id -u)" -eq 0 ]; then
  echo "error: run this without sudo."
  exit 1
fi

chmod +x "$FLO"

# --- skill and slash command ------------------------------------------------------------
# Claude Code and Cursor both read skills from ~/.claude/skills, so one link reaches both.
mkdir -p "$HOME/.claude/skills" "$HOME/.claude/commands"
if [ "$(readlink "$HOME/.claude/skills/flo" 2>/dev/null)" != "$REPO/skill" ]; then
  if [ -e "$HOME/.claude/skills/flo" ] && [ ! -L "$HOME/.claude/skills/flo" ]; then
    echo "error: ~/.claude/skills/flo exists and is not a symlink. Move it aside and rerun."; exit 1
  fi
  ln -sfn "$REPO/skill" "$HOME/.claude/skills/flo"
fi
echo "ok    skill linked"
# Copied, not linked: command discovery may not follow a symlink out of ~/.claude.
cp "$REPO/command/flo.md" "$HOME/.claude/commands/flo.md"
echo "ok    /flo command copied"

# --- marker blocks in rc files ----------------------------------------------------------------
# replace_block <file> <name> <content>: writes content between '# >>> name >>>' markers, replacing
# any earlier copy, so an edit here always reaches machines that already ran this script.
replace_block() {
  local file="$1" name="$2" content="$3" start="# >>> $2 >>>" end="# <<< $2 <<<"
  touch "$file"
  python3 - "$file" "$start" "$end" "$content" <<'PY'
import re, sys
path, start, end, content = sys.argv[1:]
text = open(path).read()
block = f"{start}\n{content}\n{end}"
pattern = re.compile(rf"\n*{re.escape(start)}.*?{re.escape(end)}", re.S)
text = pattern.sub(lambda _: "\n\n" + block, text) if pattern.search(text) else text.rstrip("\n") + "\n\n" + block + "\n"
open(path, "w").write(text)
PY
}

# A script cannot cd its parent shell, so `flo new` needs a function to cd into the path it prints.
RCFILE="${FLO_RCFILE:-$HOME/.zshrc}"
FLO_FUNCTION="flo() {
  if [ \"\$1\" = \"new\" ] && [ \"\$2\" != \"--help\" ] && [ \"\$2\" != \"-h\" ]; then
    local out
    out=\$(\"$FLO\" \"\$@\") || return 1
    echo \"\$out\"
    [ -d \"\$out\" ] && cd \"\$out\"
  else
    \"$FLO\" \"\$@\"
  fi
}"
# `flo` on PATH works in any shell, including one whose rc file nix builds read-only. The
# function, where the rc file is writable, adds the cd after `flo new` on top of it.
mkdir -p "$HOME/.local/bin"
ln -sfn "$FLO" "$HOME/.local/bin/flo"
case ":$PATH:" in
  *":$HOME/.local/bin:"*) echo "ok    flo linked into ~/.local/bin" ;;
  *) echo "warn  flo linked into ~/.local/bin, which is not on PATH; add it to your shell config" ;;
esac
if [ ! -e "$RCFILE" ] || [ -w "$RCFILE" ]; then
  replace_block "$RCFILE" "flo cli" "$FLO_FUNCTION"
  echo "ok    flo() shell function in $RCFILE (open a new shell to use it)"
else
  echo "skip  $RCFILE is read-only (home-manager?), so no flo() function: after 'flo new', cd into"
  echo "      the path it prints, or run: cd \"\$(flo new <NAME>)\""
fi

# Every Claude session reads BRAIN.md, so it knows to run `flo brief` when a ticket is in play.
replace_block "$HOME/.claude/CLAUDE.md" "flo brain" "@$REPO/BRAIN.md"
echo "ok    BRAIN.md imported from ~/.claude/CLAUDE.md"

# --- Claude Code hooks ----------------------------------------------------------------------------
# Stop: record the session (no cwd guard, chats happen anywhere). SessionStart: inject the brief
# when the session starts inside a ticket folder or on a ticket branch. Any earlier flo hook is
# replaced, recognised by `Documents/flo/bin/` in its command (older ones spelled the repo
# `"$HOME"/Documents/flo`, so the absolute path alone misses them).
python3 - "$HOME/.claude/settings.json" "$REPO" "$FLO" <<'PY'
import json, os, sys
path, repo, flo = sys.argv[1:]
settings = json.load(open(path)) if os.path.exists(path) else {}
hooks = settings.setdefault("hooks", {})
for event in ("Stop", "SessionStart"):
    hooks[event] = [group for group in hooks.get(event, [])
                    if not any("Documents/flo/bin/" in h.get("command", "") for h in group.get("hooks", []))]
hooks["Stop"].append({"hooks": [{"type": "command", "command": f"{flo} sync --quiet", "timeout": 30}]})
hooks["SessionStart"].append({"hooks": [{"type": "command", "command": f"{flo} brief --hook", "timeout": 10}]})
json.dump(settings, open(path, "w"), indent=2)
PY
echo "ok    Claude hooks: Stop -> flo sync, SessionStart -> flo brief"

# Cursor: a user-level stop hook in ~/.cursor/hooks.json (schema version 1), so a Cursor chat is
# recorded the moment it ends. Other hooks in the file are kept.
if [ -d "$HOME/.cursor" ]; then
  python3 - "$HOME/.cursor/hooks.json" "$REPO" "$FLO" <<'PY'
import json, os, sys
path, repo, flo = sys.argv[1:]
config = json.load(open(path)) if os.path.exists(path) else {}
config.setdefault("version", 1)
hooks = config.setdefault("hooks", {})
hooks["stop"] = [h for h in hooks.get("stop", []) if repo not in h.get("command", "")]
hooks["stop"].append({"command": f"{flo} sync --quiet", "timeout": 30})
json.dump(config, open(path, "w"), indent=2)
PY
  echo "ok    Cursor hook: stop -> flo sync (Cursor reads the flo skill from ~/.claude/skills)"
fi

# Codex: no @import in AGENTS.md, so BRAIN.md is copied into a marker block (rerun after editing
# it), and the skill is linked where Codex looks for user skills. Skipped until Codex is installed.
if [ -d "$HOME/.codex" ]; then
  replace_block "$HOME/.codex/AGENTS.md" "flo brain" "$(cat "$REPO/BRAIN.md")"
  mkdir -p "$HOME/.codex/skills"
  ln -sfn "$REPO/skill" "$HOME/.codex/skills/flo"
  echo "ok    Codex: BRAIN.md in ~/.codex/AGENTS.md, skill linked"
else
  echo "skip  Codex not installed (rerun this script after installing it)"
fi

# --- LaunchAgent: the daily pass at 09:00 ------------------------------------------------------------
# Catches chats no hook recorded (Codex has none), summarises the last days' chats and files the
# inbox, once a day so model calls stay few. launchd runs a missed time on wake. The PATH carries
# the agent CLIs (claude, cursor-agent) the model calls run through.
PLIST="$HOME/Library/LaunchAgents/com.flo.sync.plist"
AGENT_PATH="$HOME/.local/bin"
for cli in claude cursor-agent codex; do
  command -v "$cli" >/dev/null && AGENT_PATH="$AGENT_PATH:$(dirname "$(command -v "$cli")")"
done
mkdir -p "$HOME/Library/LaunchAgents" "$REPO/.flo"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.flo.sync</string>
  <key>ProgramArguments</key>
  <array><string>$FLO</string><string>sync</string><string>--daily</string><string>--quiet</string></array>
  <key>EnvironmentVariables</key>
  <dict><key>PATH</key><string>$AGENT_PATH:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string></dict>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>9</integer><key>Minute</key><integer>0</integer></dict>
  <key>StandardErrorPath</key><string>$REPO/.flo/launchd.log</string>
  <key>StandardOutPath</key><string>$REPO/.flo/launchd.log</string>
</dict>
</plist>
EOF
launchctl bootout "gui/$(id -u)/com.flo.sync" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "ok    LaunchAgent com.flo.sync (flo sync --daily at 09:00, log in .flo/launchd.log)"

# --- data roots and the first sync -------------------------------------------------------------
# Code and data are separate repos: this clone is the code, and workflows/ live wherever the `data`
# key in config.toml (or FLO_DATA) points. Unset, flo keeps everything in this one repo.
echo
echo "Data roots (workflows/ live here; the first one is written to):"
missing=0
while IFS= read -r root; do
  [ -z "$root" ] && continue
  if [ -d "$root" ]; then echo "  ok      $root"; else echo "  MISSING $root"; missing=1; fi
done <<EOF
$("$FLO" config data | tr ':' '\n')
EOF
[ "$missing" -eq 0 ] || echo "  fix with: flo config data <path>[:<path>]  (per machine, not committed)"

# Records every chat already here, without model calls. Filing them is `flo sync --backfill`, which
# says what it would cost and asks first.
echo
"$FLO" sync
echo "next  run 'flo sync --backfill' once to file the chats already on this machine"
echo
echo "Done. Restart Claude Code and Cursor so they pick up the hooks. Then just work: 'flo help' any time."
