#!/usr/bin/env bash
# Install into a throwaway HOME and check the result. Run twice for idempotence.
# Needs the repo's git history (old kit files are seeded from it).
# Updates of an older kit are in test_install_updates.sh, other homes, users and
# checkouts in test_install_homes.sh.
set -euo pipefail
# shellcheck source=tests/install_lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/install_lib.sh"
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
assert sum(c.endswith("/bash-guard.py") for c in cmds) == 13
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
if [ -n "$(find "$CLAUDE_HOME/skills" -name SKILL.md "${EXECUTABLE[@]}")" ]; then
  echo "test_install: an installed SKILL.md is executable" >&2; exit 1
fi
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
test -f "$CLAUDE_HOME/hooks/mergecheck.py"
test -f "$CLAUDE_HOME/hooks/openwork.py"
test -f "$CLAUDE_HOME/hooks/shellwords.py"
test -f "$CLAUDE_HOME/hooks/shellrun.py"
test -f "$CLAUDE_HOME/hooks/gitconfigguard.py"
test -f "$CLAUDE_HOME/hooks/waitloop.py"
test -f "$CLAUDE_HOME/hooks/pr_merge_guard.py"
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
  { cat "$T/install8.out" >&2; exit 1; }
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
echo '{}' | "$CLAUDE_HOME/hooks/session-check.py" | grep -q 'Run /kit for the report'

echo "test_install: PASS"
