#!/usr/bin/env bash
# Install into a throwaway HOME and check the result. Run twice for idempotence.
# Needs the repo's git history (old kit files are seeded from it).
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
T="$(mktemp -d)"
# A case that stops while a folder is read-only still leaves nothing behind.
trap 'chmod -R u+w "$T" 2>/dev/null; rm -rf "$T"' EXIT
export HOME="$T" CLAUDE_HOME="$T/.claude" USER_NAME="Test User" USER_EMAIL="test@example.com"
# Keep git's global config inside $T no matter what the caller's env says.
export GIT_CONFIG_GLOBAL="$T/.gitconfig" XDG_CONFIG_HOME="$T/.config" GIT_CONFIG_NOSYSTEM=1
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
for f in skills/commit-conventions/SKILL.md skills/expo/SKILL.md hooks/block-push-main.sh \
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

# Pre-existing settings: stale and old-kit hooks, a user hook, user rules, an unrelated key.
H="$CLAUDE_HOME/hooks"
cat > "$CLAUDE_HOME/settings.json" <<JSON
{"model": "x", "includeCoAuthoredBy": false,
 "env": {"FOO": "1"},
 "permissions": {"allow": ["Bash(ls *)"], "deny": ["Read(secret.txt)"]},
 "hooks": {"Stop": [{"matcher": "*", "hooks": [{"type": "command", "command": "$H/gone.sh"}]}],
           "PreToolUse": [{"matcher": "Bash", "hooks": [
              {"type": "command", "command": "$H/block-push-main.sh"},
              {"type": "command", "command": "$H/env-scrub.py"},
              {"type": "command", "command": "echo my-hook"}]}]}}
JSON

# A native Windows shell (Git Bash, MSYS, Cygwin) is refused before anything is written.
mkdir "$T/fakebin"
printf '#!/bin/sh\necho MINGW64_NT-10.0-26200\n' > "$T/fakebin/uname"
chmod +x "$T/fakebin/uname"
if PATH="$T/fakebin:$PATH" CLAUDE_HOME="$T/win" bash "$REPO_ROOT/scripts/install.sh" --no-serena >/dev/null 2>&1; then
  echo "test_install: installer ran under a Windows uname" >&2; exit 1
fi
test ! -e "$T/win"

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

python3 - "$CLAUDE_HOME/settings.json" "$REPO_ROOT/claude/config/settings.template.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
t = json.load(open(sys.argv[2]))
assert d["model"] == "x", "unrelated key lost"
assert d["attribution"] == {"commit": "", "pr": "", "sessionUrl": False}
assert "includeCoAuthoredBy" not in d
assert d["env"] == {"FOO": "1"}
p = d["permissions"]
assert p["allow"] == ["Bash(ls *)"], "user allow rules changed"
assert p["deny"] == ["Read(secret.txt)"] + t["permissions"]["deny"], "deny merge wrong"
assert "mcp__serena__serena_repl" in p["deny"], "serena_repl not denied"
# The default home: the path rules are the template's own, ~/.claude/... as written.
assert p["ask"] == t["permissions"]["ask"]
assert "Stop" not in d["hooks"], "stale hook not pruned"
hs = [h for g in d["hooks"]["PreToolUse"] for h in g["hooks"]]
cmds = [h["command"] for h in hs]
keys = [json.dumps(h, sort_keys=True) for h in hs]
assert len(keys) == len(set(keys)), "duplicate hooks after re-run"
assert sum(c.endswith("/bash-guard.py") for c in cmds) == 13
assert "echo my-hook" in cmds, "user hook lost"
assert not any(c.endswith(("block-push-main.sh", "env-scrub.py")) for c in cmds), "old kit hook kept"
assert "${CLAUDE_HOME}" not in json.dumps(d)
(start,) = d["hooks"]["SessionStart"]
assert start["matcher"] == "startup|resume"
assert len(start["hooks"]) == 1, "session check wired twice"
assert start["hooks"][0]["command"].endswith("/hooks/session-check.py")
PY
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
[ -z "$(echo '{}' | "$CLAUDE_HOME/hooks/session-check.py")" ]
# On resume only Claude gets a reminder.
echo '{"source":"resume"}' | "$CLAUDE_HOME/hooks/session-check.py" | python3 -c '
import json, sys
out = json.load(sys.stdin)
assert out["hookSpecificOutput"]["additionalContext"] and "systemMessage" not in out
'
# The checker's modules are installed, and running it leaves no cache file there.
for f in check_base.py check_core.py; do test -f "$CLAUDE_HOME/skills/kit/$f"; done
test -f "$CLAUDE_HOME/hooks/filesize.py"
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

# A switch line in the user-level CLAUDE.md is lost on a reinstall: the installer
# names it, in the kit's spelling, and the backup that holds it.
printf '# mine\n\n- judge rounds: 3\n' > "$CLAUDE_HOME/CLAUDE.md"
bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install4.out" 2>&1
grep -E "^\[install\]\[warn\] your CLAUDE.md had the line 'Judge rounds:'; it is in .*/CLAUDE.md.bak-[0-9]{8}-[0-9]{6}: add it again, or put it in the project's CLAUDE.md$" \
  "$T/install4.out" >/dev/null ||
  { echo "test_install: no warning for the replaced switch line" >&2; exit 1; }
if grep -qF 'had the line' "$T/install2.out"; then
  echo "test_install: a switch-line warning without a switch line" >&2; exit 1
fi
[ "$(grep -c 'had the line' "$T/install4.out")" -eq 1 ] ||
  { echo "test_install: more than one warning for one switch line" >&2; exit 1; }
printf '# mine\n\nMerges: ask first\n' > "$CLAUDE_HOME/CLAUDE.md"
bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install4m.out" 2>&1
grep -qF "had the line 'Merges:'" "$T/install4m.out" ||
  { echo "test_install: no warning for a replaced Merges: line" >&2; exit 1; }
# A replaced CLAUDE.md with "judges:" in the middle of a sentence: no warning.
printf '# mine\n\nAsk the judges: see below.\n' > "$CLAUDE_HOME/CLAUDE.md"
bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install5.out" 2>&1
grep -qF 'backed up CLAUDE.md' "$T/install5.out"
if grep -qF 'had the line' "$T/install5.out"; then
  echo "test_install: a switch-line warning for judges: mid-sentence" >&2; exit 1
fi
# The other keys: the first behind a byte order mark, the second numbered.
printf '\xef\xbb\xbfJudge loop: off\n\n1. Judges: tests\n- Stacks: off\n' > "$CLAUDE_HOME/CLAUDE.md"
bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install6.out" 2>&1
for key in 'Judge loop:' 'Judges:' 'Stacks:'; do
  grep -qF "had the line '$key'" "$T/install6.out" ||
    { echo "test_install: no warning for the line '$key'" >&2; exit 1; }
done
[ "$(grep -c 'had the line' "$T/install6.out")" -eq 3 ] ||
  { echo "test_install: a warning for a key the file did not hold" >&2; exit 1; }
# The tier keys, which the loop also reads at user level.
printf 'Second family: codex\n- high risk: claude/hooks/\n' > "$CLAUDE_HOME/CLAUDE.md"
bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install7.out" 2>&1
for key in 'Second family:' 'High risk:'; do
  grep -qF "had the line '$key'" "$T/install7.out" ||
    { echo "test_install: no warning for the line '$key'" >&2; exit 1; }
done
[ "$(grep -c 'had the line' "$T/install7.out")" -eq 2 ] ||
  { echo "test_install: a warning for a key the file did not hold" >&2; exit 1; }
# The final-round panel key.
printf 'Final round: full\n' > "$CLAUDE_HOME/CLAUDE.md"
bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install8.out" 2>&1
grep -E "had the line 'Final round:'; it is in .*/CLAUDE.md.bak-[0-9]{8}-[0-9]{6}:" \
  "$T/install8.out" >/dev/null ||
  { echo "test_install: no warning for the line 'Final round:'" >&2; exit 1; }
[ "$(grep -c 'had the line' "$T/install8.out")" -eq 1 ] ||
  { echo "test_install: more than one warning for one switch line" >&2; exit 1; }

# verify notices a hook that is present but cannot start (CRLF checkout).
G="$CLAUDE_HOME/hooks/bash-guard.py"
sed $'s/$/\r/' "$G" > "$T/crlf" && cat "$T/crlf" > "$G"
if CLAUDE_HOME="$CLAUDE_HOME" bash "$REPO_ROOT/scripts/verify.sh" >/dev/null 2>&1; then
  echo "test_install: verify passed with a CRLF hook" >&2; exit 1
fi
# The session-start check names /kit once a hook is broken.
echo '{}' | "$CLAUDE_HOME/hooks/session-check.py" | grep -q 'Run /kit for the report'

# rules_name <CLAUDE_HOME> <the home as a rule names it> [HOME]: the kit's path
# rules in that home's settings.json name the home, none names ~/.claude/, and
# the self-check finds every kit rule in place.
rules_name() {
  python3 - "$1/settings.json" "$REPO_ROOT/claude/config/settings.template.json" "$2" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
t = json.load(open(sys.argv[2], encoding="utf-8"))
moved = 0
for kind in ("deny", "ask"):
    want = [r.replace("~/.claude/", sys.argv[3] + "/") for r in t["permissions"][kind]]
    moved += sum(r != w for r, w in zip(t["permissions"][kind], want))
    have = d["permissions"][kind]
    assert have[len(have) - len(want):] == want, (kind, have, want)
    assert not [r for r in have if "~/.claude/" in r], (kind, have)
assert moved >= 5, f"only {moved} rules name the home"
assert "mcp__serena__serena_repl" in d["permissions"]["deny"]
PY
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
grep -qxF "allowed-tools: Bash(python3 $KH/skills/judge-loop/loop.py *)" "$KH/skills/judge-loop/SKILL.md"
if grep -qF '.claude/skills/judge-loop' "$KH/skills/judge-loop/SKILL.md"; then
  echo "test_install: the skill still names the default home" >&2; exit 1
fi
grep -qF "Bash(python3 $KH/skills/judge-loop/loop.py status*), Bash(python3 $KH/skills/judge-loop/loop.py skip *)" "$KH/skills/ship/SKILL.md" ||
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

# A home the skills' Bash command patterns cannot hold (a space), or a relative one: a
# warning, and the installed skill is the kit's own, naming ~/.claude.
# The relative home does not pass verify (no hook starts from a relative
# path), so the install is checked to run to its end; its exit code is in
# ODD_RC.
odd_home() { # odd_home <CLAUDE_HOME> <its absolute path> <case>
  ODD_RC=0
  (cd "$T" && CLAUDE_HOME="$1" PIPELINEKIT_GIT_HOOKS=0 bash "$REPO_ROOT/scripts/install.sh" --no-serena) >"$T/$3.out" 2>&1 || ODD_RC=$?
  grep -qF "[install] manifest: $1/pipelinekit/manifest.json" "$T/$3.out" ||
    { echo "test_install: the install into the $3 home stopped early" >&2; exit 1; }
  grep -qF '[install][warn] judge-loop: CLAUDE_HOME is not an absolute path that a Bash command pattern in the skills can hold' "$T/$3.out" ||
    { echo "test_install: no warning for the $3 home" >&2; exit 1; }
  cmp -s "$REPO_ROOT/claude/skills/judge-loop/SKILL.md" "$2/skills/judge-loop/SKILL.md" ||
    { echo "test_install: the skill was rewritten for the $3 home" >&2; exit 1; }
  cmp -s "$REPO_ROOT/claude/skills/ship/SKILL.md" "$2/skills/ship/SKILL.md" ||
    { echo "test_install: the ship skill was rewritten for the $3 home" >&2; exit 1; }
}
SH="$HOME/kit home"
odd_home "$SH" "$SH" space
# The home with a space installs (its last step is verify), installs again
# without doubling a hook, and every hook it wires starts from its path.
[ "$ODD_RC" -eq 0 ] || { echo "test_install: the install into a home with a space exited $ODD_RC" >&2; cat "$T/space.out" >&2; exit 1; }
CLAUDE_HOME="$SH" PIPELINEKIT_GIT_HOOKS=0 bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/space2.out" 2>&1 ||
  { echo "test_install: a second install into a home with a space failed" >&2; cat "$T/space2.out" >&2; exit 1; }
CLAUDE_HOME="$SH" bash "$REPO_ROOT/scripts/verify.sh" >"$T/space-verify.out" 2>&1 ||
  { echo "test_install: verify failed for a home with a space" >&2; cat "$T/space-verify.out" >&2; exit 1; }
# The self-check the installed kit runs, as /kit does, finds every hook: it
# reads a command whole rather than up to the space.
CLAUDE_HOME="$SH" python3 "$SH/skills/kit/check.py" --no-remote >"$T/space-check.out" 2>&1 &&
  ! grep -qF 'hook command not found' "$T/space-check.out" ||
  { echo "test_install: the installed self-check fails for a home with a space" >&2; cat "$T/space-check.out" >&2; exit 1; }
python3 - "$SH" "$REPO_ROOT/claude/config/settings.template.json" <<'PY'
import json, os, subprocess, sys
home, tmpl = sys.argv[1:]
d = json.load(open(f"{home}/settings.json"))
t = json.load(open(tmpl))
hs = [h for gs in d["hooks"].values() for g in gs for h in g["hooks"]]
want = sum(len(g["hooks"]) for gs in t["hooks"].values() for g in gs)
assert len(hs) == want, f"{len(hs)} hook entries, the template has {want}"
for h in hs:
    # "args" makes Claude Code spawn the command itself, without a shell.
    assert "args" in h and h["command"].startswith(f"{home}/hooks/"), h["command"]
    assert os.access(h["command"], os.X_OK), h["command"]
(start,) = [h for g in d["hooks"]["SessionStart"] for h in g["hooks"]]
# Run as Claude Code would for this home: no problem to report.
env = dict(os.environ, CLAUDE_HOME=home)
p = subprocess.run([start["command"], *start["args"]], input="{}", capture_output=True, text=True, env=env)
assert p.returncode == 0 and p.stdout == "", (p.returncode, p.stdout, p.stderr)
PY
# Its path rules name it, space and all.
rules_name "$SH" \~/kit\ home
odd_home rel-home "$T/rel-home" relative
# A failed verification (the relative home) fails the install; the agents
# were copied all the same, and the closing line still says how to load them.
grep -qxF "Verification FAILED" "$T/relative.out" ||
  { echo "test_install: the relative home passed verify" >&2; exit 1; }
[ "$ODD_RC" -ne 0 ] || { echo "test_install: a failed verification exited 0 in the relative home" >&2; exit 1; }
[ "$(tail -n 1 "$T/relative.out")" = \
  "[install] start a new session to load the agents (kit-planner, kit-builder, kit-judge, kit-strong-judge, kit-sweeper)" ] ||
  { echo "test_install: no closing line after a failed verification in the relative home" >&2; exit 1; }

# A home outside HOME, with a space: its path rules name it from the root (//).
# Rules an earlier install wrote for ~/.claude/ (its manifest lists them) go;
# the user's own stay.
OU="$T/oh-user" OH="$T/oh home"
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
grep -qxF "[install]   replaced: Edit(~/.claude/settings.json) -> Edit(/$OH/settings.json) (the kit's rules name this CLAUDE_HOME)" "$T/outside.out" ||
  { echo "test_install: the replaced ~/.claude rule is not named" >&2; exit 1; }

# No USER and no global git identity, as in containers and cron jobs: the
# install runs to its end, CLAUDE.md names the login name, and the self-check
# is healthy. Without a login name either (a uid with no passwd entry), it
# still finishes and says the name is missing.
no_user() { # no_user <case> [PATH]: install into $T/<case> with no USER or identity
  NU="$T/$1"
  mkdir -p "$NU"
  env -u USER -u LOGNAME -u USER_NAME -u USER_EMAIL PATH="${2:-$PATH}" HOME="$NU" CLAUDE_HOME="$NU/.claude" \
    GIT_CONFIG_GLOBAL="$NU/.gitconfig" XDG_CONFIG_HOME="$NU/.config" PIPELINEKIT_STATE_DIR="$NU/state" \
    PIPELINEKIT_GIT_HOOKS=0 bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/$1.out" 2>&1 ||
    { echo "test_install: the install without USER ($1) failed" >&2; cat "$T/$1.out" >&2; exit 1; }
  env -u USER -u LOGNAME HOME="$NU" CLAUDE_HOME="$NU/.claude" \
    python3 "$NU/.claude/skills/kit/check.py" --no-remote >"$T/$1-check.out" 2>&1 ||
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

# Your own agent file in a home given with a trailing slash, or as a relative
# path: it is kept under an absolute backup path with no doubled slash.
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
own_agent rel-own "$T/rel-own" "relative own"

# The rewrite follows the copy at once: an install that stops later (here on a
# settings.json that is not JSON) leaves a skill that already names its home.
KB="$HOME/kit-broken"
mkdir -p "$KB" && printf '{' >"$KB/settings.json"
if CLAUDE_HOME="$KB" PIPELINEKIT_GIT_HOOKS=0 bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/kit-broken.out" 2>&1; then
  echo "test_install: an install over a broken settings.json passed" >&2; exit 1
fi
grep -qxF "allowed-tools: Bash(python3 $KB/skills/judge-loop/loop.py *)" "$KB/skills/judge-loop/SKILL.md" ||
  { echo "test_install: the stopped install left the skill naming ~/.claude" >&2; exit 1; }
grep -qF "Bash(python3 $KB/skills/judge-loop/loop.py status*), Bash(python3 $KB/skills/judge-loop/loop.py skip *)" "$KB/skills/ship/SKILL.md" ||
  { echo "test_install: the stopped install left the ship skill naming ~/.claude" >&2; exit 1; }

# frontend-design: a folder of that name that the kit did not install. Each case
# runs in its own throwaway home below $T.
KIT_FD="$REPO_ROOT/claude/skills/frontend-design"
fd_home() { # fd_home <case>: a fresh home in $FH
  FH="$T/fd-$1"
  mkdir -p "$FH/.claude/skills"
}
fd_install() { # output in $FH/out
  HOME="$FH" CLAUDE_HOME="$FH/.claude" GIT_CONFIG_GLOBAL="$FH/.gitconfig" \
    XDG_CONFIG_HOME="$FH/.config" PIPELINEKIT_STATE_DIR="$FH/state" PIPELINEKIT_GIT_HOOKS=0 \
    bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$FH/out" 2>&1
}
fd_backups() {
  local d="$FH/.claude/pipelinekit/backup"
  if [[ -d "$d" ]]; then find "$d" -mindepth 1 -maxdepth 1 | wc -l; else echo 0; fi
}
fd_is_kit() { diff -r "$KIT_FD" "$FH/.claude/skills/frontend-design" >/dev/null; }

# (a) A hand-made skill before the first install: moved to a backup once.
fd_home a
mkdir "$FH/.claude/skills/frontend-design"
echo "my own design notes" >"$FH/.claude/skills/frontend-design/SKILL.md"
fd_install
fd_is_kit
[ "$(fd_backups)" -eq 1 ]
B=("$FH"/.claude/pipelinekit/backup/*)
# The stamp of every backup of one install: local time, as in CLAUDE.md.bak-<stamp>.
[[ "${B[0]##*/}" =~ ^skills-frontend-design-[0-9]{8}-[0-9]{6}$ ]] ||
  { echo "test_install: unexpected backup name ${B[0]##*/}" >&2; exit 1; }
grep -qx "my own design notes" "${B[0]}/SKILL.md"
grep -qxF "[install] kept your own frontend-design skill in ${B[0]}" "$FH/out"
fd_install
[ "$(fd_backups)" -eq 1 ]
if grep -qF 'kept your own' "$FH/out"; then
  echo "test_install: a second install backed up the kit's own copy" >&2; exit 1
fi

# (b) The kit's own copy, edited after the install: replaced, no backup.
fd_home b
fd_install
echo "my edit" >>"$FH/.claude/skills/frontend-design/SKILL.md"
fd_install
[ "$(fd_backups)" -eq 0 ]
fd_is_kit

# (c) A byte-identical copy and no manifest: replaced, no backup.
fd_home c
cp -R "$KIT_FD" "$FH/.claude/skills/frontend-design"
fd_install
[ "$(fd_backups)" -eq 0 ]
fd_is_kit

# (d) A link to a folder outside the home: only the link goes.
fd_home d
mkdir "$T/fd-outside"
echo "theirs" >"$T/fd-outside/SKILL.md"
ln -s "$T/fd-outside" "$FH/.claude/skills/frontend-design"
fd_install
test ! -L "$FH/.claude/skills/frontend-design"
fd_is_kit
[ "$(ls -A "$T/fd-outside")" = "SKILL.md" ]
[ "$(cat "$T/fd-outside/SKILL.md")" = "theirs" ]
[ "$(fd_backups)" -eq 0 ]
grep -qxF "[install] removed the link skills/frontend-design -> $T/fd-outside" "$FH/out"

# (e) A hand-made folder and a manifest that is not JSON: backed up, install ends well.
fd_home e
mkdir -p "$FH/.claude/skills/frontend-design" "$FH/.claude/pipelinekit"
echo "mine" >"$FH/.claude/skills/frontend-design/SKILL.md"
echo "{not json" >"$FH/.claude/pipelinekit/manifest.json"
fd_install || { echo "test_install: install failed with a damaged manifest" >&2; cat "$FH/out" >&2; exit 1; }
[ "$(fd_backups)" -eq 1 ]
B=("$FH"/.claude/pipelinekit/backup/*)
grep -qx "mine" "${B[0]}/SKILL.md"
fd_is_kit

# (f) A hand-made folder and a manifest whose skills entry is not a list: backed up.
fd_home f
mkdir -p "$FH/.claude/skills/frontend-design" "$FH/.claude/pipelinekit"
echo "mine as well" >"$FH/.claude/skills/frontend-design/SKILL.md"
echo '{"skills": "frontend-design"}' >"$FH/.claude/pipelinekit/manifest.json"
fd_install || { echo "test_install: install failed with a misshapen manifest" >&2; cat "$FH/out" >&2; exit 1; }
[ "$(fd_backups)" -eq 1 ]
B=("$FH"/.claude/pipelinekit/backup/*)
grep -qx "mine as well" "${B[0]}/SKILL.md"
fd_is_kit

# (g) A file of that name: moved to a backup, also once the manifest lists the skill.
fd_home g
echo "a file, not a skill" >"$FH/.claude/skills/frontend-design"
fd_install || { echo "test_install: install failed with a file in place of the skill" >&2; cat "$FH/out" >&2; exit 1; }
[ "$(fd_backups)" -eq 1 ]
B=("$FH"/.claude/pipelinekit/backup/*)
test -f "${B[0]}"
grep -qx "a file, not a skill" "${B[0]}"
grep -qxF "[install] kept your own frontend-design skill in ${B[0]}" "$FH/out"
test -d "$FH/.claude/skills/frontend-design"
fd_is_kit
python3 - "$FH/.claude/pipelinekit/manifest.json" <<'PY'
import json, sys
assert "frontend-design" in json.load(open(sys.argv[1]))["skills"], "manifest misses the skill"
PY
rm -rf "$FH/.claude/pipelinekit/backup" "$FH/.claude/skills/frontend-design"
echo "a second file" >"$FH/.claude/skills/frontend-design"
fd_install
[ "$(fd_backups)" -eq 1 ]
B=("$FH"/.claude/pipelinekit/backup/*)
grep -qx "a second file" "${B[0]}"
fd_is_kit
# nothing_copied: a stopped install copied no kit file and created no folder of
# the kit's, and left no empty backup folder behind.
nothing_copied() {
  local p
  for p in hooks git-hooks config skills/kit agents/kit-planner.md pipelinekit/manifest.json; do
    if [ -e "$FH/.claude/$p" ]; then
      echo "test_install: a stopped install left $p" >&2; exit 1
    fi
  done
  if [ -d "$FH/.claude/pipelinekit/backup" ] && [ -z "$(ls -A "$FH/.claude/pipelinekit/backup")" ]; then
    echo "test_install: a stopped install left an empty backup folder" >&2; exit 1
  fi
}
# (h), (i): the own folder cannot be moved. The installer stops with one line of
# its own, without mkdir's or mv's text, and leaves the folder as it was.
fd_cannot_move() { # fd_cannot_move <tool whose text must not show>
  local own="$FH/.claude/skills/frontend-design" rc=0
  HOME="$FH" CLAUDE_HOME="$FH/.claude" GIT_CONFIG_GLOBAL="$FH/.gitconfig" \
    XDG_CONFIG_HOME="$FH/.config" PIPELINEKIT_STATE_DIR="$FH/state" PIPELINEKIT_GIT_HOOKS=0 \
    bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$FH/out" 2>"$FH/err" || rc=$?
  if [ "$rc" -eq 0 ]; then
    echo "test_install: install went on with an own folder it could not move" >&2; exit 1
  fi
  if ! grep -qxF "[install][error] could not move your own skills/frontend-design to $FH/.claude/pipelinekit/backup. It is untouched and nothing of the kit was copied. Move or rename it yourself, then run the installer again." "$FH/err"; then
    echo "test_install: no line saying the own folder could not be moved" >&2; cat "$FH/err" >&2; exit 1
  fi
  if grep -qF "$1:" "$FH/err"; then
    echo "test_install: the raw $1 error was shown" >&2; cat "$FH/err" >&2; exit 1
  fi
  if [ "$(ls -A "$own")" != "SKILL.md" ] || [ "$(cat "$own/SKILL.md")" != "my own, kept" ]; then
    echo "test_install: the own folder changed" >&2; exit 1
  fi
  nothing_copied
}

# (h) The own folder and skills/ are read-only. Root is not stopped by the mode.
if [ "$(id -u)" -ne 0 ]; then
  fd_home h
  mkdir "$FH/.claude/skills/frontend-design"
  echo "my own, kept" >"$FH/.claude/skills/frontend-design/SKILL.md"
  chmod 555 "$FH/.claude/skills/frontend-design" "$FH/.claude/skills"
  fd_cannot_move mv
  chmod 755 "$FH/.claude/skills/frontend-design" "$FH/.claude/skills"
fi

# (i) A file where the backup folder goes.
fd_home i
mkdir -p "$FH/.claude/skills/frontend-design" "$FH/.claude/pipelinekit"
echo "my own, kept" >"$FH/.claude/skills/frontend-design/SKILL.md"
echo "not a folder" >"$FH/.claude/pipelinekit/backup"
fd_cannot_move mkdir
test -f "$FH/.claude/pipelinekit/backup"

# (j) A manifest holding only "{" and a user's own kit-judge.md: the manifest
# lists nothing, so the file is backed up, and the install ends well.
fd_home j
mkdir -p "$FH/.claude/agents" "$FH/.claude/pipelinekit"
echo "{" >"$FH/.claude/pipelinekit/manifest.json"
echo "my own judge" >"$FH/.claude/agents/kit-judge.md"
fd_install || { echo "test_install: install failed with a broken manifest" >&2; cat "$FH/out" >&2; exit 1; }
[ "$(fd_backups)" -eq 1 ]
B=("$FH"/.claude/pipelinekit/backup/agents-kit-judge.md-*)
[ "$(cat "${B[0]}")" = "my own judge" ]
cmp "$REPO_ROOT/claude/agents/kit-judge.md" "$FH/.claude/agents/kit-judge.md"
python3 -c 'import json, sys; json.load(open(sys.argv[1]))' "$FH/.claude/pipelinekit/manifest.json"

# (k) A byte-identical copy of the kit's kit-judge.md and no manifest, (l) the
# same with a manifest holding only "{": the kit's own file, so no backup.
for c in k l; do
  fd_home "$c"
  mkdir -p "$FH/.claude/agents"
  cp "$REPO_ROOT/claude/agents/kit-judge.md" "$FH/.claude/agents/kit-judge.md"
  if [ "$c" = l ]; then
    mkdir -p "$FH/.claude/pipelinekit"
    echo "{" >"$FH/.claude/pipelinekit/manifest.json"
  fi
  fd_install || { echo "test_install: install failed with the kit's own kit-judge.md ($c)" >&2; cat "$FH/out" >&2; exit 1; }
  [ "$(fd_backups)" -eq 0 ]
  if grep -qF 'kept your own' "$FH/out"; then
    echo "test_install: a copy of the kit's own kit-judge.md was backed up ($c)" >&2; exit 1
  fi
  cmp "$REPO_ROOT/claude/agents/kit-judge.md" "$FH/.claude/agents/kit-judge.md"
done
# Home k again: the manifest lists kit-builder.md, which is now a hard link to a
# file outside the home. The install replaces the link and never writes through it.
FH="$T/fd-k"
echo outside >"$T/hl-outside.md"
rm "$FH/.claude/agents/kit-builder.md"
ln "$T/hl-outside.md" "$FH/.claude/agents/kit-builder.md"
fd_install || { echo "test_install: install failed with a hard-linked agent" >&2; cat "$FH/out" >&2; exit 1; }
if [ "$(cat "$T/hl-outside.md")" != "outside" ]; then
  echo "test_install: the install wrote through a hard link to a file outside" >&2; exit 1
fi
cmp "$REPO_ROOT/claude/agents/kit-builder.md" "$FH/.claude/agents/kit-builder.md"
[ "$(fd_backups)" -eq 0 ]

# (m) A file where the backup folder goes and a user's own kit-judge.md: the
# installer stops with one line of its own and leaves the file as it was.
fd_home m
mkdir -p "$FH/.claude/agents" "$FH/.claude/pipelinekit"
echo "my own judge, kept" >"$FH/.claude/agents/kit-judge.md"
echo "not a folder" >"$FH/.claude/pipelinekit/backup"
rc=0
HOME="$FH" CLAUDE_HOME="$FH/.claude" GIT_CONFIG_GLOBAL="$FH/.gitconfig" \
  XDG_CONFIG_HOME="$FH/.config" PIPELINEKIT_STATE_DIR="$FH/state" PIPELINEKIT_GIT_HOOKS=0 \
  bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$FH/out" 2>"$FH/err" || rc=$?
if [ "$rc" -eq 0 ]; then
  echo "test_install: install went on with an own agent it could not move" >&2; exit 1
fi
if [ "$(cat "$FH/err")" != "[install][error] could not move your own agents/kit-judge.md to $FH/.claude/pipelinekit/backup. It is untouched and nothing of the kit was copied. Move or rename it yourself, then run the installer again." ]; then
  echo "test_install: stderr is not the one line about the own agent" >&2; cat "$FH/err" >&2; exit 1
fi
# The line is true: no hook, skill or other agent of the kit was copied.
if [ -n "$(find "$FH/.claude/hooks" "$FH/.claude/git-hooks" "$FH/.claude/skills" "$FH/.claude/config" -mindepth 1 2>/dev/null)" ] ||
  [ "$(ls -A "$FH/.claude/agents")" != "kit-judge.md" ]; then
  echo "test_install: kit files were copied before the install stopped" >&2; exit 1
fi
if grep -qE '(mkdir|mv):' "$FH/err"; then
  echo "test_install: the raw mkdir or mv error was shown" >&2; cat "$FH/err" >&2; exit 1
fi
[ "$(cat "$FH/.claude/agents/kit-judge.md")" = "my own judge, kept" ]
test -f "$FH/.claude/pipelinekit/backup"
nothing_copied

# (n) A folder named kit-planner.md holding one file: moved to a backup with its
# file, and the kit's file is installed.
fd_home n
mkdir -p "$FH/.claude/agents/kit-planner.md"
echo "inside" >"$FH/.claude/agents/kit-planner.md/note.txt"
fd_install || { echo "test_install: install failed with a folder in place of an agent" >&2; cat "$FH/out" >&2; exit 1; }
[ "$(fd_backups)" -eq 1 ]
B=("$FH"/.claude/pipelinekit/backup/agents-kit-planner.md-*)
test -d "${B[0]}"
[ "$(ls -A "${B[0]}")" = "note.txt" ]
[ "$(cat "${B[0]}/note.txt")" = "inside" ]
test -f "$FH/.claude/agents/kit-planner.md"
cmp "$REPO_ROOT/claude/agents/kit-planner.md" "$FH/.claude/agents/kit-planner.md"
[ "$(grep -c 'kept your own' "$FH/out")" -eq 1 ]
grep -qxF "[install] kept your own kit-planner.md in ${B[0]}" "$FH/out"
python3 - "$FH/.claude/pipelinekit/manifest.json" <<'PY'
import json, sys
assert "agents/kit-planner.md" in json.load(open(sys.argv[1]))["files"], "manifest misses the agent"
PY
# The same folder again, now that the manifest lists the agent: still a backup.
rm -rf "$FH/.claude/pipelinekit/backup" "$FH/.claude/agents/kit-planner.md"
mkdir "$FH/.claude/agents/kit-planner.md"
echo "inside again" >"$FH/.claude/agents/kit-planner.md/note.txt"
fd_install || { echo "test_install: install failed with a folder in place of a listed agent" >&2; cat "$FH/out" >&2; exit 1; }
[ "$(fd_backups)" -eq 1 ]
B=("$FH"/.claude/pipelinekit/backup/agents-kit-planner.md-*)
test -d "${B[0]}"
[ "$(cat "${B[0]}/note.txt")" = "inside again" ]
cmp "$REPO_ROOT/claude/agents/kit-planner.md" "$FH/.claude/agents/kit-planner.md"

# (o) Files of the user's own inside kit skill folders: copied to a backup, one
# folder per skill, before the skill is replaced, and named. The kit's own files
# go without a backup: an edited copy, a file the last install listed, an older
# install's tests/ folder, caches.
fd_home o
fd_install
S="$FH/.claude/skills"
echo "my notes" >"$S/docs-writer/my-notes.md"
echo "my edit" >>"$S/docs-writer/SKILL.md"
mkdir -p "$S/docs-writer/__pycache__" "$S/frontend-design/examples"
echo cache >"$S/docs-writer/__pycache__/render.cpython-312.pyc"
echo "<p>mine</p>" >"$S/frontend-design/examples/a.html"
ln -s ../SKILL.md "$S/frontend-design/examples/link.md"
cp -R "$REPO_ROOT/claude/skills/kit/tests" "$S/kit/tests"
echo "my own case" >"$S/kit/tests/my_case.md"
echo "old helper" >"$S/ship/old_helper.py"
python3 - "$FH/.claude/pipelinekit/manifest.json" <<'PY'
import json, sys
m = json.load(open(sys.argv[1]))
m["files"]["skills/ship/old_helper.py"] = ""  # as if the last install put it there
json.dump(m, open(sys.argv[1], "w"))
PY
fd_install || { echo "test_install: install failed with own files in kit skills" >&2; cat "$FH/out" >&2; exit 1; }
[ "$(fd_backups)" -eq 3 ] ||
  { echo "test_install: expected 3 backups of own skill files" >&2; ls "$FH/.claude/pipelinekit/backup" >&2; exit 1; }
own_files() { (cd "$1" && find . \( -type f -o -type l \) | sort | tr '\n' ' '); }
for want in "docs-writer|./my-notes.md |1 file|my-notes.md" \
            "frontend-design|./examples/a.html ./examples/link.md |2 files|examples/a.html" \
            "kit|./tests/my_case.md |1 file|tests/my_case.md"; do
  IFS='|' read -r s files count first <<<"$want"
  B=("$FH"/.claude/pipelinekit/backup/skills-"$s"-*)
  [[ "${B[0]##*/}" =~ ^skills-$s-[0-9]{8}-[0-9]{6}$ ]] ||
    { echo "test_install: unexpected backup name ${B[0]##*/}" >&2; exit 1; }
  [ "$(own_files "${B[0]}")" = "$files" ] ||
    { echo "test_install: backup of skills/$s holds $(own_files "${B[0]}")" >&2; exit 1; }
  grep -qxF "[install] kept $count of your own from skills/$s in ${B[0]}" "$FH/out" ||
    { echo "test_install: no line naming the backup of skills/$s" >&2; cat "$FH/out" >&2; exit 1; }
  grep -qxF "[install]   $first" "$FH/out"
done
[ "$(cat "$FH"/.claude/pipelinekit/backup/skills-docs-writer-*/my-notes.md)" = "my notes" ]
test -L "$(echo "$FH"/.claude/pipelinekit/backup/skills-frontend-design-*/examples/link.md)"
test ! -e "$S/docs-writer/my-notes.md"
test ! -e "$S/ship/old_helper.py"
test ! -e "$S/kit/tests"
cmp "$REPO_ROOT/claude/skills/docs-writer/SKILL.md" "$S/docs-writer/SKILL.md"
fd_is_kit
fd_install
[ "$(fd_backups)" -eq 3 ]
if grep -qF 'of your own from' "$FH/out"; then
  echo "test_install: a second install backed up kit skill files" >&2; exit 1
fi

# (p) A file in place of a kit skill folder, without a manifest: kept in a
# backup, and the skill is installed.
fd_home p
echo "not a skill" >"$FH/.claude/skills/mobile"
fd_install || { echo "test_install: install failed with a file in place of a skill" >&2; cat "$FH/out" >&2; exit 1; }
B=("$FH"/.claude/pipelinekit/backup/skills-mobile-*)
[ "$(cat "${B[0]}")" = "not a skill" ]
grep -qxF "[install] kept your own file skills/mobile in ${B[0]}" "$FH/out"
cmp "$REPO_ROOT/claude/skills/mobile/SKILL.md" "$FH/.claude/skills/mobile/SKILL.md"

# (q) An own file in a kit skill folder and a file where the backup folder goes:
# the installer stops with one line of its own and leaves the folder as it was.
fd_home q
mkdir -p "$FH/.claude/skills/docs-writer" "$FH/.claude/pipelinekit"
echo "my notes, kept" >"$FH/.claude/skills/docs-writer/my-notes.md"
echo "not a folder" >"$FH/.claude/pipelinekit/backup"
rc=0
HOME="$FH" CLAUDE_HOME="$FH/.claude" GIT_CONFIG_GLOBAL="$FH/.gitconfig" \
  XDG_CONFIG_HOME="$FH/.config" PIPELINEKIT_STATE_DIR="$FH/state" PIPELINEKIT_GIT_HOOKS=0 \
  bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$FH/out" 2>"$FH/err" || rc=$?
if [ "$rc" -eq 0 ]; then
  echo "test_install: install went on with own skill files it could not keep" >&2; exit 1
fi
if [ "$(cat "$FH/err")" != "[install][error] could not copy your own files in skills/docs-writer to $FH/.claude/pipelinekit/backup. They are untouched and nothing of the kit was copied. Move them out of the folder yourself, then run the installer again." ]; then
  echo "test_install: stderr is not the one line about the own skill files" >&2; cat "$FH/err" >&2; exit 1
fi
[ "$(ls -A "$FH/.claude/skills/docs-writer")" = "my-notes.md" ]
[ "$(cat "$FH/.claude/skills/docs-writer/my-notes.md")" = "my notes, kept" ]
test -f "$FH/.claude/pipelinekit/backup"
nothing_copied
# (r) An own frontend-design folder put back after the first install, which
# listed the skill: replaced like the kit's copy. A file the kit ships is
# replaced without a backup; a file of the user's own is kept in one.
fd_home r
fd_install
rm -rf "$FH/.claude/skills/frontend-design"
mkdir "$FH/.claude/skills/frontend-design"
echo "my own, put back" >"$FH/.claude/skills/frontend-design/SKILL.md"
echo "my extra" >"$FH/.claude/skills/frontend-design/extra.md"
fd_install || { echo "test_install: install failed with an own folder put back" >&2; cat "$FH/out" >&2; exit 1; }
fd_is_kit
[ "$(fd_backups)" -eq 1 ]
B=("$FH"/.claude/pipelinekit/backup/skills-frontend-design-*)
[ "$(ls -A "${B[0]}")" = "extra.md" ]
grep -qxF "[install] kept 1 file of your own from skills/frontend-design in ${B[0]}" "$FH/out"

# (s) A stop after an earlier step moved an own folder: the agent cannot be
# moved because agents/ is read-only. The own frontend-design folder
# is in the backup by then; no kit file is copied. Root is not stopped by the mode.
if [ "$(id -u)" -ne 0 ]; then
  fd_home s
  mkdir -p "$FH/.claude/skills/frontend-design" "$FH/.claude/agents" "$FH/.claude/pipelinekit/backup"
  echo "my own design" >"$FH/.claude/skills/frontend-design/SKILL.md"
  echo "my own judge, kept" >"$FH/.claude/agents/kit-judge.md"
  chmod 555 "$FH/.claude/agents"
  rc=0
  HOME="$FH" CLAUDE_HOME="$FH/.claude" GIT_CONFIG_GLOBAL="$FH/.gitconfig" \
    XDG_CONFIG_HOME="$FH/.config" PIPELINEKIT_STATE_DIR="$FH/state" PIPELINEKIT_GIT_HOOKS=0 \
    bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$FH/out" 2>"$FH/err" || rc=$?
  chmod 755 "$FH/.claude/agents"
  if [ "$rc" -eq 0 ]; then
    echo "test_install: install went on with an own agent it could not move" >&2; exit 1
  fi
  grep -qxF "[install][error] could not move your own agents/kit-judge.md to $FH/.claude/pipelinekit/backup. It is untouched and nothing of the kit was copied. Move or rename it yourself, then run the installer again." "$FH/err" ||
    { echo "test_install: no line about the own agent" >&2; cat "$FH/err" >&2; exit 1; }
  [ "$(cat "$FH/.claude/agents/kit-judge.md")" = "my own judge, kept" ]
  B=("$FH"/.claude/pipelinekit/backup/skills-frontend-design-*)
  [ "$(cat "${B[0]}/SKILL.md")" = "my own design" ]
  test ! -e "$FH/.claude/skills/frontend-design"
  nothing_copied
fi

# (t) An earlier install stopped before its manifest was written, and the kit's
# agent text changed since: the old copy is the kit's, so it is replaced
# without a backup and without the "kept your own" line.
fd_home t
mkdir -p "$FH/.claude/agents"
old_judge="$(git -C "$REPO_ROOT" log --format=%H -- claude/agents/kit-judge.md | tail -n 1)"
git -C "$REPO_ROOT" show "$old_judge:claude/agents/kit-judge.md" >"$FH/.claude/agents/kit-judge.md"
if cmp -s "$REPO_ROOT/claude/agents/kit-judge.md" "$FH/.claude/agents/kit-judge.md"; then
  echo "test_install: no older kit-judge.md in the history to test with" >&2; exit 1
fi
fd_install || { echo "test_install: install failed over an old kit agent" >&2; cat "$FH/out" >&2; exit 1; }
[ "$(fd_backups)" -eq 0 ]
if grep -qF 'kept your own' "$FH/out"; then
  echo "test_install: the kit's own old agent was backed up as yours" >&2; exit 1
fi
cmp "$REPO_ROOT/claude/agents/kit-judge.md" "$FH/.claude/agents/kit-judge.md"
echo "test_install: PASS"
