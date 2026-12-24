#!/usr/bin/env bash
# Installer cases test_install.sh has no room for, each in a throwaway HOME:
# a planted module in the folder the installer starts from, a kit skill that
# is a link, an own file that cannot be backed up, and a ~/.claude rule of the
# user's own in another CLAUDE_HOME.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
T="$(mktemp -d)"
trap 'chmod -R u+rw "$T" 2>/dev/null; rm -rf "$T"' EXIT
export GIT_CONFIG_NOSYSTEM=1
unset PIPELINEKIT_LOG

fail() { echo "test_install_edges: $1" >&2; [ -z "${2:-}" ] || cat "$2" >&2; exit 1; }
# install <case> [CLAUDE_HOME]: install into $T/<case> with --no-serena; the
# exit status in RC, the output in $H/out and $H/err.
install() {
  H="$T/$1" RC=0
  local ch="${2:-$H/.claude}"
  mkdir -p "$H" "$ch"
  HOME="$H" CLAUDE_HOME="$ch" GIT_CONFIG_GLOBAL="$H/.gitconfig" XDG_CONFIG_HOME="$H/.config" \
    PIPELINEKIT_STATE_DIR="$H/state" PIPELINEKIT_GIT_HOOKS=0 USER_NAME="Test User" USER_EMAIL="t@example.com" \
    bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$H/out" 2>"$H/err" || RC=$?
}
seed() { mkdir -p "$T/$1/.claude/skills"; }

# A json.py in the folder the installer starts from is not imported by its
# Python steps: the install succeeds and the planted module never runs.
mkdir -p "$T/cwd"
printf 'open("%s", "w").write("ran")\nraise SystemExit("planted json.py ran")\n' "$T/cwd/ran" >"$T/cwd/json.py"
(cd "$T/cwd" && install cwd && echo "$RC" >"$T/cwd/rc")
[ "$(cat "$T/cwd/rc")" -eq 0 ] || fail "the install failed with a json.py in its folder" "$T/cwd/err"
[ ! -e "$T/cwd/ran" ] || fail "the planted json.py ran"

# A kit skill that is a link to a folder of the user's: the link goes, named
# with its target, and the target is left as it was.
seed link
mkdir -p "$T/link-target"
echo "my checkout" >"$T/link-target/SKILL.md"
ln -s "$T/link-target" "$T/link/.claude/skills/docs-writer"
install link
[ "$RC" -eq 0 ] || fail "the install failed over a linked skill" "$H/err"
grep -qxF "[install] removed the link skills/docs-writer -> $T/link-target (its target is untouched)" "$H/out" ||
  fail "no line naming the removed link" "$H/out"
[ "$(ls -A "$T/link-target")" = "SKILL.md" ] && [ "$(cat "$T/link-target/SKILL.md")" = "my checkout" ] ||
  fail "the link's target changed"
[ ! -L "$H/.claude/skills/docs-writer" ] && [ -f "$H/.claude/skills/docs-writer/SKILL.md" ] ||
  fail "the kit's docs-writer is not installed in place of the link"

# Two own files in a kit skill, one unreadable: the backup stops part way.
# The half-made backup goes, the files stay, and nothing of the kit is copied.
# Root reads the file all the same.
if [ "$(id -u)" -ne 0 ]; then
  seed partial
  own="$T/partial/.claude/skills/docs-writer"
  mkdir -p "$own"
  echo "my notes" >"$own/a-notes.md"
  echo "my secret" >"$own/b-secret.md"
  chmod 000 "$own/b-secret.md"
  install partial
  chmod 644 "$own/b-secret.md"
  [ "$RC" -ne 0 ] || fail "the install went on with own files it could not keep"
  [ "$(cat "$H/err")" = "[install][error] could not copy your own files in skills/docs-writer to $H/.claude/pipelinekit/backup. They are untouched and nothing of the kit was copied. Move them out of the folder yourself, then run the installer again." ] ||
    fail "stderr is not the one line about the own files" "$H/err"
  [ "$(cat "$own/a-notes.md")" = "my notes" ] && [ "$(cat "$own/b-secret.md")" = "my secret" ] ||
    fail "the own files changed"
  if compgen -G "$H/.claude/pipelinekit/backup/skills-docs-writer-*" >/dev/null; then
    fail "a half-made backup was left"
  fi
  for p in hooks git-hooks config skills/kit agents/kit-planner.md pipelinekit/manifest.json; do
    [ ! -e "$H/.claude/$p" ] || fail "a stopped install left $p"
  done
fi

# Another CLAUDE_HOME with no earlier install: a ~/.claude rule of the user's
# own (no manifest says the kit wrote it) is kept and named.
mkdir -p "$T/mine-home"
printf '{"permissions": {"ask": ["Edit(~/.claude/settings.json)"]}}\n' >"$T/mine-home/settings.json"
install mine "$T/mine-home"
[ "$RC" -eq 0 ] || fail "the install into another home failed" "$H/err"
python3 -I - "$T/mine-home/settings.json" <<'PY'
import json, sys
ask = json.load(open(sys.argv[1], encoding="utf-8"))["permissions"]["ask"]
assert ask[0] == "Edit(~/.claude/settings.json)", ask
PY
grep -qxF "[install]   kept: Edit(~/.claude/settings.json) (it names ~/.claude, not this CLAUDE_HOME, and no earlier install here wrote it: remove it if it is not yours)" "$H/out" ||
  fail "no line naming the kept rule" "$H/out"

echo "test_install_edges: PASS"
