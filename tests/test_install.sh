#!/usr/bin/env bash
# Install into a throwaway HOME and check the result. Run twice for idempotence.
# Needs the repo's git history (old kit files are seeded from it).
set -Eeuo pipefail
# Include bare assertions in functions and subshells.
trap 'echo "test_install: line $LINENO failed (exit $?)" >&2' ERR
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
unset PIPELINEKIT_LOG
mkdir -p "$CLAUDE_HOME"/{hooks,agents,skills/ios,skills/commit-conventions,skills/expo} "$CLAUDE_HOME/projects/keep"
echo keep > "$CLAUDE_HOME/projects/keep/f"

# A previous install: unmodified kit copies (must go) and edited ones (must stay).
old() { # print the last committed version of a path that no longer exists
  local c
  c="$(git -C "$REPO_ROOT" rev-list -1 --all -- "$1")"
  git -C "$REPO_ROOT" show "$c:$1" 2>/dev/null || git -C "$REPO_ROOT" show "$c^:$1"
}
for f in skills/commit-conventions/SKILL.md skills/expo/SKILL.md hooks/block-push-main.sh hooks/post-edit-format.sh \
         hooks/denial_tracker.py agents/docs-writer.md; do
  old "claude/$f" > "$CLAUDE_HOME/$f"
done
{ old claude/skills/ios/SKILL.md; echo "my edit"; } > "$CLAUDE_HOME/skills/ios/SKILL.md"
{ old claude/hooks/env-scrub.py; echo "# my edit"; } > "$CLAUDE_HOME/hooks/env-scrub.py"
echo "mine" > "$CLAUDE_HOME/agents/other.md"
# A user's own agent with a kit name (moved to a backup once), and a link with
# another kit name (removed, never followed).
echo "my own judge" > "$CLAUDE_HOME/agents/kit-judge.md"
echo "outside" > "$T/outside-agent.md"
ln -s "$T/outside-agent.md" "$CLAUDE_HOME/agents/kit-builder.md"

# Pre-existing settings: stale and old-kit hooks, a user hook, user rules, an unrelated key,
# and a kit hook edited by hand to start through python3 (replaced, not doubled), and one
# with a second command after `;` (read as a shell reads it: the kit hook, replaced and
# named, since the second command goes with it). A user hook run by `bash -c`
# stays; a kit hook after `-W ignore` is replaced.
H="$CLAUDE_HOME/hooks"
mkdir -p "$H"
printf '#!/bin/sh\n' >"$H/mine.sh"
cat > "$CLAUDE_HOME/settings.json" <<JSON
{"model": "x", "includeCoAuthoredBy": false,
 "env": {"FOO": "1"},
 "permissions": {"allow": ["Bash(ls *)"], "deny": ["Read(secret.txt)"]},
 "hooks": {"Stop": [{"matcher": "*", "hooks": [{"type": "command", "command": "$H/gone.sh"}]}],
           "PostToolUse": [{"matcher": "Edit|Write", "hooks": [
              {"type": "command", "command": "$H/post-edit-format.sh"}]}],
           "PreToolUse": [{"matcher": "Bash", "hooks": [
              {"type": "command", "command": "$H/block-push-main.sh"},
              {"type": "command", "command": "$H/env-scrub.py"},
              {"type": "command", "command": "$H/bash-guard.py;echo x"},
              {"type": "command", "command": "bash -c \"$H/mine.sh arg || true\""},
              {"type": "command", "command": "python3 -W ignore $H/bash-guard.py"},
              {"type": "command", "command": "echo my-hook"}]}],
           "SessionStart": [{"matcher": "startup", "hooks": [
              {"type": "command", "command": "python3 $H/session-check.py"}]}]}}
JSON

# A native Windows shell (Git Bash, MSYS, Cygwin) is refused before anything is written.
mkdir "$T/fakebin"
printf '#!/bin/sh\necho MINGW64_NT-10.0-26200\n' > "$T/fakebin/uname"
chmod +x "$T/fakebin/uname"
if PATH="$T/fakebin:$PATH" CLAUDE_HOME="$T/win" bash "$REPO_ROOT/scripts/install.sh" --no-serena >/dev/null 2>&1; then
  echo "test_install: installer ran under a Windows uname" >&2; exit 1
fi
test ! -e "$T/win"

grep -F 'Set global git core.hooksPath' "$REPO_ROOT/scripts/install.sh" |
  grep -qF 'commit-msg checks the message, pre-commit and pre-merge-commit check the never-stage list, gitleaks and file size'

# The usage text names the agents.
help="$(bash "$REPO_ROOT/scripts/install.sh" --help)"
for a in kit-planner kit-builder kit-judge kit-strong-judge kit-sweeper; do
  grep -qF "$a" <<<"$help"
done

bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install1.out" 2>&1
bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install2.out" 2>&1
grep -qF '[install] copied 10 skills' "$T/install2.out"
n_skills="$(sed -n 's/^KIT_SKILLS=(\(.*\))$/\1/p' "$REPO_ROOT/scripts/install.sh" | wc -w | tr -d ' ')"
n_agents="$(sed -n 's/^KIT_AGENTS=(\(.*\))$/\1/p' "$REPO_ROOT/scripts/install.sh" | wc -w | tr -d ' ')"
[ "$n_agents" = 5 ]
grep -qF "[install] copied $n_skills skills, $n_agents agents, " "$T/install2.out"
# The closing line names the agents and says how to load them.
[ "$(tail -n 1 "$T/install2.out")" = \
  "[install] start a new session to load the agents (kit-planner, kit-builder, kit-judge, kit-strong-judge, kit-sweeper)" ]

PYTHONPATH="$REPO_ROOT/tests" python3 - "$CLAUDE_HOME" "$REPO_ROOT/claude/config/settings.template.json" <<'PY'
import json, sys
from kit_rules import named
d = json.load(open(sys.argv[1] + "/settings.json"))
t = json.load(open(sys.argv[2]))
assert d["model"] == "x", "unrelated key lost"
assert d["attribution"] == {"commit": "", "pr": "", "sessionUrl": False}
assert "includeCoAuthoredBy" not in d
assert d["env"] == {"FOO": "1"}
p = d["permissions"]
assert p["allow"] == ["Bash(ls *)"], "user allow rules changed"
assert p["deny"] == ["Read(secret.txt)"] + named(t["permissions"]["deny"], sys.argv[1]), "deny merge wrong"
assert "mcp__serena__serena_repl" in p["deny"], "serena_repl not denied"
# The default home: the path rules are the template's own, ~/.claude/... as
# written (and named() adds the rule for the folder a linked home resolves to).
assert p["ask"] == named(t["permissions"]["ask"], sys.argv[1]), p["ask"]
assert "Stop" not in d["hooks"], "stale hook not pruned"
hs = [h for g in d["hooks"]["PreToolUse"] for h in g["hooks"]]
cmds = [h["command"] for h in hs]
keys = [json.dumps(h, sort_keys=True) for h in hs]
assert len(keys) == len(set(keys)), "duplicate hooks after re-run"
assert sum(c.endswith("/bash-guard.py") for c in cmds) == 1
assert "echo my-hook" in cmds, "user hook lost"
assert any("/mine.sh arg" in c for c in cmds), "bash -c hook lost"
assert not any(c.endswith(("block-push-main.sh", "env-scrub.py")) for c in cmds), "old kit hook kept"
post = [h["command"].rsplit("/", 1)[-1] for g in d["hooks"]["PostToolUse"] for h in g["hooks"]]
assert post == ["post-edit-format.py"], post
assert not any(";" in c for c in cmds), "kit hook with a second command kept"
assert "${CLAUDE_HOME}" not in json.dumps(d)
(start,) = d["hooks"]["SessionStart"]
assert start["matcher"] == "startup|resume"
assert len(start["hooks"]) == 1, "session check wired twice"
assert start["hooks"][0]["command"].endswith("/hooks/session-check.py")
PY
grep -qxF "[install]   removed hook entry from settings.json: $H/post-edit-format.sh" "$T/install1.out"
grep -qF "kept $H/env-scrub.py" "$T/install1.out"
# The kit hook before `;` is the kit's: replaced, and named for the command it loses.
grep -qxF "[install]   removed hook entry from settings.json: $H/env-scrub.py" "$T/install1.out"
grep -qxF "[install]   removed hook entry from settings.json: $H/bash-guard.py;echo x" "$T/install1.out" ||
  { echo "test_install: the kit hook with a second command was dropped without a word" >&2; exit 1; }
if grep -qF "mine.sh" "$T/install1.out"; then
  echo "test_install: a bash -c hook was named as removed" >&2; exit 1
fi
if grep -qF "removed hook entry from settings.json: python3 $H/session-check.py" "$T/install1.out"; then
  echo "test_install: a kit hook started through python3 was named as removed" >&2; exit 1
fi
grep -q 'Test User <test@example.com>' "$CLAUDE_HOME/CLAUDE.md"
ls "$CLAUDE_HOME"/settings.json.bak-* >/dev/null
test -f "$CLAUDE_HOME/projects/keep/f"
for s in dotnet-conventions deploy exchange-api-keys docs-writer frontend-design mobile kit ship \
         judge-loop garden; do
  test -f "$CLAUDE_HOME/skills/$s/SKILL.md"
done
test -x "$CLAUDE_HOME/skills/ship/ship.py"
test -x "$CLAUDE_HOME/skills/judge-loop/loop.py"
test -x "$CLAUDE_HOME/skills/garden/garden.py"
# The garden scan runs anywhere, a git repository or not, and changes nothing.
(cd "$T" && python3 "$CLAUDE_HOME/skills/garden/garden.py" scan | grep -qx '## Pruning')
# Outside a git repository the judge-loop helper refuses (exit 2).
rc=0
(cd "$T" && python3 "$CLAUDE_HOME/skills/judge-loop/loop.py" status) >/dev/null 2>&1 || rc=$?
[ "$rc" -eq 2 ] || { echo "test_install: loop.py status outside a repository exited $rc" >&2; exit 1; }
for f in SKILL.md LICENSE.txt SOURCE.md; do
  cmp "$REPO_ROOT/claude/skills/frontend-design/$f" "$CLAUDE_HOME/skills/frontend-design/$f"
done
grep -q 'Merges: ask first' "$CLAUDE_HOME/CLAUDE.md"
grep -qx '## Design' "$CLAUDE_HOME/CLAUDE.md"
grep -qx '## Plan, build, judge' "$CLAUDE_HOME/CLAUDE.md"
grep -qx '## Gardening' "$CLAUDE_HOME/CLAUDE.md"
# The helper starts from its installed place and says why it cannot go on.
(cd "$T" && python3 "$CLAUDE_HOME/skills/ship/ship.py" status --exit-zero | grep -q 'not inside a git repository')
# Its modules come along, and running it leaves no cache file in the install.
for f in "$REPO_ROOT"/claude/skills/ship/ship_*.py; do test -f "$CLAUDE_HOME/skills/ship/${f##*/}"; done
test ! -e "$CLAUDE_HOME/skills/ship/__pycache__"
# The standard checks come with the install, with no setting to turn them on.
for f in ship/ship_checks.py ship/ship_combined.py judge-loop/loop_green.py kit/check_project.py; do
  test -f "$CLAUDE_HOME/skills/$f" || { echo "test_install: $f not installed" >&2; exit 1; }
done
python3 "$CLAUDE_HOME/skills/ship/ship.py" green --help >/dev/null
python3 "$CLAUDE_HOME/skills/ship/ship.py" combined --help >/dev/null
test ! -e "$CLAUDE_HOME/skills/commit-conventions"
test ! -e "$CLAUDE_HOME/skills/expo"
test -f "$CLAUDE_HOME/skills/ios/SKILL.md"           # edited: kept
test ! -e "$CLAUDE_HOME/hooks/block-push-main.sh"
test ! -e "$CLAUDE_HOME/hooks/post-edit-format.sh"
test -x "$CLAUDE_HOME/hooks/post-edit-format.py"
test ! -e "$CLAUDE_HOME/hooks/denial_tracker.py"
test -f "$CLAUDE_HOME/hooks/env-scrub.py"            # edited: kept
test ! -e "$CLAUDE_HOME/agents/docs-writer.md"
test -f "$CLAUDE_HOME/agents/other.md"
[ "$(cat "$CLAUDE_HOME/agents/other.md")" = "mine" ]
for a in kit-planner.md kit-builder.md kit-judge.md kit-strong-judge.md kit-sweeper.md; do
  test -f "$CLAUDE_HOME/agents/$a"
  test ! -L "$CLAUDE_HOME/agents/$a"
  cmp "$REPO_ROOT/claude/agents/$a" "$CLAUDE_HOME/agents/$a"
done
[ "$(cat "$T/outside-agent.md")" = "outside" ]           # the link was not followed
grep -qxF "[install] removed the link agents/kit-builder.md (its target is untouched)" "$T/install1.out"
set -- "$CLAUDE_HOME"/pipelinekit/backup/*
[ "$#" -eq 1 ]                                            # the own judge only, not the link
[ -f "$1" ]
[[ "${1##*/}" =~ ^agents-kit-judge\.md-[0-9]{8}-[0-9]{6}$ ]] ||
  { echo "test_install: unexpected backup name ${1##*/}" >&2; exit 1; }
[ "$(cat "$1")" = "my own judge" ]
grep -qxF "[install] kept your own kit-judge.md in $1" "$T/install1.out"
if grep -qF 'kept your own' "$T/install2.out"; then
  echo "test_install: a second install backed up the kit's own agent" >&2; exit 1
fi
test ! -e "$CLAUDE_HOME/hooks/tests"
# Skill tests stay in the repo as the hook tests do, no SKILL.md is executable,
# and the executable files are the scripts the repo commits as executable.
if [ -n "$(find "$CLAUDE_HOME/skills" -name tests)" ]; then
  echo "test_install: a tests folder was installed below skills/" >&2; exit 1
fi
# Executable by anyone; -perm /111 says the same in GNU find only.
EXECUTABLE=(\( -perm -100 -o -perm -010 -o -perm -001 \))
if [ -n "$(find "$CLAUDE_HOME/skills" -name SKILL.md "${EXECUTABLE[@]}")" ]; then
  echo "test_install: an installed SKILL.md is executable" >&2; exit 1
fi
kit_scripts() { # the files below claude/skills committed as executable, tests left out
  git -C "$REPO_ROOT" ls-files -s -- claude/skills | awk '$1 == "100755" { print $4 }' |
    grep -v '/tests/' | sed 's#^claude/##' | sort
}
exec_files() { (cd "$1" && find skills -type f "${EXECUTABLE[@]}" | sort); }
if [ "$(exec_files "$CLAUDE_HOME")" != "$(kit_scripts)" ]; then
  echo "test_install: the installed executables are not the kit's scripts" >&2
  diff <(exec_files "$CLAUDE_HOME") <(kit_scripts) >&2; exit 1
fi
test -f "$CLAUDE_HOME/skills/judge-loop/loop_start.py"
for h in commit-msg pre-commit pre-merge-commit pre-push; do test -x "$CLAUDE_HOME/git-hooks/$h"; done
[ "$(git config --global core.hooksPath)" = "$CLAUDE_HOME/git-hooks" ]
python3 - "$CLAUDE_HOME" "$REPO_ROOT" <<'PY'
import json, subprocess, sys
home, repo = sys.argv[1:]
m = json.load(open(f"{home}/pipelinekit/manifest.json"))
head = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
assert m["commit"] == head, "manifest commit is not the checkout's HEAD"
assert m["hooks_path"] == f"{home}/git-hooks", "manifest missed the hooks path set by this install"
assert "skills/kit/check.py" in m["files"] and all(m["files"].values()), "manifest file list incomplete"
assert not [f for f in m["files"] if f.startswith("skills/judge-loop/tests/")], "manifest expects the judge-loop tests"
assert "skills/ship/ship_gates.py" in m["files"], "manifest missed a module of ship.py"
assert "skills/kit/check_core.py" in m["files"], "manifest missed a module of check.py"
PY
CLAUDE_HOME="$CLAUDE_HOME" bash "$REPO_ROOT/scripts/verify.sh" >/dev/null
# The session-start check has nothing to say about a fresh install.
# Run from "$T" so open work in the checkout's docs/ is not counted.
( cd "$T" && [ -z "$(echo '{}' | "$CLAUDE_HOME/hooks/session-check.py")" ] )
# On resume only Claude gets a reminder.
echo '{"source":"resume"}' | "$CLAUDE_HOME/hooks/session-check.py" | python3 -c '
import json, sys
out = json.load(sys.stdin)
assert out["hookSpecificOutput"]["additionalContext"] and "systemMessage" not in out
'
# The checker's modules are installed, and running it leaves no cache file there.
for f in check_base.py check_core.py check_events.py; do test -f "$CLAUDE_HOME/skills/kit/$f"; done
test -f "$CLAUDE_HOME/hooks/filesize.py"
test -f "$CLAUDE_HOME/hooks/openwork.py"
test -f "$CLAUDE_HOME/hooks/shellwords.py"
test -f "$CLAUDE_HOME/hooks/shellrun.py"
test -f "$CLAUDE_HOME/hooks/waitloop.py"
test -f "$CLAUDE_HOME/hooks/pr_merge_guard.py"
for f in ghguard.py mergeguard.py gitconfigguard.py; do test -f "$CLAUDE_HOME/hooks/$f"; done
test -f "$CLAUDE_HOME/skills/kit/protect.py"
test ! -e "$CLAUDE_HOME/skills/kit/__pycache__"
# Its live probe has pre-commit refuse a file over the size limit, which logs
# the refusal through kitlog.py: that leaves no cache file beside the hooks.
test ! -e "$CLAUDE_HOME/hooks/__pycache__"

# An installed agent edited by hand: the check lists it, an install restores it
# without a backup.
echo "my edit" >> "$CLAUDE_HOME/agents/kit-planner.md"
report="$(python3 "$CLAUDE_HOME/skills/kit/check.py" --no-remote)"
grep -qF 'changed since install: agents/kit-planner.md' <<<"$report"
bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install3.out" 2>&1
cmp "$REPO_ROOT/claude/agents/kit-planner.md" "$CLAUDE_HOME/agents/kit-planner.md"
if grep -qF 'kept your own' "$T/install3.out"; then
  echo "test_install: an edited kit agent was backed up" >&2; exit 1
fi
set -- "${CLAUDE_HOME}"/pipelinekit/backup/agents-*
[ "$#" -eq 1 ]
[ -f "$1" ]

# A local update retires a rule and three lines with placeholders. Similar
# user rules must survive and be named on the last line of the installed
# updater, even when it prints other warnings.
(
  export HOME="$T/update" CLAUDE_HOME="$T/update/.claude" GIT_CONFIG_GLOBAL="$T/update/.gitconfig"
  mkdir "$HOME"
  git init -q -b main "$T/origin"
  cd "$T/origin"
  [ "$(git rev-parse --git-path index)" = .git/index ] ||
    { echo "test_install: refusing to stage outside the temporary index" >&2; exit 1; }
  git config user.name "$USER_NAME"
  git config user.email "$USER_EMAIL"
  cp -R "$REPO_ROOT"/{.gitignore,VERSION,claude,scripts} .
  cat >>claude/CLAUDE.md.template <<'EOF'

- An instruction from the previous release.

## User Identity

- Name: ${USER_NAME}
- Email: ${USER_EMAIL}
@${CLAUDE_HOME}/rules/workflow.md
EOF
  git add .
  git commit -qm "feat: install the old template"
  git clone -q . "$T/checkout"
  cp "$REPO_ROOT/claude/CLAUDE.md.template" claude/
  git commit -qam "refactor: retire the old identity and import"
  target="$(git rev-parse HEAD)"
  cd "$T/checkout"
  bash scripts/install.sh --no-serena --git-hooks >"$T/before-update.out" 2>&1
  cat >"$T/rules" <<'EOF'
Merges: ask first
- Name: Use the team convention.
- Email: Ask before sending.
@./team/rules/workflow.md
Identity: Team <team@example.com>.
EOF
  cat "$T/rules" >>"$CLAUDE_HOME/CLAUDE.md"
  # Each edited retired hook warns before the installer reaches CLAUDE.md.
  for hook in env-scrub.py denial_tracker.py _pathguard.py _promptguard.py _never_stage_match.py; do
    echo "# my edit" >"$CLAUDE_HOME/hooks/$hook"
  done
  python3 "$CLAUDE_HOME/skills/kit/update.py" apply --to "$target" >"$T/update.out" ||
    { echo "test_install: update failed" >&2; cat "$T/update.out" >&2; exit 1; }
  { printf '## Local\n\n'; cat "$T/rules"; } >"$T/want-local"
  sed -n '/^## Local$/,$p' "$CLAUDE_HOME/CLAUDE.md" | diff -u "$T/want-local" -
  last="$(tail -n 1 "$T/update.out")"
  [[ "$last" == "Updated "*'Installer warning'*'CLAUDE.md: kept 5 lines'*'## Local'*'CLAUDE.md.bak-'* ]] ||
    { echo "test_install: missing installer warning in update result: $last" >&2; exit 1; }
  while IFS= read -r rule; do
    [[ "$last" == *"'$rule'"* ]] ||
      { echo "test_install: missing '$rule' in update result: $last" >&2; exit 1; }
  done <"$T/rules"
)

# A raw copy of the template must render cleanly. The same import that the
# old kit shipped can also be a new user rule beside today's instructions.
(
  export HOME="$T/merge" CLAUDE_HOME="$T/merge/.claude" GIT_CONFIG_GLOBAL="$T/merge/.gitconfig"
  unset USER_EMAIL
  mkdir -p "$CLAUDE_HOME"
  md="$CLAUDE_HOME/CLAUDE.md"
  reinstall() {
    bash "$REPO_ROOT/scripts/install.sh" --no-serena --git-hooks >"$T/merge.out" 2>&1 ||
      { echo "test_install: reinstall failed" >&2; cat "$T/merge.out" >&2; exit 1; }
  }
  cp "$REPO_ROOT/claude/CLAUDE.md.template" "$md"
  reinstall
  grep -qxF "Identity: $USER_NAME <>." "$md"
  if grep -qxF '## Local' "$md"; then echo "test_install: raw template copied to Local" >&2; exit 1; fi

  { printf 'Merges: ask first\n\n'; cat "$md"; printf '\n- Email:\n@~/.claude/rules/workflow.md\n'; } >"$T/edited"
  mv "$T/edited" "$md"
  USER_NAME="New Name" reinstall
  grep -qxF 'Identity: New Name <>.' "$md"
  cat >"$T/want-local" <<'EOF'
## Local

Merges: ask first

- Email:
@~/.claude/rules/workflow.md
EOF
  sed -n '/^## Local$/,$p' "$md" | diff -u "$T/want-local" -
  grep -qF "): 'Merges: ask first', '- Email:', '@~/.claude/rules/workflow.md'" "$T/merge.out"

  # Rendering a historical name must never turn a fragment into a kit line.
  printf 'Merges: ask first\n' >"$md"
  USER_NAME=$'Ana\nMerges: ask first' USER_EMAIL=new@example.test reinstall
  [ "$(sed -n '/^## Local$/,$p' "$md")" = $'## Local\n\nMerges: ask first' ]
  grep -qF "): 'Merges: ask first'" "$T/merge.out"

  # Before manifests, the kit used different defaults, absolute imports
  # and later a path to never-stage.txt. None should survive a move.
  # Try the first file with no manifest, then restore older files over
  # the current installation, where the manifest belongs to a newer file.
  unset USER_NAME
  rm -f "$CLAUDE_HOME/pipelinekit/manifest.json"
  for rev in '76e4278^' 76dc8d6 76e4278; do
    if ! git -C "$REPO_ROOT" cat-file -e "$rev:claude/CLAUDE.md.template" 2>/dev/null; then
      [ -z "${CI:-}" ] || { echo "test_install: commit $rev is missing in CI" >&2; exit 1; }
      echo "test_install: skipped the template of $rev: not in this clone's history (a shallow clone?)"
      continue
    fi
    git -C "$REPO_ROOT" show "$rev:claude/CLAUDE.md.template" |
      sed 's|${USER_NAME}|developer|g; s|${USER_EMAIL}|you@example.com|g; s|${CLAUDE_HOME}|/old/home|g' >"$md"
    reinstall
    if grep -qxF '## Local' "$md"; then
      echo "test_install: kept generated instructions from $rev" >&2
      sed -n '/^## Local$/,$p' "$md" >&2
      exit 1
    fi
  done

  # A few familiar lines do not identify a previous installation. The
  # example header inside the user's code fence must stay intact too.
  rm -f "$CLAUDE_HOME/pipelinekit/manifest.json"
  cat >"$T/example" <<'EOF'
- Commit, push, or open PRs only when asked.

~~~markdown
# User-Level Instructions

Identity: Team <support@example.test>.

## Git
~~~

````markdown
```sh
x
```
## Git
````
EOF
  cp "$T/example" "$md"
  reinstall
  { printf '## Local\n\n'; cat "$T/example"; } >"$T/want-local"
  sed -n '/^## Local$/,$p' "$md" | diff -u "$T/want-local" -

  # The kit's own identity line is the kit's even when a rule sits right
  # under it, and even when it renders empty.
  rm "$md"
  USER_NAME=Ann USER_EMAIL=a@x.test reinstall
  awk '{ print } /^Identity: Ann <a@x.test>\.$/ { print "Merges: ask first" }' "$md" >"$T/edited"
  mv "$T/edited" "$md"
  USER_NAME=Ann USER_EMAIL=a@x.test reinstall
  [ "$(sed -n '/^## Local$/,$p' "$md")" = $'## Local\n\nMerges: ask first' ]
  rm "$md"
  # No login name either (a failing id), so the identity renders empty.
  mkdir -p "$T/noid-merge"
  printf '#!/bin/sh\nexit 1\n' >"$T/noid-merge/id"
  chmod +x "$T/noid-merge/id"
  for _ in 1 2 3; do PATH="$T/noid-merge:$PATH" USER='' USER_NAME='' USER_EMAIL='' reinstall; done
  grep -qxF 'Identity:  <>.' "$md"
  if grep -qxF '## Local' "$md" || grep -qF 'CLAUDE.md: kept' "$T/merge.out"; then
    echo "test_install: an empty kit identity was kept as a user line" >&2; exit 1
  fi
  USER_NAME=Ann USER_EMAIL=a@x.test reinstall
  grep -qxF 'Identity: Ann <a@x.test>.' "$md"
  if grep -qxF '## Local' "$md" || grep -qF 'CLAUDE.md: kept' "$T/merge.out"; then
    echo "test_install: an empty kit identity was kept once a name was set" >&2; exit 1
  fi

  # A second header the user appended is theirs: its identity is kept.
  rm "$md"
  USER_NAME=Ann USER_EMAIL=a@x.test reinstall
  printf '\n# User-Level Instructions\n\nIdentity: Release Team <release@example.test>.\n\n## Git\n' >>"$md"
  USER_NAME=Ann USER_EMAIL=a@x.test reinstall
  [ "$(sed -n '/^## Local$/,$p' "$md")" = $'## Local\n\nIdentity: Release Team <release@example.test>.' ]
  grep -qF "): 'Identity: Release Team <release@example.test>.'" "$T/merge.out"

  # A CLAUDE.md the installer cannot read is left as it is, with no backup.
  if [ "$(id -u)" = 0 ]; then
    echo "test_install: skipped the unreadable CLAUDE.md case: root reads any file"
  else
    cp "$md" "$T/unreadable"
    n_bak="$(find "$CLAUDE_HOME" -maxdepth 1 -name 'CLAUDE.md.bak-*' | wc -l)"
    chmod 000 "$md"
    if bash "$REPO_ROOT/scripts/install.sh" --no-serena --git-hooks >"$T/merge.out" 2>&1; then
      echo "test_install: the install went on past a CLAUDE.md it cannot read" >&2; exit 1
    fi
    chmod 600 "$md"
    grep -qxF "[install][error] cannot read $md (Permission denied); it is untouched" "$T/merge.out"
    grep -qF "[install][error] the install stopped before writing CLAUDE.md; your CLAUDE.md is untouched." "$T/merge.out"
    cmp "$md" "$T/unreadable"
    [ "$(find "$CLAUDE_HOME" -maxdepth 1 -name 'CLAUDE.md.bak-*' | wc -l)" -eq "$n_bak" ]
  fi
)

# An install from a copy without git history cannot tell an older kit rule
# from a line of the user's: it keeps the line and says so.
(
  export HOME="$T/nogit" CLAUDE_HOME="$T/nogit/.claude" GIT_CONFIG_GLOBAL="$T/nogit/.gitconfig"
  mkdir -p "$T/nogit/kit" "$CLAUDE_HOME"
  cp -R "$REPO_ROOT"/{VERSION,claude,scripts} "$T/nogit/kit/"
  sed 's|${USER_NAME}|Test User|; s|${USER_EMAIL}|test@example.com|; s|${CLAUDE_HOME}|'"$CLAUDE_HOME"'|g' \
    "$REPO_ROOT/claude/CLAUDE.md.template" >"$CLAUDE_HOME/CLAUDE.md"
  printf -- '- A rule of an older kit release.\n' >>"$CLAUDE_HOME/CLAUDE.md"
  bash "$T/nogit/kit/scripts/install.sh" --no-serena --git-hooks >"$T/nogit.out" 2>&1 ||
    { echo "test_install: install without history failed" >&2; cat "$T/nogit.out" >&2; exit 1; }
  grep -qE "\): '- A rule of an older kit release\.'\. Some may be rules of an older kit release: this checkout has no history to tell them apart\.$" "$T/nogit.out" ||
    { echo "test_install: no word that the kept lines may be the kit's" >&2; grep -F CLAUDE.md "$T/nogit.out" >&2; exit 1; }
  # A CLAUDE.md with no kit header keeps every line; none is an older kit rule.
  printf '## Git\n\nJudge loop: off\n' >"$CLAUDE_HOME/CLAUDE.md"
  bash "$T/nogit/kit/scripts/install.sh" --no-serena --git-hooks >"$T/nogit2.out" 2>&1 ||
    { echo "test_install: reinstall without history failed" >&2; cat "$T/nogit2.out" >&2; exit 1; }
  if grep -qF "older kit release" "$T/nogit2.out"; then
    echo "test_install: a file of the user's said to hold kit rules" >&2; exit 1
  fi
  [ "$(sed -n '/^## Local$/,$p' "$CLAUDE_HOME/CLAUDE.md" | grep -cxE '## Git|Judge loop: off')" -eq 2 ] ||
    { echo "test_install: a user line was lost" >&2; cat "$CLAUDE_HOME/CLAUDE.md" >&2; exit 1; }
)

# The user-level CLAUDE.md on a reinstall: lines of the user's own (here two
# rules, a heading and a code block, put in among the kit's sections) are kept
# under "## Local" at the end, and the installer names what it moved there.
# An identity line with an old name is the kit's: only the current one stays.
cp "$CLAUDE_HOME/CLAUDE.md" "$T/rendered.md"
python3 - "$T/rendered.md" "$CLAUDE_HOME/CLAUDE.md" <<'PY'
import sys
src, dst = sys.argv[1:]
out = []
for line in open(src, encoding="utf-8").read().splitlines():
    if line.startswith("Identity: "):
        line = "Identity: Old Name <old@example.com>."
    out.append(line)
    if line == "## GitHub (when the repo has a GitHub remote)":
        out += ["", "Merges: ask first", ""]
    if line == "## Plan, build, judge":
        out += ["", "Judge to 10: the guard hooks"]
    if line == "- Verify before claiming done: run the build/tests after each change.":
        out[-1] = line[:-1] + ", and the lint commands the project's CI runs, exactly as it runs them."
out += ["", "## Mine", "", "```sh", "make check", "make lint", "```"]
open(dst, "w", encoding="utf-8").write("\n".join(out) + "\n")
PY
bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install4.out" 2>&1
python3 - "$T/rendered.md" "$CLAUDE_HOME/CLAUDE.md" <<'PY'
import sys
rendered = open(sys.argv[1], encoding="utf-8").read()
new = open(sys.argv[2], encoding="utf-8").read()
edit = "- Verify before claiming done: run the build/tests after each change, and the lint commands the project's CI runs, exactly as it runs them."
want = rendered + f"\n## Local\n\n{edit}\n\nJudge to 10: the guard hooks\n\nMerges: ask first\n\n## Mine\n\n```sh\nmake check\nmake lint\n```\n"
assert new == want, "CLAUDE.md after the reinstall, from its first change:\n" + new[next((i for i, (a, b) in enumerate(zip(new, want)) if a != b), min(len(new), len(want))) - 300:]
PY
# Named: five lines, the long one cut at 80 characters, not the fence lines.
grep -qE "^\[install\]\[warn\] CLAUDE.md: kept 6 lines of yours that the kit's template does not have; they are now under '## Local' at the end of the file \(the old file is in .*/CLAUDE.md.bak-[0-9]{8}-[0-9]{6}\): '- Verify before claiming done: run the build/tests after each change, and the\.\.\.', 'Judge to 10: the guard hooks', 'Merges: ask first', '## Mine', 'make check' and 1 more\. The kit lines your file lacked are back in their sections; where a kept line is your edit of one, delete the version you do not want\.$" \
  "$T/install4.out" ||
  { echo "test_install: no warning naming the moved CLAUDE.md lines" >&2; grep -F 'CLAUDE.md' "$T/install4.out" >&2; exit 1; }
[ "$(grep -c "CLAUDE.md: kept" "$T/install4.out")" -eq 1 ] ||
  { echo "test_install: more than one warning for the moved lines" >&2; exit 1; }
if grep -qF 'CLAUDE.md: kept' "$T/install2.out"; then
  echo "test_install: a moved-lines warning for a CLAUDE.md the kit wrote" >&2; exit 1
fi
# Again: the lines stay where they are, nothing is named, no new backup.
# Run from a folder whose json.py, re.py and subprocess.py must not stand in
# for python's own modules.
cp "$CLAUDE_HOME/CLAUDE.md" "$T/merged.md"
mkdir "$T/bak4" "$T/planted"
mv "$CLAUDE_HOME"/CLAUDE.md.bak-* "$T/bak4/"
for m in json re subprocess; do
  echo 'open(__file__ + ".ran", "w").close()' >"$T/planted/$m.py"
done
(cd "$T/planted" && bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install5.out" 2>&1)
if ls "$T"/planted/*.ran >/dev/null 2>&1; then
  echo "test_install: the installer ran a module of the folder it was started from" >&2; exit 1
fi
cmp "$T/merged.md" "$CLAUDE_HOME/CLAUDE.md"
if ls "$CLAUDE_HOME"/CLAUDE.md.bak-* >/dev/null 2>&1; then
  echo "test_install: a second install backed up an unchanged CLAUDE.md" >&2; exit 1
fi
if grep -qE 'backed up CLAUDE.md|CLAUDE.md: kept' "$T/install5.out"; then
  echo "test_install: a second install spoke about an unchanged CLAUDE.md" >&2; exit 1
fi
# What the user puts under "## Local" is theirs as it is, a kit heading, a
# bare fence and trailing spaces too: kept, not named.
printf 'Release files: CHANGELOG.md  \n\n\n## Git\n```\n' >> "$CLAUDE_HOME/CLAUDE.md"
cp "$CLAUDE_HOME/CLAUDE.md" "$T/merged.md"
bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install6.out" 2>&1
cmp "$T/merged.md" "$CLAUDE_HOME/CLAUDE.md"
if grep -qF 'CLAUDE.md: kept' "$T/install6.out"; then
  echo "test_install: a line already under '## Local' was named as moved" >&2; exit 1
fi
# A new line of the user's above "## Local" joins the end of that section, and
# only it is named.
python3 - "$CLAUDE_HOME/CLAUDE.md" <<'PY'
import sys
path = sys.argv[1]
text = open(path, encoding="utf-8").read()
head = "## GitHub (when the repo has a GitHub remote)\n"
assert text.count(head) == 1
open(path, "w", encoding="utf-8").write(text.replace(head, head + "\nNew rule\n"))
PY
bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install6b.out" 2>&1
python3 - "$T/merged.md" "$CLAUDE_HOME/CLAUDE.md" <<'PY'
import sys
want = open(sys.argv[1], encoding="utf-8").read().rstrip("\n") + "\n\nNew rule\n"
assert open(sys.argv[2], encoding="utf-8").read() == want, "the new line did not join the end of '## Local'"
PY
grep -qE "^\[install\]\[warn\] CLAUDE.md: kept 1 line of yours that the kit's template does not have; it is now under '## Local' .*\): 'New rule'\.$" "$T/install6b.out" ||
  { echo "test_install: the new line above '## Local' was not named alone" >&2; exit 1; }
# A file of the user's own: a byte order mark, switch lines (one numbered) and
# no kit section. Every line is kept, without the mark, and named.
printf '\xef\xbb\xbfJudge loop: off\n\n1. Judges: tests\n' > "$CLAUDE_HOME/CLAUDE.md"
bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install7.out" 2>&1
[ "$(sed -n '/^## Local$/,$p' "$CLAUDE_HOME/CLAUDE.md")" = $'## Local\n\nJudge loop: off\n\n1. Judges: tests' ] ||
  { echo "test_install: the own file's lines were not kept under '## Local'" >&2; exit 1; }
grep -qE "^\[install\]\[warn\] CLAUDE.md: kept 2 lines of yours that the kit's template does not have; they are now under '## Local' at the end of the file \(the old file is in [^)]*\): 'Judge loop: off', '1. Judges: tests'\.$" "$T/install7.out" ||
  { echo "test_install: the kept switch lines were not named" >&2; exit 1; }
# Every switch key the judge loop reads (KEYS in loop_start.py), and the ship
# skill's Merges:, survives a reinstall under "## Local".
python3 - "$REPO_ROOT/claude/skills/judge-loop/loop_start.py" >"$CLAUDE_HOME/CLAUDE.md" <<'PY'
import ast, sys
tree = ast.parse(open(sys.argv[1], encoding="utf-8").read())
keys = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
            and any(getattr(t, "id", "") == "KEYS" for t in n.targets))
assert keys, "KEYS is gone from loop_start.py"
for key in [*keys.values(), "Merges"]:
    print(f"{key}: x")
PY
cp "$CLAUDE_HOME/CLAUDE.md" "$T/keys.md"
bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install7k.out" 2>&1
[ "$(sed -n '/^## Local$/,$p' "$CLAUDE_HOME/CLAUDE.md" | tail -n +3)" = "$(cat "$T/keys.md")" ] ||
  { echo "test_install: a switch line the judge loop or ship reads was not kept" >&2; exit 1; }
# A line that is not UTF-8, or that holds a form feed or U+2028, keeps its
# bytes; the warning shows them as '?'. A locale that cannot write an em dash
# does not stop the install.
printf 'caf\xe9 rules\na\fb rule\nx\xe2\x80\xa8y\nUse \xe2\x80\x94 dashes\n' > "$CLAUDE_HOME/CLAUDE.md"
latin1="$(locale -a 2>/dev/null | grep -iEm1 '\.(iso88591|iso-8859-1)$' || true)"
[ -n "$latin1" ] || echo "test_install: no ISO-8859-1 locale here; the moved lines are written in the current one"
env ${latin1:+"LC_ALL=$latin1"} bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install8.out" 2>&1 ||
  { echo "test_install: install with non-UTF-8 input failed" >&2; cat "$T/install8.out" >&2; exit 1; }
for line in 'caf\xe9 rules' 'a\fb rule' 'x\xe2\x80\xa8y'; do
  LC_ALL=C grep -qxF "$(printf "$line")" "$CLAUDE_HOME/CLAUDE.md" ||
    { echo "test_install: a line lost its bytes: $line" >&2; exit 1; }
done
grep -qF "): 'caf? rules', 'a?b rule', 'x?y', 'Use — dashes'." "$T/install8.out" ||
  { echo "test_install: the moved lines were not named" >&2; grep -F CLAUDE.md "$T/install8.out" >&2; exit 1; }
# A fence that is never closed holds only its own line: the kit's lines after
# it are not moved.
{ printf '~~~\n'; cat "$T/rendered.md"; } > "$CLAUDE_HOME/CLAUDE.md"
bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install9.out" 2>&1
[ "$(sed -n '/^## Local$/,$p' "$CLAUDE_HOME/CLAUDE.md")" = $'## Local\n\n~~~' ] ||
  { echo "test_install: an unclosed fence took the kit's lines with it" >&2; exit 1; }

# verify notices a hook that is present but cannot start (CRLF checkout).
G="$CLAUDE_HOME/hooks/bash-guard.py"
sed $'s/$/\r/' "$G" > "$T/crlf" && cat "$T/crlf" > "$G"
if CLAUDE_HOME="$CLAUDE_HOME" bash "$REPO_ROOT/scripts/verify.sh" >/dev/null 2>&1; then
  echo "test_install: verify passed with a CRLF hook" >&2; exit 1
fi
# The session-start check names /kit once a hook is broken.
if ! echo '{}' | PIPELINEKIT_STATE_DIR="$T/broken" "$CLAUDE_HOME/hooks/session-check.py" | grep -q 'Run /kit for the report'; then
  if grep -qF 'session-check.timeout' "$T/broken/events.jsonl" 2>/dev/null; then
    echo "test_install: session-check.py timed out checking the broken hook" >&2
  else
    echo "test_install: expected session-check.py to say 'Run /kit for the report' for the broken hook" >&2
  fi
  exit 1
fi

# rules_name <CLAUDE_HOME> <the home as a rule names it> [HOME]: the kit's path
# rules in that home's settings.json name the home, none names ~/.claude/, and
# the self-check finds every kit rule in place.
rules_name() {
  python3 "$REPO_ROOT/tests/kit_rules.py" "$1" "$REPO_ROOT/claude/config/settings.template.json" "$2"
  local report
  report="$(HOME="${3:-$HOME}" CLAUDE_HOME="$1" python3 "$1/skills/kit/check.py" --no-remote --verbose || true)"
  if grep -qE 'kit (deny|ask) rules? missing' <<<"$report"; then
    echo "test_install: the self-check misses kit rules in $1" >&2; grep -E 'rules? missing' <<<"$report" >&2; exit 1
  fi
  grep -qE 'settings.json: [0-9]+ kit ask rules$' <<<"$report" ||
    { echo "test_install: no kit ask rules counted in $1" >&2; exit 1; }
}

# Another CLAUDE_HOME: the judge-loop and ship skills name the helper by that
# home's path, and the self-check sees the rewritten files as the installed ones.
KH="$HOME/kit-home"
CLAUDE_HOME="$KH" PIPELINEKIT_GIT_HOOKS=0 bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/kit-home.out" 2>&1
grep -qxF "allowed-tools: Bash(python3 $KH/skills/judge-loop/loop.py *), Bash(python3 $KH/skills/ship/ship_stack.py update *)" "$KH/skills/judge-loop/SKILL.md"
if grep -qF '.claude/skills/judge-loop' "$KH/skills/judge-loop/SKILL.md"; then
  echo "test_install: the skill still names the default home" >&2; exit 1
fi
grep -qF "Bash(python3 $KH/skills/judge-loop/loop.py status *), Bash(python3 $KH/skills/judge-loop/loop.py skip *)" "$KH/skills/ship/SKILL.md" ||
  { echo "test_install: the ship skill does not name loop.py in this home" >&2; exit 1; }
grep -qF "python3 $KH/skills/judge-loop/loop.py <command>" "$KH/skills/ship/SKILL.md" ||
  { echo "test_install: the ship skill's command form names another home" >&2; exit 1; }
if grep -qF '.claude/skills/judge-loop' "$KH/skills/ship/SKILL.md"; then
  echo "test_install: the ship skill still names the default home" >&2; exit 1
fi
report="$(CLAUDE_HOME="$KH" python3 "$KH/skills/kit/check.py" --no-remote --verbose || true)"
grep -qF 'unchanged since install' <<<"$report" ||
  { echo "test_install: no drift report for the other home" >&2; exit 1; }
if grep -qF 'changed since install:' <<<"$report"; then
  echo "test_install: the rewritten skill shows as changed since install" >&2; exit 1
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
  [[ -n "$line" ]] || { echo "test_install: no load command in the $2 skill" >&2; exit 1; }
  (cd "$T" && CLAUDE_HOME="$1" bash -c "${line//'${CLAUDE_SKILL_DIR}'/$1/skills/$2}")
}
for h in "$CLAUDE_HOME" "$KH"; do
  # shellcheck disable=SC2016 # the rules name ${CLAUDE_SKILL_DIR} literally
  grep -qxF 'allowed-tools: Bash(python3 "${CLAUDE_SKILL_DIR}/check.py" *), Bash(python3 "${CLAUDE_SKILL_DIR}/update.py" plan), Bash(python3 "${CLAUDE_SKILL_DIR}/protect.py" plan)' "$h/skills/kit/SKILL.md" ||
    { echo "test_install: the kit skill's rules changed in $h" >&2; exit 1; }
  # shellcheck disable=SC2016
  grep -qF 'allowed-tools: Bash(python3 "${CLAUDE_SKILL_DIR}/ship.py" *), ' "$h/skills/ship/SKILL.md" ||
    { echo "test_install: the ship skill's rule for ship.py changed in $h" >&2; exit 1; }
  out="$(run_preload "$h" kit)"
  grep -q '^Result: ' <<<"$out" ||
    { echo "test_install: the kit skill's first command gave no report in $h" >&2; exit 1; }
  out="$(run_preload "$h" ship)"
  grep -q 'not inside a git repository' <<<"$out" ||
    { echo "test_install: the ship skill's first command did not run ship.py in $h" >&2; exit 1; }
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
    { echo "test_install: the docs-writer skill's rules changed in $h" >&2; exit 1; }
  while IFS= read -r cmd; do
    # shellcheck disable=SC2016
    cmd="${cmd//'${CLAUDE_SKILL_DIR}'/$h/skills/docs-writer}"
    cmd="${cmd//<page>/guide}"
    cmd="${cmd//\/path\/to\/repo/$DW}"
    rc=0
    out="$(cd "$DW" && bash -c "$cmd" 2>&1)" || rc=$?
    if [[ $rc -ne 0 ]] && ! { [[ $cmd == *"/render.py"* && $rc -eq 2 ]] && grep -qF 'pip install markdown' <<<"$out"; }; then
      echo "test_install: a docs-writer command failed in $h: $cmd" >&2
      echo "$out" >&2
      exit 1
    fi
    n=$((n + 1))
  done < <(sed -n 's/^ *\(python3 "${CLAUDE_SKILL_DIR}\/.*\)$/\1/p' "$h/skills/docs-writer/SKILL.md")
  [[ $n -ge 6 ]] ||
    { echo "test_install: the docs-writer skill gives $n helper commands in $h" >&2; exit 1; }
}
for h in "$CLAUDE_HOME" "$KH"; do
  dw_commands "$h"
done

# A home the skills' Bash command patterns cannot hold (a space), or a
# relative one: refused with one line before anything is created.
for h in "$HOME/kit home" rel-home; do
  if (cd "$T" && CLAUDE_HOME="$h" bash "$REPO_ROOT/scripts/install.sh" --no-serena) >"$T/odd.out" 2>&1 ||
    [ "$(grep -c 'nothing was changed' "$T/odd.out")" -ne 1 ] || [ -e "$h" ] || [ -e "$T/$h" ]; then
    echo "test_install: the home '$h' was not refused" >&2; cat "$T/odd.out" >&2; exit 1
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
  { echo "test_install: the install or verify failed in a HOME with a space" >&2; cat "$T/space.out" >&2; exit 1; }
# The kit and ship skills' first commands quote their folder, so they run the
# installed helper in this home too.
(
  export HOME="$SU"
  grep -q '^Result: ' <<<"$(run_preload "$SU/.claude" kit)" ||
    { echo "test_install: the kit skill's first command gave no report in a HOME with a space" >&2; exit 1; }
  grep -q 'not inside a git repository' <<<"$(run_preload "$SU/.claude" ship)" ||
    { echo "test_install: the ship skill's first command did not run ship.py in a HOME with a space" >&2; exit 1; }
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
  { echo "test_install: the install into a home outside HOME failed" >&2; cat "$T/outside.out" >&2; exit 1; }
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
  { echo "test_install: the replaced ~/.claude rule is not named" >&2; exit 1; }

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
    { echo "test_install: the install without USER ($1) failed" >&2; cat "$T/$1.out" >&2; exit 1; }
  env -u USER -u LOGNAME HOME="$NU" CLAUDE_HOME="$NU/.claude" \
    python3 "$NU/.claude/skills/kit/check.py" --no-remote >"$T/$1-check.out" 2>&1 &&
    ! grep -qE '\[(warn|fail)\]' "$T/$1-check.out" ||
    { echo "test_install: the self-check after the install without USER ($1) failed" >&2; cat "$T/$1-check.out" >&2; exit 1; }
}
no_user no-user
grep -qxF "Identity: $(id -un) <>." "$T/no-user/.claude/CLAUDE.md" ||
  { echo "test_install: CLAUDE.md does not name the login name" >&2; grep Identity "$T/no-user/.claude/CLAUDE.md" >&2; exit 1; }
if grep -qF 'no name for CLAUDE.md' "$T/no-user.out"; then
  echo "test_install: a missing-name warning with a login name" >&2; exit 1
fi
mkdir "$T/noid"
printf '#!/bin/sh\necho "id: cannot find name for user ID 4242" >&2\nexit 1\n' >"$T/noid/id"
chmod +x "$T/noid/id"
no_user no-login "$T/noid:$PATH"
grep -qF '[install][warn] no name for CLAUDE.md' "$T/no-login.out" ||
  { echo "test_install: no warning for a missing name" >&2; cat "$T/no-login.out" >&2; exit 1; }
if grep -qF 'cannot find name' "$T/no-login.out"; then
  echo "test_install: the raw id error was shown" >&2; exit 1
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
  { echo "test_install: the install from an all-executable checkout failed" >&2; cat "$T/allx.out" >&2; exit 1; }
if [ "$(exec_files "$AX/home/.claude")" != "$(kit_scripts)" ]; then
  echo "test_install: an all-executable checkout installed other executables" >&2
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
  { echo "test_install: a failed verification exited $rc or left no closing line" >&2; cat "$T/allx-fail.out" >&2; exit 1; }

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
    { echo "test_install: the $3 home names its agent backup as '$kept'" >&2; exit 1; }
}
own_agent "$HOME/kit-slash/" "$HOME/kit-slash" "trailing slash"

# The rewrite follows the copy at once: an install that stops later (here on a
# settings.json that is not JSON) leaves a skill that already names its home.
KB="$HOME/kit-broken"
mkdir -p "$KB" && printf '{' >"$KB/settings.json"
if CLAUDE_HOME="$KB" PIPELINEKIT_GIT_HOOKS=0 bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/kit-broken.out" 2>&1; then
  echo "test_install: an install over a broken settings.json passed" >&2; exit 1
fi
grep -qxF "allowed-tools: Bash(python3 $KB/skills/judge-loop/loop.py *), Bash(python3 $KB/skills/ship/ship_stack.py update *)" "$KB/skills/judge-loop/SKILL.md" ||
  { echo "test_install: the stopped install left the skill naming ~/.claude" >&2; exit 1; }
grep -qF "Bash(python3 $KB/skills/judge-loop/loop.py status *), Bash(python3 $KB/skills/judge-loop/loop.py skip *)" "$KB/skills/ship/SKILL.md" ||
  { echo "test_install: the stopped install left the ship skill naming ~/.claude" >&2; exit 1; }

echo "test_install: PASS"
