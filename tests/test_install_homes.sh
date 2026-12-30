#!/usr/bin/env bash
# Install into homes other than ~/.claude, for a user with no name, from a
# checkout where every file is executable, and over settings that cannot be read.
set -euo pipefail
# shellcheck source=tests/install_lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/install_lib.sh"

# The default home, which the other homes are compared with.
bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install.out" 2>&1 ||
  { cat "$T/install.out" >&2; exit 1; }

# Another CLAUDE_HOME: the judge-loop and ship skills name the helper by that
# home's path, and the self-check sees the rewritten files as the installed ones.
KH="$HOME/kit-home"
CLAUDE_HOME="$KH" PIPELINEKIT_GIT_HOOKS=0 bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/kit-home.out" 2>&1
grep -qxF "allowed-tools: Bash(python3 $KH/skills/judge-loop/loop.py *), Bash(python3 $KH/skills/ship/ship_stack.py update *)" "$KH/skills/judge-loop/SKILL.md"
if grep -qF '.claude/skills/judge-loop' "$KH/skills/judge-loop/SKILL.md"; then
  echo "test_install_homes: the skill still names the default home" >&2; exit 1
fi
grep -qF "Bash(python3 $KH/skills/judge-loop/loop.py status *), Bash(python3 $KH/skills/judge-loop/loop.py skip *)" "$KH/skills/ship/SKILL.md" ||
  { echo "test_install_homes: the ship skill does not name loop.py in this home" >&2; exit 1; }
grep -qF "python3 $KH/skills/judge-loop/loop.py <command>" "$KH/skills/ship/SKILL.md" ||
  { echo "test_install_homes: the ship skill's command form names another home" >&2; exit 1; }
if grep -qF '.claude/skills/judge-loop' "$KH/skills/ship/SKILL.md"; then
  echo "test_install_homes: the ship skill still names the default home" >&2; exit 1
fi
report="$(CLAUDE_HOME="$KH" python3 "$KH/skills/kit/check.py" --no-remote --verbose || true)"
grep -qF 'unchanged since install' <<<"$report" ||
  { echo "test_install_homes: no drift report for the other home" >&2; exit 1; }
if grep -qF 'changed since install:' <<<"$report"; then
  echo "test_install_homes: the rewritten skill shows as changed since install" >&2; exit 1
fi
[ "$(git config --global core.hooksPath)" = "$CLAUDE_HOME/git-hooks" ]
# Its path rules name it by its place below HOME.
rules_name "$KH" \~/kit-home

# The kit and ship skills pre-approve their helper by the folder Claude Code
# loads the skill from (${CLAUDE_SKILL_DIR}), so no home needs a rewrite: in
# both homes the rules are the kit's own, and the skill's first command, filled
# in the way Claude Code fills it in, runs the installed helper.
# shellcheck disable=SC2016 # a literal backtick and ${CLAUDE_SKILL_DIR}
run_preload() { # run_preload <home> <skill>: the skill's !`...` line
  local line
  line="$(sed -n 's/^!`\(.*\)`$/\1/p' "$1/skills/$2/SKILL.md")"
  [[ -n "$line" ]] || { echo "test_install_homes: no load command in the $2 skill" >&2; exit 1; }
  (cd "$T" && CLAUDE_HOME="$1" bash -c "${line//'${CLAUDE_SKILL_DIR}'/$1/skills/$2}")
}
for h in "$CLAUDE_HOME" "$KH"; do
  # shellcheck disable=SC2016 # the rules name ${CLAUDE_SKILL_DIR} literally
  grep -qxF 'allowed-tools: Bash(python3 "${CLAUDE_SKILL_DIR}/check.py" *), Bash(python3 "${CLAUDE_SKILL_DIR}/update.py" plan)' "$h/skills/kit/SKILL.md" ||
    { echo "test_install_homes: the kit skill's rules changed in $h" >&2; exit 1; }
  # shellcheck disable=SC2016
  grep -qF 'allowed-tools: Bash(python3 "${CLAUDE_SKILL_DIR}/ship.py" *), ' "$h/skills/ship/SKILL.md" ||
    { echo "test_install_homes: the ship skill's rule for ship.py changed in $h" >&2; exit 1; }
  out="$(run_preload "$h" kit)"
  grep -q '^Result: ' <<<"$out" ||
    { echo "test_install_homes: the kit skill's first command gave no report in $h" >&2; exit 1; }
  out="$(run_preload "$h" ship)"
  grep -q 'not inside a git repository' <<<"$out" ||
    { echo "test_install_homes: the ship skill's first command did not run ship.py in $h" >&2; exit 1; }
done

# The docs-writer skill pre-approves its own helpers the same way. In both
# homes its rules are the kit's own, and the helper commands its text gives,
# filled in the way Claude Code fills them in, run the installed helpers from a
# project's root. Without the markdown package render.py stops with the
# install hint, which still shows it ran from that home. With the package it
# renders guide.md over guide.html, so both hold a part the richness check wants.
DW="$T/dw-project"
mkdir -p "$DW/docs-source" "$DW/documentation"
printf '# Guide\n\nA page.\n\n## One\n\n<details><summary>More</summary>Text.</details>\n' >"$DW/docs-source/guide.md"
cp "$REPO_ROOT/documentation/index.html" "$DW/documentation/guide.html"
# shellcheck disable=SC2016 # the rules name ${CLAUDE_SKILL_DIR} literally
dw_rules='allowed-tools: Read, Write, Edit, Glob, Grep, Bash(python3 "${CLAUDE_SKILL_DIR}/render.py" *), Bash(python3 "${CLAUDE_SKILL_DIR}/verify_toc.py" *), Bash(python3 "${CLAUDE_SKILL_DIR}/richness_check.py" *)'
dw_commands() { # dw_commands <CLAUDE_HOME>
  local h=$1 n=0 cmd rc out
  grep -qxF "$dw_rules" "$h/skills/docs-writer/SKILL.md" ||
    { echo "test_install_homes: the docs-writer skill's rules changed in $h" >&2; exit 1; }
  while IFS= read -r cmd; do
    # shellcheck disable=SC2016
    cmd="${cmd//'${CLAUDE_SKILL_DIR}'/$h/skills/docs-writer}"
    cmd="${cmd//<page>/guide}"
    cmd="${cmd//\/path\/to\/repo/$DW}"
    rc=0
    out="$(cd "$DW" && bash -c "$cmd" 2>&1)" || rc=$?
    if [[ $rc -ne 0 ]] && ! { [[ $cmd == *"/render.py"* && $rc -eq 2 ]] && grep -qF 'pip install markdown' <<<"$out"; }; then
      echo "test_install_homes: a docs-writer command failed in $h: $cmd" >&2
      echo "$out" >&2
      exit 1
    fi
    n=$((n + 1))
  done < <(sed -n 's/^ *\(python3 "${CLAUDE_SKILL_DIR}\/.*\)$/\1/p' "$h/skills/docs-writer/SKILL.md")
  [[ $n -ge 6 ]] ||
    { echo "test_install_homes: the docs-writer skill gives $n helper commands in $h" >&2; exit 1; }
}
for h in "$CLAUDE_HOME" "$KH"; do
  dw_commands "$h"
done

# A home the skills' Bash command patterns cannot hold (a space), or a
# relative one: refused with one line before anything is created.
for h in "$HOME/kit home" rel-home; do
  if (cd "$T" && CLAUDE_HOME="$h" bash "$REPO_ROOT/scripts/install.sh" --no-serena) >"$T/odd.out" 2>&1 ||
    [ "$(grep -c 'nothing was changed' "$T/odd.out")" -ne 1 ] || [ -e "$h" ] || [ -e "$T/$h" ]; then
    echo "test_install_homes: the home '$h' was not refused" >&2; cat "$T/odd.out" >&2; exit 1
  fi
done

# The default home in a HOME with a space: the install and verify pass. More on
# such a home is in test_install_edges.sh.
SU="$T/space user"
mkdir -p "$SU"
HOME="$SU" CLAUDE_HOME="$SU/.claude" GIT_CONFIG_GLOBAL="$SU/.gitconfig" XDG_CONFIG_HOME="$SU/.config" \
  PIPELINEKIT_STATE_DIR="$SU/state" PIPELINEKIT_GIT_HOOKS=0 \
  bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/space.out" 2>&1 &&
  HOME="$SU" CLAUDE_HOME="$SU/.claude" bash "$REPO_ROOT/scripts/verify.sh" >>"$T/space.out" 2>&1 ||
  { echo "test_install_homes: the install or verify failed in a HOME with a space" >&2; cat "$T/space.out" >&2; exit 1; }
# The kit and ship skills' first commands quote their folder, so they run the
# installed helper in this home too.
(
  export HOME="$SU"
  grep -q '^Result: ' <<<"$(run_preload "$SU/.claude" kit)" ||
    { echo "test_install_homes: the kit skill's first command gave no report in a HOME with a space" >&2; exit 1; }
  grep -q 'not inside a git repository' <<<"$(run_preload "$SU/.claude" ship)" ||
    { echo "test_install_homes: the ship skill's first command did not run ship.py in a HOME with a space" >&2; exit 1; }
)
# The docs-writer helpers run from this home as well.
dw_commands "$SU/.claude"

# A home outside HOME: its path rules name it from the root (//).
# Rules an earlier install wrote for ~/.claude/ (its manifest lists them) go;
# the user's own stay.
OU="$T/oh-user" OH="$T/oh-home"
mkdir -p "$OU" "$OH/pipelinekit"
printf '{"settings": {"ask": ["Edit(~/.claude/settings.json)", "Edit(~/.claude/hooks/**)"]}}\n' >"$OH/pipelinekit/manifest.json"
printf '{"permissions": {"ask": ["Edit(~/.claude/settings.json)", "Edit(~/.claude/hooks/**)", "Bash(mine *)"]}}\n' >"$OH/settings.json"
HOME="$OU" CLAUDE_HOME="$OH" GIT_CONFIG_GLOBAL="$OU/.gitconfig" XDG_CONFIG_HOME="$OU/.config" \
  PIPELINEKIT_STATE_DIR="$OU/state" PIPELINEKIT_GIT_HOOKS=0 \
  bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/outside.out" 2>&1 ||
  { echo "test_install_homes: the install into a home outside HOME failed" >&2; cat "$T/outside.out" >&2; exit 1; }
rules_name "$OH" "/$OH" "$OU"
python3 - "$OH/settings.json" <<'PY'
import json, sys
ask = json.load(open(sys.argv[1], encoding="utf-8"))["permissions"]["ask"]
assert ask[0] == "Bash(mine *)", ask
PY
# Below a linked TMPDIR (macOS /var), the rule for the resolved folder follows.
new="Edit(/$OH/settings.json)" RO="$(cd "$OH" && pwd -P)"
[ "$RO" = "$OH" ] || new="$new, Edit(/$RO/settings.json)"
grep -qxF "[install]   replaced: Edit(~/.claude/settings.json) -> $new (the kit's rules name this CLAUDE_HOME)" "$T/outside.out" ||
  { echo "test_install_homes: the replaced ~/.claude rule is not named" >&2; exit 1; }

# No USER and no global git identity, as in containers and cron jobs: the
# install runs to its end, CLAUDE.md names the login name, and the self-check
# is healthy (no [warn] or [fail] line). Without a login name either (a uid with no passwd entry), it
# still finishes and says the name is missing.
no_user() { # no_user <case> [PATH]: install into $T/<case> with no USER or identity
  NU="$T/$1"
  mkdir -p "$NU"
  env -u USER -u LOGNAME -u USER_NAME -u USER_EMAIL PATH="${2:-$PATH}" HOME="$NU" CLAUDE_HOME="$NU/.claude" \
    GIT_CONFIG_GLOBAL="$NU/.gitconfig" XDG_CONFIG_HOME="$NU/.config" PIPELINEKIT_STATE_DIR="$NU/state" \
    PIPELINEKIT_GIT_HOOKS=0 bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/$1.out" 2>&1 ||
    { echo "test_install_homes: the install without USER ($1) failed" >&2; cat "$T/$1.out" >&2; exit 1; }
  env -u USER -u LOGNAME HOME="$NU" CLAUDE_HOME="$NU/.claude" \
    python3 "$NU/.claude/skills/kit/check.py" --no-remote >"$T/$1-check.out" 2>&1 &&
    ! grep -qE '\[(warn|fail)\]' "$T/$1-check.out" ||
    { echo "test_install_homes: the self-check after the install without USER ($1) failed" >&2; cat "$T/$1-check.out" >&2; exit 1; }
}
no_user no-user
grep -qxF "Identity: $(id -un) <>." "$T/no-user/.claude/CLAUDE.md" ||
  { echo "test_install_homes: CLAUDE.md does not name the login name" >&2; grep Identity "$T/no-user/.claude/CLAUDE.md" >&2; exit 1; }
if grep -qF 'no name for CLAUDE.md' "$T/no-user.out"; then
  echo "test_install_homes: a missing-name warning with a login name" >&2; exit 1
fi
mkdir "$T/noid"
printf '#!/bin/sh\necho "id: cannot find name for user ID 4242" >&2\nexit 1\n' >"$T/noid/id"
chmod +x "$T/noid/id"
no_user no-login "$T/noid:$PATH"
grep -qF '[install][warn] no name for CLAUDE.md' "$T/no-login.out" ||
  { echo "test_install_homes: no warning for a missing name" >&2; cat "$T/no-login.out" >&2; exit 1; }
if grep -qF 'cannot find name' "$T/no-login.out"; then
  echo "test_install_homes: the raw id error was shown" >&2; exit 1
fi

# A checkout where every file is executable, as on a Windows drive under WSL:
# the installed skills still carry the bit only on the kit's scripts.
AX="$T/allx"
mkdir -p "$AX/kit" "$AX/home"
cp -R "$REPO_ROOT/claude" "$REPO_ROOT/scripts" "$REPO_ROOT/VERSION" "$AX/kit/"
chmod -R a+x "$AX/kit/claude/skills"
HOME="$AX/home" CLAUDE_HOME="$AX/home/.claude" GIT_CONFIG_GLOBAL="$AX/home/.gitconfig" \
  XDG_CONFIG_HOME="$AX/home/.config" PIPELINEKIT_STATE_DIR="$AX/state" PIPELINEKIT_GIT_HOOKS=0 \
  bash "$AX/kit/scripts/install.sh" --no-serena >"$T/allx.out" 2>&1 ||
  { echo "test_install_homes: the install from an all-executable checkout failed" >&2; cat "$T/allx.out" >&2; exit 1; }
if [ "$(exec_files "$AX/home/.claude")" != "$(kit_scripts)" ]; then
  echo "test_install_homes: an all-executable checkout installed other executables" >&2
  diff <(exec_files "$AX/home/.claude") <(kit_scripts) >&2; exit 1
fi
# A failed verification fails the install; the agents were copied all the
# same, and the closing line still says how to load them.
printf 'echo "Verification FAILED"; exit 1\n' >"$AX/kit/scripts/verify.sh"
rc=0
HOME="$AX/home" CLAUDE_HOME="$AX/home/.claude" GIT_CONFIG_GLOBAL="$AX/home/.gitconfig" \
  XDG_CONFIG_HOME="$AX/home/.config" PIPELINEKIT_STATE_DIR="$AX/state" PIPELINEKIT_GIT_HOOKS=0 \
  bash "$AX/kit/scripts/install.sh" --no-serena >"$T/allx-fail.out" 2>&1 || rc=$?
[ "$rc" -ne 0 ] && grep -qxF "Verification FAILED" "$T/allx-fail.out" && [ "$(tail -n 1 "$T/allx-fail.out")" = \
  "[install] start a new session to load the agents (kit-planner, kit-builder, kit-judge, kit-strong-judge, kit-sweeper)" ] ||
  { echo "test_install_homes: a failed verification exited $rc or left no closing line" >&2; cat "$T/allx-fail.out" >&2; exit 1; }

# Your own agent file in a home given with a trailing slash: it is kept under
# a backup path with no doubled slash.
own_agent() { # own_agent <CLAUDE_HOME> <its absolute path> <case>
  mkdir -p "$2/agents"
  echo "my own judge" >"$2/agents/kit-judge.md"
  (cd "$T" && CLAUDE_HOME="$1" PIPELINEKIT_GIT_HOOKS=0 bash "$REPO_ROOT/scripts/install.sh" --no-serena) >"$T/$3.out" 2>&1 || true
  local said="[install] kept your own kit-judge.md in " line kept
  line="$(grep -F "$said" "$T/$3.out" || true)"
  kept="${line#"$said"}"
  [[ -n "$line" && "$kept" == "$2/pipelinekit/backup/agents-kit-judge.md-"* && "$kept" != *//* && -f "$kept" ]] ||
    { echo "test_install_homes: the $3 home names its agent backup as '$kept'" >&2; exit 1; }
}
own_agent "$HOME/kit-slash/" "$HOME/kit-slash" "trailing slash"

# The rewrite follows the copy at once: an install that stops later (here on a
# settings.json that is not JSON) leaves a skill that already names its home.
KB="$HOME/kit-broken"
mkdir -p "$KB" && printf '{' >"$KB/settings.json"
if CLAUDE_HOME="$KB" PIPELINEKIT_GIT_HOOKS=0 bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/kit-broken.out" 2>&1; then
  echo "test_install_homes: an install over a broken settings.json passed" >&2; exit 1
fi
grep -qxF "allowed-tools: Bash(python3 $KB/skills/judge-loop/loop.py *), Bash(python3 $KB/skills/ship/ship_stack.py update *)" "$KB/skills/judge-loop/SKILL.md" ||
  { echo "test_install_homes: the stopped install left the skill naming ~/.claude" >&2; exit 1; }
grep -qF "Bash(python3 $KB/skills/judge-loop/loop.py status *), Bash(python3 $KB/skills/judge-loop/loop.py skip *)" "$KB/skills/ship/SKILL.md" ||
  { echo "test_install_homes: the stopped install left the ship skill naming ~/.claude" >&2; exit 1; }

echo "test_install_homes: PASS"
