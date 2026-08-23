#!/usr/bin/env bash
# Reapply this workflow environment on a new machine.
#   git clone <private-remote> ~/Documents/workflow && ~/Documents/workflows/_install.sh
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
EXPECTED="$HOME/Documents/workflows"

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

link "$REPO/_skill"             "$HOME/.claude/skills/workflow"      "skill      (/workflow procedure)"
# The command file is COPIED, not symlinked: command discovery may not follow symlinks that
# point outside ~/.claude, and a 15-line dispatcher is cheap to re-copy. Re-run this script
# after editing _command/workflow.md.
mkdir -p "$HOME/.claude/commands"
if cmp -s "$REPO/_command/workflow.md" "$HOME/.claude/commands/workflow.md"; then
  echo "ok    command    (/workflow in the menu) already current"
else
  cp "$REPO/_command/workflow.md" "$HOME/.claude/commands/workflow.md"
  echo "ok    command    (/workflow in the menu) copied"
fi

mkdir -p "$REPO/repos" "$REPO/tickets"
echo "ok    _repos/ present"

echo
echo "Registered repositories:"
shopt -s nullglob
found=0
for f in "$REPO"/_repos/*.md; do
  found=1
  slug="$(basename "$f" .md)"
  path="$(grep -m1 'main checkout' "$f" | sed 's/.*`\(.*\)`.*/\1/')"
  expanded="${path/#\~/$HOME}"
  [ -d "$expanded" ] && echo "  ok      $slug -> $path" || echo "  MISSING $slug -> $path (clone it, or update _repos/$slug.md)"
done
[ "$found" -eq 0 ] && echo "  (none — add one before using /workflow)"

echo
echo "Done. Ask in plain words: \"open PROJ-1234\", \"add a requirement: ...\""
echo "(/workflow as a slash command works in the Claude Code CLI; the desktop app routes via the skill.)"
