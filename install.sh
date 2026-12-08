#!/usr/bin/env bash
# Sets flo up on this machine. Idempotent: safe to rerun after any change to the repo.
# Run it from wherever you cloned flo, for example:
#   git clone https://github.com/darrencavell/flo.git ~/Documents/flo && ~/Documents/flo/install.sh
# Moved the clone? Rerun it from the new place: every link, hook and block is rewritten to match.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FLO="$REPO/bin/flo"
# The clone home-relative where it can be (~/...), for files that may be shared between machines.
case "$REPO/" in
  "$HOME"/*) REPO_SHOWN="~${REPO#"$HOME"}" ;;
  *)         REPO_SHOWN="$REPO" ;;
esac

if [ "$(uname)" != "Darwin" ]; then
  echo "error: flo's installer supports macOS only for now (the daily pass is a LaunchAgent)."
  exit 1
fi
case "$REPO" in
  *[[:space:]]*) echo "warn  $REPO contains a space; agents may not resolve the BRAIN.md import"
                 echo "      from CLAUDE.md. A path without spaces is the safe choice." ;;
esac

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
  local file="$1" content="$3" start="# >>> $2 >>>" end="# <<< $2 <<<"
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

# A symlink is the whole installation: `flo` on PATH works in any shell, including one whose rc file
# nix builds read-only. Older installs also put a flo() function in the rc file; it is removed below
# so it cannot shadow the binary.
RCFILE="${FLO_RCFILE:-$HOME/.zshrc}"
mkdir -p "$HOME/.local/bin"
ln -sfn "$FLO" "$HOME/.local/bin/flo"
case ":$PATH:" in
  *":$HOME/.local/bin:"*) echo "ok    flo linked into ~/.local/bin" ;;
  *) echo "warn  flo linked into ~/.local/bin, which is not on PATH; add it to your shell config" ;;
esac
if [ -e "$RCFILE" ] && [ -w "$RCFILE" ] && grep -q "flo cli" "$RCFILE"; then
  replace_block "$RCFILE" "flo cli" "# (the flo() function is no longer needed; flo is on PATH)"
  echo "ok    removed the old flo() function from $RCFILE"
fi

# Every Claude session reads BRAIN.md, so it knows to run `flo brief` when something is named.
# Home-relative where possible: CLAUDE.md may be a symlink into a dotfiles repo shared by machines
# whose usernames differ, and this block is written through the link into the committed file.
# The second line tells agents where the code is, since BRAIN.md names no path.
WHERE="flo's code is at $REPO_SHOWN; its command is \`flo\` (or $REPO_SHOWN/bin/flo if flo is not on PATH)."
replace_block "$HOME/.claude/CLAUDE.md" "flo brain" "@$REPO_SHOWN/BRAIN.md
$WHERE"
echo "ok    BRAIN.md imported from ~/.claude/CLAUDE.md ($REPO_SHOWN/BRAIN.md)"

# --- Claude Code hook -----------------------------------------------------------------------------
# Stop: record the session (no cwd guard, chats happen anywhere). There is deliberately no
# SessionStart hook: BRAIN.md is loaded into every session and tells the agent to run
# `flo brief <term>` when something is named, which is where every real use of it came from. The old
# hook only fired when the cwd sat inside a chat folder or the branch carried a ticket id -- 11 of
# 433 sessions -- so this removes it as well as not installing it.
# Any earlier flo hook is replaced, wherever its clone was: it is recognised by running `bin/flo`
# with `sync` (hooks from before the clone could live anywhere also said `Documents/flo/bin/`).
python3 - "$HOME/.claude/settings.json" "$REPO" "$FLO" <<'PY'
import json, os, re, shlex, sys
path, repo, flo = sys.argv[1:]
FLO_HOOK = re.compile(r"Documents/flo/bin/|bin/flo'? sync\b")
settings = json.load(open(path)) if os.path.exists(path) else {}
hooks = settings.setdefault("hooks", {})
for event in ("Stop", "SessionStart"):
    hooks[event] = [group for group in hooks.get(event, [])
                    if not any(FLO_HOOK.search(h.get("command", "")) for h in group.get("hooks", []))]
    if not hooks[event]:
        hooks.pop(event)
hooks.setdefault("Stop", []).append(
    {"hooks": [{"type": "command", "command": f"{shlex.quote(flo)} sync --quiet", "timeout": 30}]})
json.dump(settings, open(path, "w"), indent=2)
PY
echo "ok    Claude hook: Stop -> flo sync (no SessionStart hook; BRAIN.md carries recall)"

# Cursor: a user-level stop hook in ~/.cursor/hooks.json (schema version 1), so a Cursor chat is
# recorded the moment it ends. Other hooks in the file are kept.
if [ -d "$HOME/.cursor" ]; then
  python3 - "$HOME/.cursor/hooks.json" "$REPO" "$FLO" <<'PY'
import json, os, re, shlex, sys
path, repo, flo = sys.argv[1:]
FLO_HOOK = re.compile(r"Documents/flo/bin/|bin/flo'? sync\b")
config = json.load(open(path)) if os.path.exists(path) else {}
config.setdefault("version", 1)
hooks = config.setdefault("hooks", {})
hooks["stop"] = [h for h in hooks.get("stop", [])
                 if repo not in h.get("command", "") and not FLO_HOOK.search(h.get("command", ""))]
hooks["stop"].append({"command": f"{shlex.quote(flo)} sync --quiet", "timeout": 30})
json.dump(config, open(path, "w"), indent=2)
PY
  echo "ok    Cursor hook: stop -> flo sync (Cursor reads the flo skill from ~/.claude/skills)"
fi

# Codex: no @import in AGENTS.md, so BRAIN.md is copied into a marker block (rerun after editing
# it), and the skill is linked where Codex looks for user skills. Skipped until Codex is installed.
if [ -d "$HOME/.codex" ]; then
  replace_block "$HOME/.codex/AGENTS.md" "flo brain" "$(cat "$REPO/BRAIN.md")

$WHERE"
  mkdir -p "$HOME/.codex/skills"
  ln -sfn "$REPO/skill" "$HOME/.codex/skills/flo"
  echo "ok    Codex: BRAIN.md in ~/.codex/AGENTS.md, skill linked"
else
  echo "skip  Codex not installed (rerun this script after installing it)"
fi

# Antigravity CLI (agy, Gemini Enterprise): a Stop hook under the "flo" key of the global
# ~/.gemini/config/hooks.json, the skill where agy finds user skills, and BRAIN.md copied into the
# global ~/.gemini/GEMINI.md (rerun after editing it). agy wants a JSON object on the hook's stdout,
# so flo's own output goes to stderr. Skipped until agy has run once.
if [ -d "$HOME/.gemini/antigravity-cli" ]; then
  mkdir -p "$HOME/.gemini/config/skills"
  python3 - "$HOME/.gemini/config/hooks.json" "$FLO" <<'PY'
import json, os, shlex, sys
path, flo = sys.argv[1:]
config = json.load(open(path)) if os.path.exists(path) and os.path.getsize(path) else {}
config["flo"] = {"Stop": [{"type": "command", "command": f"{shlex.quote(flo)} sync --quiet >&2; echo '{{}}'",
                           "timeout": 30}]}
json.dump(config, open(path, "w"), indent=2)
PY
  ln -sfn "$REPO/skill" "$HOME/.gemini/config/skills/flo"
  replace_block "$HOME/.gemini/GEMINI.md" "flo brain" "$(cat "$REPO/BRAIN.md")

$WHERE"
  echo "ok    Antigravity hook: Stop -> flo sync, skill linked, BRAIN.md in ~/.gemini/GEMINI.md"
else
  echo "skip  Antigravity CLI not installed (rerun this script after running agy once)"
fi

# --- LaunchAgent: the daily pass at 09:00 ------------------------------------------------------------
# Catches sessions no hook recorded (Codex has none) and summarises the last days' sessions, once a
# day so model calls stay few. launchd runs a missed time on wake. The PATH carries the agent CLIs
# (claude, cursor-agent) the summary call runs through.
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
# Code and data are separate repos: this clone is the code, and workflows/ live wherever `read` and
# `write` in config.local.toml (or FLO_DATA) point.
#
# config.local.toml is gitignored, so a fresh clone of the code has no data root and `write` falls
# back to this repo -- flo's original single-repo shape. On a split install that is an accident, and
# backfilling into it would drop every transcript on the machine into the code clone. So the
# backfill only runs once a data root outside this repo is set.
echo
WRITE_ROOT="$("$FLO" config write)"
echo "Data roots (workflows/ live here):"
missing=0
while IFS= read -r root; do
  [ -z "$root" ] && continue
  if [ -d "$root" ]; then echo "  read    $root"; else echo "  MISSING $root"; missing=1; fi
done <<EOF
$("$FLO" config read | tr ':' '\n')
EOF
echo "  write   $WRITE_ROOT"
# flo commits every session it records. Without a git name and email the commit is refused (the
# session is still saved, and flo says so), so say it here, once, rather than in every hook.
if ! git -C "$WRITE_ROOT" config user.name >/dev/null || ! git -C "$WRITE_ROOT" config user.email >/dev/null; then
  echo "warn  git has no name or email, so flo can save sessions but not commit them. Set them once:"
  echo "        git config --global user.name \"Your Name\""
  echo "        git config --global user.email \"you@example.com\""
fi
[ "$missing" -eq 0 ] || echo "  fix with: flo config read <path>[:<path>] / flo config write <path>"

echo
if [ "$WRITE_ROOT" = "$REPO" ]; then
  echo "note  No data root is configured, so flo would record into the code repo itself."
  echo "      Nothing has been recorded. Point it at a data repo first:"
  echo
  echo "        git init ~/Documents/flo-work          # a new, local data repo"
  echo "        flo config write ~/Documents/flo-work"
  echo "        flo config read  ~/Documents/flo-work"
  echo "        flo sync --backfill"
  echo
  echo "      Keep it local or on a private remote: transcripts hold whatever the agents saw."
  echo "      (Add another machine's data repo to \`read\` to search it without writing to it.)"
else
  # Records every session already here. No model calls: summaries are the daily pass's job.
  "$FLO" sync --backfill
fi
echo
echo "Done. Restart Claude Code and Cursor so they pick up the hook. Then just work:"
echo "  flo brief <term>    what was recorded about it"
echo "  flo help            everything else"
