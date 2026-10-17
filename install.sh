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

chmod +x "$FLO"

# --- skill and slash command ------------------------------------------------------------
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
replace_block "${FLO_RCFILE:-$HOME/.zshrc}" "flo cli" "flo() {
  if [ \"\$1\" = \"new\" ] && [ \"\$2\" != \"--help\" ] && [ \"\$2\" != \"-h\" ]; then
    local out
    out=\$(\"$FLO\" \"\$@\") || return 1
    echo \"\$out\"
    [ -d \"\$out\" ] && cd \"\$out\"
  else
    \"$FLO\" \"\$@\"
  fi
}"
echo "ok    flo() shell function in ${FLO_RCFILE:-$HOME/.zshrc} (open a new shell to use it)"

# Every Claude session reads BRAIN.md, so it knows to run `flo brief` when a ticket is in play.
replace_block "$HOME/.claude/CLAUDE.md" "flo brain" "@$REPO/BRAIN.md"
echo "ok    BRAIN.md imported from ~/.claude/CLAUDE.md"

# --- Claude Code hooks ----------------------------------------------------------------------------
# Stop: record the session (no cwd guard, chats happen anywhere). SessionStart: inject the brief
# when the session starts inside a ticket folder or on a ticket branch. Any earlier flo hook is
# replaced, recognised by the repo path in its command.
python3 - "$HOME/.claude/settings.json" "$REPO" "$FLO" <<'PY'
import json, os, sys
path, repo, flo = sys.argv[1:]
settings = json.load(open(path)) if os.path.exists(path) else {}
hooks = settings.setdefault("hooks", {})
for event in ("Stop", "SessionStart"):
    hooks[event] = [group for group in hooks.get(event, [])
                    if not any(repo in h.get("command", "") for h in group.get("hooks", []))]
hooks["Stop"].append({"hooks": [{"type": "command", "command": f"{flo} sync --quiet", "timeout": 30}]})
hooks["SessionStart"].append({"hooks": [{"type": "command", "command": f"{flo} brief --hook", "timeout": 10}]})
json.dump(settings, open(path, "w"), indent=2)
PY
echo "ok    Claude hooks: Stop -> flo sync, SessionStart -> flo brief"

# --- LaunchAgent: summaries every 15 minutes -------------------------------------------------------
PLIST="$HOME/Library/LaunchAgents/com.flo.sync.plist"
CLAUDE_DIR="$(dirname "$(command -v claude)")"
mkdir -p "$HOME/Library/LaunchAgents" "$REPO/.flo"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.flo.sync</string>
  <key>ProgramArguments</key>
  <array><string>$FLO</string><string>sync</string><string>--summarize</string><string>--quiet</string></array>
  <key>EnvironmentVariables</key>
  <dict><key>PATH</key><string>$CLAUDE_DIR:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string></dict>
  <key>StartInterval</key><integer>900</integer>
  <key>StandardErrorPath</key><string>$REPO/.flo/launchd.log</string>
  <key>StandardOutPath</key><string>$REPO/.flo/launchd.log</string>
</dict>
</plist>
EOF
launchctl bootout "gui/$(id -u)/com.flo.sync" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "ok    LaunchAgent com.flo.sync (summaries every 15 min, log in .flo/launchd.log)"

# --- first sync and the repo registry ---------------------------------------------------------------
"$FLO" sync
echo
echo "Registered repositories:"
shopt -s nullglob
found=0
for entry in "$REPO"/repos/*.md; do
  found=1
  slug="$(basename "$entry" .md)"
  path="$(grep -m1 'main checkout' "$entry" | sed 's/.*`\(.*\)`.*/\1/')"
  [ -d "${path/#\~/$HOME}" ] && echo "  ok      $slug -> $path" || echo "  MISSING $slug -> $path"
done
[ "$found" -eq 0 ] && echo "  (none yet)"
echo
echo "Done. Restart Claude Code so it picks up the hooks. Then just work: run 'flo help' any time."
