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

# Pre-existing settings: stale and old-kit hooks, a user hook, user rules, an unrelated key,
# and a kit hook edited by hand to start through python3 (replaced, not doubled), and one
# with a second command after `;` (read as a shell reads it: the kit hook, replaced).
H="$CLAUDE_HOME/hooks"
cat > "$CLAUDE_HOME/settings.json" <<JSON
{"model": "x", "includeCoAuthoredBy": false,
 "env": {"FOO": "1"},
 "permissions": {"allow": ["Bash(ls *)"], "deny": ["Read(secret.txt)"]},
 "hooks": {"Stop": [{"matcher": "*", "hooks": [{"type": "command", "command": "$H/gone.sh"}]}],
           "PreToolUse": [{"matcher": "Bash", "hooks": [
              {"type": "command", "command": "$H/block-push-main.sh"},
              {"type": "command", "command": "$H/env-scrub.py"},
              {"type": "command", "command": "$H/bash-guard.py;echo x"},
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

# The usage text names the agents.
help="$(bash "$REPO_ROOT/scripts/install.sh" --help)"
for a in kit-planner kit-builder kit-judge; do
  grep -qF "$a" <<<"$help"
done

bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install1.out" 2>&1
bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install2.out" 2>&1
grep -qF '[install] copied 9 skills' "$T/install2.out"
n_skills="$(sed -n 's/^KIT_SKILLS=(\(.*\))$/\1/p' "$REPO_ROOT/scripts/install.sh" | wc -w | tr -d ' ')"
grep -qF "[install] copied $n_skills skills, 3 agents, " "$T/install2.out"
# The closing line names the agents and says how to load them.
[ "$(tail -n 1 "$T/install2.out")" = \
  "[install] start a new session to load the agents (kit-planner, kit-builder, kit-judge)" ]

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
assert p["ask"] == t["permissions"]["ask"]
assert "Stop" not in d["hooks"], "stale hook not pruned"
hs = [h for g in d["hooks"]["PreToolUse"] for h in g["hooks"]]
cmds = [h["command"] for h in hs]
keys = [json.dumps(h, sort_keys=True) for h in hs]
assert len(keys) == len(set(keys)), "duplicate hooks after re-run"
assert sum(c.endswith("/bash-guard.py") for c in cmds) == 9
assert "echo my-hook" in cmds, "user hook lost"
assert not any(c.endswith(("block-push-main.sh", "env-scrub.py")) for c in cmds), "old kit hook kept"
assert not any(";" in c for c in cmds), "kit hook with a second command kept"
assert "${CLAUDE_HOME}" not in json.dumps(d)
(start,) = d["hooks"]["SessionStart"]
assert start["matcher"] == "startup" and len(start["hooks"]) == 1, "session check wired twice"
assert start["hooks"][0]["command"].endswith("/hooks/session-check.py")
PY
# The kit hook before `;` is the kit's, so it is replaced, not reported as a stale entry.
grep -qxF "[install]   removed: $H/env-scrub.py" "$T/install1.out"
if grep -qF "removed: $H/bash-guard.py" "$T/install1.out"; then
  echo "test_install: the kit hook before ';' was read as a stale entry" >&2; exit 1
fi
grep -q 'Test User <test@example.com>' "$CLAUDE_HOME/CLAUDE.md"
ls "$CLAUDE_HOME"/settings.json.bak-* >/dev/null
test -f "$CLAUDE_HOME/projects/keep/f"
for s in dotnet-conventions deploy exchange-api-keys docs-writer frontend-design mobile kit ship \
         judge-loop; do
  test -f "$CLAUDE_HOME/skills/$s/SKILL.md"
done
test -x "$CLAUDE_HOME/skills/ship/ship.py"
test -x "$CLAUDE_HOME/skills/judge-loop/loop.py"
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
# The helper starts from its installed place and says why it cannot go on.
(cd "$T" && python3 "$CLAUDE_HOME/skills/ship/ship.py" status --exit-zero | grep -q 'not inside a git repository')
# Its modules come along, and running it leaves no cache file in the install.
for f in "$REPO_ROOT"/claude/skills/ship/ship_*.py; do test -f "$CLAUDE_HOME/skills/ship/${f##*/}"; done
test ! -e "$CLAUDE_HOME/skills/ship/__pycache__"
test ! -e "$CLAUDE_HOME/skills/commit-conventions"
test ! -e "$CLAUDE_HOME/skills/expo"
test -f "$CLAUDE_HOME/skills/ios/SKILL.md"           # edited: kept
test ! -e "$CLAUDE_HOME/hooks/block-push-main.sh"
test ! -e "$CLAUDE_HOME/hooks/denial_tracker.py"
test -f "$CLAUDE_HOME/hooks/env-scrub.py"            # edited: kept
test ! -e "$CLAUDE_HOME/agents/docs-writer.md"
test -f "$CLAUDE_HOME/agents/other.md"
[ "$(cat "$CLAUDE_HOME/agents/other.md")" = "mine" ]
for a in kit-planner.md kit-builder.md kit-judge.md; do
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
assert "skills/ship/ship_gates.py" in m["files"], "manifest missed a module of ship.py"
assert "skills/kit/check_core.py" in m["files"], "manifest missed a module of check.py"
PY
CLAUDE_HOME="$CLAUDE_HOME" bash "$REPO_ROOT/scripts/verify.sh" >/dev/null
# The session-start check has nothing to say about a fresh install.
[ -z "$(echo '{}' | "$CLAUDE_HOME/hooks/session-check.py")" ]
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

# The user-level CLAUDE.md on a reinstall: lines of the user's own (here two
# rules, a heading and a code block, put in among the kit's sections) are kept
# under "## Local" at the end, and the installer names what it moved there.
# A line of an older template version and an identity line with an old name
# are the kit's: the new file has the current ones only.
cp "$CLAUDE_HOME/CLAUDE.md" "$T/rendered.md"
python3 - "$REPO_ROOT" >"$T/oldline" <<'PY'
import subprocess, sys
repo = sys.argv[1]
path = "claude/CLAUDE.md.template"
now = set(open(f"{repo}/{path}", encoding="utf-8").read().splitlines())
for c in subprocess.run(["git", "-C", repo, "rev-list", "--all", "--", path],
                        capture_output=True, text=True).stdout.split():
    old = subprocess.run(["git", "-C", repo, "show", f"{c}:{path}"], capture_output=True, text=True).stdout
    for line in old.splitlines():
        if line.startswith("- ") and "${" not in line and line not in now:
            print(line)
            sys.exit(0)
PY
oldline="$(cat "$T/oldline")"
[ -n "$oldline" ] ||
  { echo "test_install: no line of an older template found; this test needs the full git history" >&2; exit 1; }
python3 - "$T/rendered.md" "$CLAUDE_HOME/CLAUDE.md" "$oldline" <<'PY'
import sys
src, dst, oldline = sys.argv[1:]
out = []
for line in open(src, encoding="utf-8").read().splitlines():
    if line.startswith("Identity: "):
        line = "Identity: Old Name <old@example.com>."
    out.append(line)
    if line == "## GitHub (when the repo has a GitHub remote)":
        out += ["", "Merges: ask first", ""]
    if line == "## Plan, build, judge":
        out += ["", "Judge to 10: the guard hooks"]
    if line == "## Directories":
        out += ["", oldline]
out += ["", "## Mine", "", "```sh", "make check", "```"]
open(dst, "w", encoding="utf-8").write("\n".join(out) + "\n")
PY
bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install4.out" 2>&1
python3 - "$T/rendered.md" "$CLAUDE_HOME/CLAUDE.md" <<'PY'
import sys
rendered = open(sys.argv[1], encoding="utf-8").read()
new = open(sys.argv[2], encoding="utf-8").read()
want = rendered + "\n## Local\n\nJudge to 10: the guard hooks\n\nMerges: ask first\n\n## Mine\n\n```sh\nmake check\n```\n"
assert new == want, "CLAUDE.md after the reinstall, from its first change:\n" + new[next((i for i, (a, b) in enumerate(zip(new, want)) if a != b), min(len(new), len(want))) - 300:]
PY
grep -qE "^\[install\]\[warn\] CLAUDE.md: kept 6 lines of yours that no version of the kit's template has; they are now under '## Local' at the end of the file \(the old file is in .*/CLAUDE.md.bak-[0-9]{8}-[0-9]{6}\): 'Judge to 10: the guard hooks', 'Merges: ask first', '## Mine', '\`\`\`sh', 'make check' and 1 more$" \
  "$T/install4.out" ||
  { echo "test_install: no warning naming the moved CLAUDE.md lines" >&2; grep -F 'CLAUDE.md' "$T/install4.out" >&2; exit 1; }
[ "$(grep -c "CLAUDE.md: kept" "$T/install4.out")" -eq 1 ] ||
  { echo "test_install: more than one warning for the moved lines" >&2; exit 1; }
if grep -qF 'CLAUDE.md: kept' "$T/install2.out"; then
  echo "test_install: a moved-lines warning for a CLAUDE.md the kit wrote" >&2; exit 1
fi
# Again: the lines stay where they are, nothing is named, no new backup.
cp "$CLAUDE_HOME/CLAUDE.md" "$T/merged.md"
n_bak="$(find "$CLAUDE_HOME" -maxdepth 1 -name 'CLAUDE.md.bak-*' | wc -l)"
sleep 1  # a new backup would get a new name
bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install5.out" 2>&1
cmp "$T/merged.md" "$CLAUDE_HOME/CLAUDE.md"
[ "$(find "$CLAUDE_HOME" -maxdepth 1 -name 'CLAUDE.md.bak-*' | wc -l)" -eq "$n_bak" ] ||
  { echo "test_install: a second install backed up an unchanged CLAUDE.md" >&2; exit 1; }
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
grep -qE "^\[install\]\[warn\] CLAUDE.md: kept 1 line of yours .*\): 'New rule'$" "$T/install6b.out" ||
  { echo "test_install: the new line above '## Local' was not named alone" >&2; exit 1; }
# A file of the user's own: a byte order mark, switch lines (one numbered) and
# no kit section. Every line is kept, without the mark, and named.
printf '\xef\xbb\xbfJudge loop: off\n\n1. Judges: tests\n' > "$CLAUDE_HOME/CLAUDE.md"
bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install7.out" 2>&1
[ "$(sed -n '/^## Local$/,$p' "$CLAUDE_HOME/CLAUDE.md")" = $'## Local\n\nJudge loop: off\n\n1. Judges: tests' ] ||
  { echo "test_install: the own file's lines were not kept under '## Local'" >&2; exit 1; }
grep -qE "^\[install\]\[warn\] CLAUDE.md: kept 2 lines of yours that no version of the kit's template has; they are now under '## Local' at the end of the file \(the old file is in [^)]*\): 'Judge loop: off', '1. Judges: tests'$" "$T/install7.out" ||
  { echo "test_install: the kept switch lines were not named" >&2; exit 1; }
# A line that is not UTF-8 keeps its bytes; the warning shows them as '?'.
printf 'caf\xe9 rules\n' > "$CLAUDE_HOME/CLAUDE.md"
bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install8.out" 2>&1
LC_ALL=C grep -qxF "$(printf 'caf\xe9 rules')" "$CLAUDE_HOME/CLAUDE.md" ||
  { echo "test_install: a line that is not UTF-8 lost its bytes" >&2; exit 1; }
grep -qF "): 'caf? rules'" "$T/install8.out" ||
  { echo "test_install: the line that is not UTF-8 was not named" >&2; exit 1; }
# A fence that is never closed holds only its own line: the kit's lines after
# it are not moved.
{ printf '~~~\n'; cat "$T/rendered.md"; } > "$CLAUDE_HOME/CLAUDE.md"
bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/install9.out" 2>&1
[ "$(sed -n '/^## Local$/,$p' "$CLAUDE_HOME/CLAUDE.md")" = $'## Local\n\n~~~' ] ||
  { echo "test_install: an unclosed fence took the kit's lines with it" >&2; exit 1; }

# Helpers for the cases below: a copy of the kit's file with lines put in
# before one of its lines, and a check that the install made the kit's file
# with just the given lines under "## Local".
insert_before() { # insert_before <line> <lines to put before it>
  python3 - "$T/rendered.md" "$CLAUDE_HOME/CLAUDE.md" "$1" "$2" <<'PY'
import sys
src, dst, line, add = sys.argv[1:]
text = open(src, encoding="utf-8").read()
assert text.count(line + "\n") == 1, line
open(dst, "w", encoding="utf-8").write(text.replace(line + "\n", add + "\n" + line + "\n"))
PY
}
merged_is() { # merged_is <lines under "## Local"> <what went wrong otherwise>
  python3 - "$T/rendered.md" "$CLAUDE_HOME/CLAUDE.md" "$1" "$2" <<'PY'
import sys
rendered, path, local, case = sys.argv[1:]
kit = open(rendered, encoding="utf-8").read()
got = open(path, encoding="utf-8").read()
if got != kit + "\n## Local\n\n" + local + "\n":
    sys.exit(f"test_install: {case}; the file after the kit's lines:\n{got[len(kit):] if got.startswith(kit) else got}")
PY
}
reinstall() { bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$T/$1.out" 2>&1; }
# A line shaped like a placeholder line of an older template ("- Name: my
# dog") is the user's; the same line with the name the installer fills in is
# the kit's. Two lines of the user's with no blank line between stay together.
{ cat "$T/rendered.md"; printf '\n## Mine\n- Name: my dog\n- Name: %s\n' "$USER_NAME"; } > "$CLAUDE_HOME/CLAUDE.md"
reinstall install10
merged_is $'## Mine\n- Name: my dog' "a line shaped like a placeholder line was dropped"
# An edited line in the kit's own fenced block: the whole block is kept under
# "## Local", and the kit's block stays where it is.
python3 - "$T/rendered.md" "$CLAUDE_HOME/CLAUDE.md" "$T/block" <<'PY'
import sys
src, dst, block = sys.argv[1:]
lines = open(src, encoding="utf-8").read().splitlines()
at = lines.index("```bash")
end = lines.index("```", at)
lines[at + 1] += " # mine"
open(block, "w", encoding="utf-8").write("\n".join(lines[at:end + 1]))
open(dst, "w", encoding="utf-8").write("\n".join(lines) + "\n")
PY
reinstall install11
merged_is "$(cat "$T/block")" "an edited line in the kit's fenced block did not keep its block"
# A fence of the user's left open before a kit section ends there: the kit's
# lines after it are not moved.
insert_before "## Base branch detection" $'My notes\n```text'
reinstall install12
merged_is $'My notes\n```text' "an unclosed fence took the kit's section with it"
insert_before "## Design" $'My notes\n```text'
printf '\n## Local\n\n```sh\nmake\n```\n' >> "$CLAUDE_HOME/CLAUDE.md"
reinstall install12b
merged_is $'```sh\nmake\n```\n\nMy notes\n```text' "an unclosed fence ran into a fenced block under '## Local'"
insert_before "## Design" $'My notes\n```text'
printf '\n## Mine\n```sh\nmake\n```\n' >> "$CLAUDE_HOME/CLAUDE.md"
reinstall install12c
merged_is $'My notes\n```text\n\n## Mine\n```sh\nmake\n```' "an unclosed fence ran into a fenced block of a section of the user's"
# A closed fenced block of the user's that quotes a kit section stays whole.
gitline=$(awk 'g && NF { print; exit } /^## Git$/ { g = 1 }' "$T/rendered.md")
insert_before "## Design" "$(printf '```markdown\n## Git\n%s\n```' "$gitline")"
reinstall install12d
merged_is "$(printf '```markdown\n## Git\n%s\n```' "$gitline")" "a fenced block quoting a kit section was cut"
# A "## Local" line of the user's with kit sections after it, on its own or in
# a fenced block, does not make those sections the user's.
insert_before "## Working style" $'## Local\n\nMid rule'
reinstall install13
merged_is 'Mid rule' "a '## Local' line mid-file copied the kit's sections"
insert_before "## Design" $'```md\n## Local\n```'
reinstall install13b
merged_is $'```md\n## Local\n```' "a '## Local' line in a fenced block copied the kit's sections"
{ cat "$T/rendered.md"; printf '\n## Mine\n```md\n## Local\nbar\n```\nafter\n'; } > "$CLAUDE_HOME/CLAUDE.md"
reinstall install13c
merged_is $'## Mine\n```md\n## Local\nbar\n```\nafter' "a '## Local' line in a fenced block at the end was taken for the section"
# A closed fence of the user's holding a kit heading stays whole.
insert_before "## Design" $'```md\n## Git\nfoo\n```'
reinstall install13d
merged_is $'```md\n## Git\nfoo\n```' "a fenced block holding a kit heading was cut"
# Under "## Local", a kit heading with the user's own lines under it is
# theirs, also when the kit's section of that name is gone from above.
{ grep -vx '## Design' "$T/rendered.md"; printf '\n## Local\n\n## Design\n\nMy design rule\n'; } > "$CLAUDE_HOME/CLAUDE.md"
reinstall install13e
merged_is $'## Design\n\nMy design rule' "a kit heading of the user's under '## Local' was not kept"
# A CLAUDE.md the installer cannot read stops the install and stays as it is.
if [ "$(id -u)" != 0 ]; then
  cp "$T/rendered.md" "$CLAUDE_HOME/CLAUDE.md"
  chmod 000 "$CLAUDE_HOME/CLAUDE.md"
  if reinstall install14; then
    echo "test_install: the install went on past a CLAUDE.md it cannot read" >&2; exit 1
  fi
  chmod 644 "$CLAUDE_HOME/CLAUDE.md"
  grep -qF "[install][error] cannot read $CLAUDE_HOME/CLAUDE.md" "$T/install14.out" &&
    grep -qF '[install][error] the install stopped before writing CLAUDE.md; your CLAUDE.md is untouched.' "$T/install14.out" ||
    { echo "test_install: no error for a CLAUDE.md it cannot read" >&2; tail -5 "$T/install14.out" >&2; exit 1; }
  cmp "$T/rendered.md" "$CLAUDE_HOME/CLAUDE.md"
fi
# Output in an encoding that cannot hold a moved line: the line is named all
# the same.
printf 'caf\xc3\xa9 rules\n' > "$CLAUDE_HOME/CLAUDE.md"
PYTHONIOENCODING=ascii reinstall install15 ||
  { echo "test_install: a line the output encoding cannot hold stopped the install" >&2; tail -5 "$T/install15.out" >&2; exit 1; }
grep -qF "$(printf "): 'caf\xc3\xa9 rules'")" "$T/install15.out" ||
  { echo "test_install: a line the output encoding cannot hold was not named" >&2; exit 1; }
# From a copy of the kit without its git history, lines of an older template
# cannot be told from the user's: the warning says so.
mkdir "$T/copy" "$T/copyhome"
tar -C "$REPO_ROOT" --exclude=.git --exclude=.venv --exclude=node_modules -cf - . | tar -C "$T/copy" -xf -
{ cat "$T/rendered.md"; printf '\n%s\n' "$oldline"; } > "$T/copyhome/CLAUDE.md"
CLAUDE_HOME="$T/copyhome" PIPELINEKIT_GIT_HOOKS=0 bash "$T/copy/scripts/install.sh" --no-serena >"$T/install16.out" 2>&1 ||
  { echo "test_install: the install from a copy without .git failed" >&2; tail -5 "$T/install16.out" >&2; exit 1; }
grep -qF "The kit's checkout has no history of its template" "$T/install16.out" ||
  { echo "test_install: no warning that the template's history is missing" >&2; grep -F CLAUDE.md "$T/install16.out" >&2; exit 1; }
# verify notices a hook that is present but cannot start (CRLF checkout).
G="$CLAUDE_HOME/hooks/bash-guard.py"
sed $'s/$/\r/' "$G" > "$T/crlf" && cat "$T/crlf" > "$G"
if CLAUDE_HOME="$CLAUDE_HOME" bash "$REPO_ROOT/scripts/verify.sh" >/dev/null 2>&1; then
  echo "test_install: verify passed with a CRLF hook" >&2; exit 1
fi
# The session-start check names /kit once a hook is broken.
echo '{}' | "$CLAUDE_HOME/hooks/session-check.py" | grep -q 'Run /kit for the report'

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

# A home a permission pattern cannot hold (a space), or a relative one: a
# warning, and the installed skill is the kit's own, naming ~/.claude.
# Neither home passes verify (the hooks do not start from it), so the install
# is checked to run to its end instead.
odd_home() { # odd_home <CLAUDE_HOME> <its absolute path> <case>
  (cd "$T" && CLAUDE_HOME="$1" PIPELINEKIT_GIT_HOOKS=0 bash "$REPO_ROOT/scripts/install.sh" --no-serena) >"$T/$3.out" 2>&1 || true
  grep -qF "[install] manifest: $1/pipelinekit/manifest.json" "$T/$3.out" ||
    { echo "test_install: the install into the $3 home stopped early" >&2; exit 1; }
  grep -qF '[install][warn] judge-loop: CLAUDE_HOME is not an absolute path a permission pattern can hold' "$T/$3.out" ||
    { echo "test_install: no warning for the $3 home" >&2; exit 1; }
  cmp -s "$REPO_ROOT/claude/skills/judge-loop/SKILL.md" "$2/skills/judge-loop/SKILL.md" ||
    { echo "test_install: the skill was rewritten for the $3 home" >&2; exit 1; }
  cmp -s "$REPO_ROOT/claude/skills/ship/SKILL.md" "$2/skills/ship/SKILL.md" ||
    { echo "test_install: the ship skill was rewritten for the $3 home" >&2; exit 1; }
}
odd_home "$HOME/kit home" "$HOME/kit home" space
odd_home rel-home "$T/rel-home" relative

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
[[ "${B[0]##*/}" =~ ^skills-frontend-design-[0-9]{8}T[0-9]{6}Z$ ]] ||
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
  if ! grep -qxF "[install][error] could not move your own skills/frontend-design to $FH/.claude/pipelinekit/backup. It is untouched and the skills were not installed. Move or rename it yourself, then run the installer again." "$FH/err"; then
    echo "test_install: no line saying the own folder could not be moved" >&2; cat "$FH/err" >&2; exit 1
  fi
  if grep -qF "$1:" "$FH/err"; then
    echo "test_install: the raw $1 error was shown" >&2; cat "$FH/err" >&2; exit 1
  fi
  if [ "$(ls -A "$own")" != "SKILL.md" ] || [ "$(cat "$own/SKILL.md")" != "my own, kept" ]; then
    echo "test_install: the own folder changed" >&2; exit 1
  fi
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
if [ "$(cat "$FH/err")" != "[install][error] could not move your own agents/kit-judge.md to $FH/.claude/pipelinekit/backup. It is untouched and the kit's kit-judge.md was not installed. Move or rename it yourself, then run the installer again." ]; then
  echo "test_install: stderr is not the one line about the own agent" >&2; cat "$FH/err" >&2; exit 1
fi
if grep -qE '(mkdir|mv):' "$FH/err"; then
  echo "test_install: the raw mkdir or mv error was shown" >&2; cat "$FH/err" >&2; exit 1
fi
[ "$(cat "$FH/.claude/agents/kit-judge.md")" = "my own judge, kept" ]
test -f "$FH/.claude/pipelinekit/backup"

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
echo "test_install: PASS"
