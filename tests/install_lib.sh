#!/usr/bin/env bash
# What the installer tests share: a throwaway HOME in $T, git kept inside it, and
# the checks more than one of them makes. Sourced after `set -euo pipefail`; each
# file gets a home of its own, so CI runs them side by side.
# shellcheck disable=SC2034  # the files that source this use the names
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
T="$(mktemp -d)"
# A case that stops while a folder is read-only still leaves nothing behind.
trap 'chmod -R u+w "$T" 2>/dev/null; rm -rf "$T"' EXIT
export HOME="$T" CLAUDE_HOME="$T/.claude" USER_NAME="Test User" USER_EMAIL="test@example.com"
# Keep git's global config inside $T no matter what the caller's env says.
export GIT_CONFIG_GLOBAL="$T/.gitconfig" XDG_CONFIG_HOME="$T/.config" GIT_CONFIG_NOSYSTEM=1
# The local update stages files. A caller's index or worktree overrides cd.
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_OBJECT_DIRECTORY \
  GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_COMMON_DIR GIT_PREFIX
# The outside-repository checks also run when TMPDIR is inside the checkout.
GIT_CEILING_DIRECTORIES="$(cd "$T/.." && pwd -P)"
export GIT_CEILING_DIRECTORIES
export PIPELINEKIT_GIT_HOOKS=1
# The hooks' event log stays inside $T as well.
export PIPELINEKIT_STATE_DIR="$T/state"

# Executable by anyone; -perm /111 says the same in GNU find only.
EXECUTABLE=(\( -perm -100 -o -perm -010 -o -perm -001 \))
kit_scripts() { # the files below claude/skills committed as executable, tests left out
  git -C "$REPO_ROOT" ls-files -s -- claude/skills | awk '$1 == "100755" { print $4 }' |
    grep -v '/tests/' | sed 's#^claude/##' | sort
}
exec_files() { (cd "$1" && find skills -type f "${EXECUTABLE[@]}" | sort); }

# rules_name <CLAUDE_HOME> <the home as a rule names it> [HOME]: the kit's path
# rules in that home's settings.json name the home, none names ~/.claude/, and
# the self-check finds every kit rule in place.
rules_name() {
  python3 "$REPO_ROOT/tests/kit_rules.py" "$1" "$REPO_ROOT/claude/config/settings.template.json" "$2"
  local report
  report="$(HOME="${3:-$HOME}" CLAUDE_HOME="$1" python3 "$1/skills/kit/check.py" --no-remote --verbose || true)"
  if grep -qE 'kit (deny|ask) rules? missing' <<<"$report"; then
    echo "$(basename "$0" .sh): the self-check misses kit rules in $1" >&2; grep -E 'rules? missing' <<<"$report" >&2; exit 1
  fi
  grep -qE 'settings.json: [0-9]+ kit ask rules$' <<<"$report" ||
    { echo "$(basename "$0" .sh): no kit ask rules counted in $1" >&2; exit 1; }
}
