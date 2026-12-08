#!/usr/bin/env bash
# install.sh then uninstall.sh in a throwaway home: the home must end up as it started, with the
# user's own settings, hooks and text intact. macOS-only commands are stubbed, so this runs on Linux.
# Run: tests/install_roundtrip.sh
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
export HOME="$WORK/home" FLO_RCFILE="$WORK/home/.zshrc"
mkdir -p "$HOME/.claude" "$HOME/.cursor" "$HOME/.codex" "$HOME/.gemini/antigravity-cli" "$WORK/stub"

# Stubs: uname says Darwin, launchctl does nothing, and `id -u` is not root (both scripts refuse
# root, and a container or CI runner may well be root).
printf '#!/bin/sh\necho Darwin\n' > "$WORK/stub/uname"
printf '#!/bin/sh\n[ "$1" = -u ] && { echo 501; exit 0; }\nexec /usr/bin/id "$@"\n' > "$WORK/stub/id"
printf '#!/bin/sh\nexit 0\n' > "$WORK/stub/launchctl"
chmod +x "$WORK/stub/"*
export PATH="$WORK/stub:$HOME/.local/bin:$PATH"

# What a user already has, which both scripts must leave alone.
printf '# my rules\nBe terse.\n' > "$HOME/.claude/CLAUDE.md"
printf '{"model": "opus", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "say done"}]}]}}' \
  > "$HOME/.claude/settings.json"
printf '{"version": 1, "hooks": {"stop": [{"command": "my-hook"}]}}' > "$HOME/.cursor/hooks.json"
printf '# codex rules\n' > "$HOME/.codex/AGENTS.md"
printf '{"mine": {"Stop": []}}' > "$HOME/.gemini/config.json.keep"
printf 'export EDITOR=vim\n' > "$HOME/.zshrc"
snapshot() { (cd "$HOME" && find . -path ./.flo-data -prune -o -print | LC_ALL=C sort | while read -r f; do
  if [ -L "$f" ]; then echo "$f -> $(readlink "$f")"
  elif [ -f "$f" ]; then case "$f" in *.json) echo "$f $(python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1])), sort_keys=True))' "$f")";;
                                       *) echo "$f $(cksum < "$f")";; esac
  else echo "$f/"; fi; done); }
before="$(snapshot)"

FLO_DATA="$WORK/data" "$REPO/install.sh" > "$WORK/install.log" 2>&1 || { cat "$WORK/install.log"; exit 1; }
grep -q "flo brain" "$HOME/.claude/CLAUDE.md"
grep -q "flo' sync\|flo sync" "$HOME/.claude/settings.json"
[ -L "$HOME/.local/bin/flo" ]

"$REPO/uninstall.sh" --dry-run > "$WORK/dry.log"
grep -q "flo brain" "$HOME/.claude/CLAUDE.md"          # a dry run changes nothing

"$REPO/uninstall.sh" | tee "$WORK/uninstall.log"
after="$(snapshot)"

# install.sh creates folders it needs (skills/, commands/, LaunchAgents/, .local/bin/), and empty
# ones may stay, so only files and links are compared.
diff <(echo "$before" | grep -v '/$') <(echo "$after" | grep -v '/$')
echo "install/uninstall round trip: ok"
