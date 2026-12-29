#!/usr/bin/env bash
# Setup script for a Claude Code cloud environment: installs the kit into
# ~/.claude before Claude starts, without serena and with the global git hooks.
# It asks nothing, needs no login and can run any number of times.
#
#   bash setup.sh [VERSION]
#
# VERSION is a branch, a tag or a full commit id of the kit; without it,
# PIPELINEKIT_REF, else DEFAULT_REF below. A branch is read anew on every run, a
# tag or a commit id always gives the same files. PIPELINEKIT_REPO names another
# repository to clone, such as a fork.
#
# A step that fails prints one line that names it. The exit code is always 0:
# a cloud session does not start after a setup script that ends with another.
# What to put into the field of the environment: docs-source/projects.md.

DEFAULT_REF=main # the version to install when none is given
REPO="${PIPELINEKIT_REPO:-https://github.com/Bruce188/pipelinekit}"
GET_LIMIT=120     # seconds for the clone or fetch
INSTALL_LIMIT=150 # seconds for the installer; together under the 5 minutes of the cache

set -u
export HOME="${HOME:-/root}" GIT_TERMINAL_PROMPT=0
KIT_DIR="$HOME/.local/share/pipelinekit"
LOG="$HOME/.local/state/pipelinekit/cloud-setup.log"
STEP="start"
SAID=""
STAGING=""

say() {
  SAID=1
  printf 'pipelinekit setup: %s\n' "$*"
}

# fail <reason>: the one line of a failed step.
fail() {
  local reason
  reason="$(printf '%s' "$1" | tr -s '[:cntrl:]' ' ' | cut -c1-300)"
  say "step \"$STEP\" failed: ${reason:-no reason given}. The session still starts, without the kit or with only a part of it. Log: $LOG"
  exit 0
}

# Whatever ends the script, the session starts and one line was printed.
finish() {
  if [ -n "$STAGING" ]; then rm -rf -- "$STAGING" 2>>"$LOG"; fi
  [ -n "$SAID" ] || say "step \"$STEP\" failed: it was stopped. The session still starts, without the kit or with only a part of it. Log: $LOG"
  exit 0
}

# limited <seconds> <command...>: its output goes to the log, its input is empty.
limited() {
  local seconds=$1
  shift
  if command -v timeout >/dev/null 2>&1; then
    timeout -k 5 "$seconds" "$@"
  else
    "$@"
  fi </dev/null >>"$LOG" 2>&1
}

# why <exit code> <seconds>: the reason of a failed command, from the log.
why() {
  local line
  if [ "$1" = 137 ]; then
    echo "the command was killed"
    return
  fi
  if [ "$1" = 124 ]; then
    echo "it took longer than $2 seconds"
    return
  fi
  line="$(sed -n -e 's/^\[install\]\[error\] //p' -e 's/^ *\[fail\] //p' -e 's/^fatal: //p' -e 's/^error: //p' "$LOG" | tail -n 1)"
  [ -n "$line" ] || line="$(tail -n 1 "$LOG")"
  echo "${line:-exit code $1}"
}

kit_git() { git -C "$KIT_DIR" "$@" 2>>"$LOG"; }

get_kit() {
  local rc=0 backup changes target="$KIT_DIR"
  if [ -e "$KIT_DIR" ]; then
    if [ ! -d "$KIT_DIR/.git" ] || [ "$(kit_git config --local --get remote.origin.url)" != "$REPO" ]; then
      fail "$KIT_DIR is there and is not a clone of $REPO"
    fi
    # Older setups cloned in place. Git writes the index last. Keep the
    # incomplete tree intact in case somebody has since saved files in it.
    if [ ! -f "$KIT_DIR/.git/index" ]; then
      backup="$(mktemp -d "$KIT_DIR.partial.XXXXXXXX" 2>>"$LOG")" ||
        fail "cannot save the incomplete checkout"
      mv -- "$KIT_DIR" "$backup/" 2>>"$LOG" || fail "cannot move the incomplete checkout"
      echo "Saved incomplete checkout in $backup" >>"$LOG"
    fi
  fi
  if [ -e "$KIT_DIR" ]; then
    changes="$(kit_git status --porcelain)" || fail "cannot check for local changes"
    [ -z "$changes" ] || fail "$KIT_DIR has local changes"
    limited "$GET_LIMIT" git -C "$KIT_DIR" fetch --quiet --prune --tags --force origin || rc=$?
  else
    STAGING="$(mktemp -d "$KIT_DIR.clone.XXXXXXXX" 2>>"$LOG")" ||
      fail "cannot create a temporary checkout"
    KIT_DIR="$STAGING"
    limited "$GET_LIMIT" git clone --quiet "$REPO" "$KIT_DIR" || rc=$?
  fi
  [ "$rc" = 0 ] || fail "$(why "$rc" "$GET_LIMIT")"

  # A branch is checked out as a branch, so that /kit can look for updates.
  if kit_git show-ref --verify --quiet "refs/remotes/origin/$REF"; then
    kit_git checkout --quiet --force -B "$REF" "origin/$REF" || rc=$?
  elif kit_git show-ref --verify --quiet "refs/tags/$REF"; then
    kit_git checkout --quiet --force --detach "refs/tags/$REF" || rc=$?
  elif [[ "$REF" =~ ^[0-9a-f]{40}$ ]] && kit_git cat-file -e "$REF^{commit}"; then
    kit_git checkout --quiet --force --detach "$REF" || rc=$?
  else
    fail "$REPO has no branch, tag or full commit id named $REF"
  fi
  [ "$rc" = 0 ] || fail "$(why "$rc" 0)"
  if [ -n "$STAGING" ]; then
    mv -T -- "$STAGING" "$target" 2>>"$LOG" || fail "cannot publish the checkout"
    STAGING=""
    KIT_DIR="$target"
  fi
}

main() {
  local rc=0 commit option tool hooks
  trap finish EXIT
  trap 'exit 0' HUP INT TERM

  STEP="write the log"
  { mkdir -p "${LOG%/*}" "${KIT_DIR%/*}" && : >"$LOG"; } 2>/dev/null ||
    fail "cannot write below $HOME/.local"

  STEP="read the version"
  REF="${1:-${PIPELINEKIT_REF:-$DEFAULT_REF}}"
  [[ "$REF" =~ ^[A-Za-z0-9][A-Za-z0-9._/+-]*$ ]] || fail "$REF is not a version name"

  STEP="check the tools"
  for tool in git python3; do
    command -v "$tool" >/dev/null 2>&1 || fail "$tool is not installed"
  done

  STEP="get the kit"
  get_kit
  commit="$(kit_git rev-parse HEAD)"

  STEP="check the version"
  for option in --no-serena --git-hooks; do
    grep -qF -- "$option)" "$KIT_DIR/scripts/install.sh" 2>>"$LOG" ||
      fail "the installer of $REF has no $option option, so it is too old for this script; name a newer version"
  done

  # Sessions read ~/.claude, so nothing may send the install elsewhere.
  STEP="install the kit"
  limited "$INSTALL_LIMIT" env -u CLAUDE_HOME bash "$KIT_DIR/scripts/install.sh" \
    --no-serena --git-hooks || rc=$?
  [ "$rc" = 0 ] || fail "$(why "$rc" "$INSTALL_LIMIT")"

  # The installer leaves a core.hooksPath that somebody else set alone.
  STEP="switch on the git hooks"
  hooks="$(git config --global --get core.hooksPath)"
  [ "$hooks" = "$HOME/.claude/git-hooks" ] ||
    fail "git's global core.hooksPath is ${hooks:-not set}, not the kit's"

  say "$REF (${commit:0:7}) installed in ~/.claude, git hooks on, ${SECONDS} s"
}

# Called on the last line, so a download that was cut short runs nothing.
main "$@"
