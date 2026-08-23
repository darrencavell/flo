#!/usr/bin/env bash
# Reapply this workflow environment on a new machine.
#   git clone <private-remote> ~/Documents/flo && ~/Documents/flo/workflows/install.sh
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
EXPECTED="$HOME/Documents/flo"

if [ "$REPO" != "$EXPECTED" ]; then
  echo "error: clone must live at $EXPECTED (found $REPO)."
  echo "       the skill resolves WF=~/Documents/workflow; move the clone and re-run."
  exit 1
fi

# link <target> <linkname> <label>
link() {
  local target="$1" name="$2" label="$3"
  mkdir -p "$(dirname "$name")"
  if [ -L "$name" ]; then
    if [ "$(readlink "$name")" = "$target" ]; then echo "ok    $label already linked"; return; fi
    rm "$name"; ln -s "$target" "$name"; echo "ok    $label relinked"
  elif [ -e "$name" ]; then
    echo "error: $name exists and is not a symlink. Move it aside and re-run."; exit 1
  else
    ln -s "$target" "$name"; echo "ok    $label linked"
  fi
}

link "$REPO/skill"             "$HOME/.claude/skills/flo"      "skill      (/flo procedure)"
# The command file is COPIED, not symlinked: command discovery may not follow symlinks that
# point outside ~/.claude, and a 15-line dispatcher is cheap to re-copy. Re-run this script
# after editing command/flo.md.
mkdir -p "$HOME/.claude/commands"
if cmp -s "$REPO/command/flo.md" "$HOME/.claude/commands/flo.md"; then
  echo "ok    command    (/flo in the menu) already current"
else
  cp "$REPO/command/flo.md" "$HOME/.claude/commands/flo.md"
  echo "ok    command    (/flo in the menu) copied"
fi

mkdir -p "$REPO/repos" "$REPO/workflows" "$REPO/tickets"
echo "ok    repos/ and workflows/ present"

echo
echo "Registered repositories:"
shopt -s nullglob
found=0
for f in "$REPO"/repos/*.md; do
  found=1
  slug="$(basename "$f" .md)"
  path="$(grep -m1 'main checkout' "$f" | sed 's/.*`\(.*\)`.*/\1/')"
  expanded="${path/#\~/$HOME}"
  [ -d "$expanded" ] && echo "  ok      $slug -> $path" || echo "  MISSING $slug -> $path (clone it, or update repos/$slug.md)"
done
[ "$found" -eq 0 ] && echo "  (none — add one before using /flo)"

echo
echo "Done. Ask in plain words: \"open PROJ-1234\", \"add a requirement: ...\""
echo "(/flo as a slash command works in the Claude Code CLI; the desktop app routes via the skill.)"
