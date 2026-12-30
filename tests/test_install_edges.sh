#!/usr/bin/env bash
# Installer cases test_install.sh has no room for, each in a throwaway HOME:
# a planted module in the folder the installer starts from, a kit skill that
# is a link, an own file that cannot be backed up, a ~/.claude rule of the
# user's own in another CLAUDE_HOME, a skill of the user's own named like a kit
# skill, files an older install left at paths the kit no longer has, a
# CLAUDE_HOME that is a link, one with a space in its path (refused), a
# HOME with a space in its path and no email, a retired hook under an invalid
# settings.json, and, moved from test_install.sh,
# frontend-design folders and agents of the user's own with kit names (a) to
# (t), files of the user's own in kit skill folders among them. Last: where
# lines moved to "## Local" land among the user's own headings, and an install
# that stops on a broken settings.json.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
T="$(mktemp -d)"
trap 'chmod -R u+rw "$T" 2>/dev/null; rm -rf "$T"' EXIT
export GIT_CONFIG_NOSYSTEM=1
# The caller's git config must not reach a case that names none of its own.
unset PIPELINEKIT_LOG GIT_CONFIG_GLOBAL GIT_CONFIG_SYSTEM

fail() { echo "test_install_edges: $1" >&2; [ -z "${2:-}" ] || cat "$2" >&2; exit 1; }
# install <case> [CLAUDE_HOME]: install into $T/<case> with --no-serena; the
# exit status in RC, the output in $H/out and $H/err. EMAIL='' before it installs
# with no email.
install() {
  H="$T/$1" RC=0
  local ch="${2:-$H/.claude}"
  mkdir -p "$H" "$ch"
  HOME="$H" CLAUDE_HOME="$ch" GIT_CONFIG_GLOBAL="$H/.gitconfig" XDG_CONFIG_HOME="$H/.config" \
    PIPELINEKIT_STATE_DIR="$H/state" PIPELINEKIT_GIT_HOOKS=0 USER_NAME="Test User" USER_EMAIL="${EMAIL-t@example.com}" \
    bash "$REPO_ROOT/scripts/install.sh" --no-serena >"$H/out" 2>"$H/err" || RC=$?
}
seed() { mkdir -p "$T/$1/.claude/skills"; }

# An edited file retired in this upgrade has no incoming copy to hash.
install retired
[ "$RC" -eq 0 ] || fail "initial install" "$H/err"
echo edited >"$H/.claude/skills/deploy/old.py"
python3 - "$H/.claude/pipelinekit/manifest.json" <<'PY'
import json, sys
m = json.load(open(sys.argv[1]))
m["files"]["skills/deploy/old.py"] = "0" * 64
json.dump(m, open(sys.argv[1], "w"))
PY
install retired
[ "$RC" -eq 0 ] || fail "retired skill file" "$H/err"
grep -qF 'remove edited skills/deploy/old.py' "$H/err" || fail "silent removal"

install agentcheck
[ "$RC" -eq 0 ] || fail "agent install" "$H/err"
# Do not silently overwrite an agent when comparison is impossible.
echo edited >>"$H/.claude/agents/kit-judge.md"
python3 - "$H/.claude/pipelinekit/manifest.json" <<'PY'
import json, sys
m = json.load(open(sys.argv[1]))
m["files"]["agents/kit-judge.md"] = ""
json.dump(m, open(sys.argv[1], "w"))
PY
install agentcheck
[ "$RC" -ne 0 ] || fail "accepted an unusable agent digest"
grep -qF 'cannot compare agents/kit-judge.md' "$H/err" || fail "no agent error"
grep -qxF edited "$H/.claude/agents/kit-judge.md" || fail "lost agent edit"

# Shell wrappers, duplicates and edited arguments are named on replacement.
seed wiring
hooks="$T/wiring/.claude/hooks"
cat >"$T/wiring/.claude/settings.json" <<EOF
{"hooks":{"PreToolUse":[{"hooks":[
  {"command":"$hooks/bash-guard.py git git"},
  {"command":"$hooks/bash-guard.py","args":["git","git"]},
  {"command":"bash -c \\"$hooks/bash-guard.py\\""},
  {"command":"$hooks/bash-guard.py","args":["custom","git"]}
]}],"SessionStart":[{"hooks":[
  {"command":"$hooks/session-check.py","args":[]},
  {"command":"python3 $hooks/session-check.py"}
]}]}}
EOF
printf '%080d  \n%081d\n' 0 1 >"$T/wiring/.claude/CLAUDE.md"
install wiring
[ "$RC" -eq 0 ] || fail "hook reinstall failed" "$H/out"
grep -qF "bash -c \"$hooks/bash-guard.py\"" "$H/out" || fail "unnamed bash wrapper" "$H/out"
grep -qF 'bash-guard.py args: ["git", "git"]' "$H/out" ||
  fail "unnamed arguments on an unconditional guard" "$H/out"
grep -qE 'bash-guard.py.*custom.*git' "$H/out" || fail "unnamed edited args" "$H/out"
grep -qE 'duplicate.*session-check.py' "$H/out" || fail "unnamed duplicate" "$H/out"
grep -qF "python3 $hooks/session-check.py" "$H/out" || fail "unnamed edit" "$H/out"
if grep -E 'removed.*bash-guard.py git git|-0 stale hook' "$H/out"; then
  fail "wrong hook summary" "$H/out"
fi
grep -qF "$(printf "'%080d', '%077d...'" 0 0)" "$H/err" || fail "80 character limit" "$H/err"
grep -qxF "$(printf '%080d  ' 0)" "$H/.claude/CLAUDE.md" || fail "lost spaces"

# A json.py in the folder the installer starts from is not imported by its
# Python steps: the install succeeds and the planted module never runs.
mkdir -p "$T/cwd"
printf 'open("%s", "w").write("ran")\nraise SystemExit("planted json.py ran")\n' "$T/cwd/ran" >"$T/cwd/json.py"
(cd "$T/cwd" && install cwd && echo "$RC" >"$T/cwd/rc")
[ "$(cat "$T/cwd/rc")" -eq 0 ] || fail "the install failed with a json.py in its folder" "$T/cwd/err"
[ ! -e "$T/cwd/ran" ] || fail "the planted json.py ran"

# bash-guard.py is copied after every file it imports.
mkdir -p "$T/order-bin"
printf '#!/bin/sh\necho "$*" >>"%s"\nexec "%s" "$@"\n' "$T/cp.log" "$(command -v cp)" >"$T/order-bin/cp"
chmod +x "$T/order-bin/cp"
(PATH="$T/order-bin:$PATH" && install order && [ "$RC" -eq 0 ]) || fail "the install failed" "$T/order/err"
[[ "$(grep -F "$REPO_ROOT/claude/hooks/" "$T/cp.log" | tail -1)" == *bash-guard.py* ]] ||
  fail "bash-guard.py is not the last hook copied" "$T/cp.log"
grep -qF gitconfigguard.py "$T/cp.log" || fail "gitconfigguard.py was not copied" "$T/cp.log"

# A helper hook that cannot be copied stops the install: the old bash-guard.py
# stays, so none runs beside an old or missing helper.
mkdir -p "$T/fail-bin" "$T/helper/.claude/hooks"
printf '#!/bin/sh\ncase "$*" in *hooks/gitconfigguard.py*) echo "cp: no space" >&2; exit 1 ;; esac\nexec "%s" "$@"\n' \
  "$(command -v cp)" >"$T/fail-bin/cp"
chmod +x "$T/fail-bin/cp"
echo "old guard" >"$T/helper/.claude/hooks/bash-guard.py"
(PATH="$T/fail-bin:$PATH" && install helper && [ "$RC" -ne 0 ]) || fail "the install went on without a helper hook" "$T/helper/out"
[ "$(cat "$T/helper/.claude/hooks/bash-guard.py")" = "old guard" ] || fail "bash-guard.py was replaced without its helper"

# An interrupted update must leave the working guard from the first install.
guard="$T/order/.claude/hooks/bash-guard.py"
echo '# previous install' >>"$guard"
cp "$guard" "$T/previous"
cat >"$T/fail-bin/cp" <<'SH'
#!/bin/sh
if [ "$1" = -p ]; then shift; fi
case "$1" in
  */hooks/bash-guard.py)
    dst=$2
    if [ -d "$dst" ]; then dst="$dst/bash-guard.py"; fi
    head -c 100 "$1" >"$dst"
    echo "partial copy" >&2
    exit 1 ;;
esac
exec "$REAL_CP" -p "$@"
SH
export REAL_CP
REAL_CP="$(command -v cp)"
(PATH="$T/fail-bin:$PATH" && install order && [ "$RC" -ne 0 ]) ||
  fail "the update continued after a partial copy"
grep -qxF "partial copy" "$T/order/err" || fail "did not interrupt the guard copy"
cmp -s "$guard" "$T/previous" || fail "the update damaged the working guard"
HOME="$T/order" "$guard" <<<'{"tool_input":{"command":"ls"}}' ||
  fail "the previous guard no longer allows ls"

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
  [ ! -e "$H/.claude/pipelinekit" ] || fail "a stopped install left an empty pipelinekit folder"

  # The same failed copy after the installer has already moved a folder.
  mkdir "$H/.claude/skills/frontend-design"
  chmod 000 "$own/b-secret.md"
  install partial
  chmod 644 "$own/b-secret.md"
  B=("$H"/.claude/pipelinekit/backup/skills-frontend-design-*)
  [ "$RC" -ne 0 ] && [ -d "${B[0]}" ] &&
    grep -qxF "[install] already moved skills/frontend-design to ${B[0]}" "$H/err" ||
    fail "the failed copy did not name the earlier move" "$H/err"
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

# A first install over a skill of the user's own named like a kit skill: its
# SKILL.md, a path the kit's skill has too, is kept in a backup and named. A
# file equal to the kit's, and an older version the kit committed, go without.
seed ownskill
own="$T/ownskill/.claude/skills"
cp -R "$REPO_ROOT/claude/skills/deploy" "$own/deploy"
echo "my own deploy" >"$own/deploy/SKILL.md"
old="$(git -C "$REPO_ROOT" log --format=%H -n 2 -- claude/skills/kit/SKILL.md | sed -n 2p)"
if [ -n "$old" ]; then
  mkdir -p "$own/kit" && git -C "$REPO_ROOT" show "$old:claude/skills/kit/SKILL.md" >"$own/kit/SKILL.md"
fi
install ownskill
[ "$RC" -eq 0 ] || fail "the install failed over a skill of the user's own" "$H/err"
B=("$H"/.claude/pipelinekit/backup/skills-deploy-*)
[ "$(cd "${B[0]}" && find . -type f)" = "./SKILL.md" ] && [ "$(cat "${B[0]}/SKILL.md")" = "my own deploy" ] ||
  fail "the own SKILL.md alone is not in the backup"
grep -qxF "[install] kept 1 file of your own from skills/deploy in ${B[0]}" "$H/out" &&
  grep -qxF "[install]   SKILL.md" "$H/out" || fail "no lines naming the kept SKILL.md" "$H/out"
cmp -s "$REPO_ROOT/claude/skills/deploy/SKILL.md" "$H/.claude/skills/deploy/SKILL.md" ||
  fail "the kit's deploy is not installed"
! compgen -G "$H/.claude/pipelinekit/backup/skills-kit-*" >/dev/null || fail "an older kit SKILL.md was backed up"

# Two files of an older install at paths the kit's docs-writer no longer has,
# and no manifest: one equal to a version the kit committed goes without a
# backup or a line, an edited one is kept and named.
gone=()
while read -r f; do
  [ -e "$REPO_ROOT/$f" ] || [[ " ${gone[*]-} " == *" $f "* ]] || gone+=("$f")
done < <(git -C "$REPO_ROOT" log --diff-filter=D --name-only --format= -- claude/skills/docs-writer/)
if [ -n "${gone[1]-}" ]; then
  seed gonefile
  own="$T/gonefile/.claude/skills/docs-writer"
  for i in 0 1; do
    f="${gone[$i]}" c="$(git -C "$REPO_ROOT" log -n 1 --format=%H --diff-filter=D -- "${gone[$i]}")"
    mkdir -p "$(dirname "$own/${f#claude/skills/docs-writer/}")"
    git -C "$REPO_ROOT" show "$c^:$f" >"$own/${f#claude/skills/docs-writer/}"
  done
  edited="${gone[1]#claude/skills/docs-writer/}"
  echo "my edit" >>"$own/$edited"
  install gonefile
  [ "$RC" -eq 0 ] || fail "the install failed over files of an older install" "$H/err"
  B=("$H"/.claude/pipelinekit/backup/skills-docs-writer-*)
  [ "$(cd "${B[0]}" && find . -type f)" = "./$edited" ] || fail "the backup does not hold the edited file alone"
  grep -qxF "[install] kept 1 file of your own from skills/docs-writer in ${B[0]}" "$H/out" &&
    grep -qxF "[install]   $edited" "$H/out" || fail "no lines naming the edited file" "$H/out"
  ! grep -qF "${gone[0]#claude/skills/docs-writer/}" "$H/out" || fail "the committed version was named" "$H/out"
else
  fail "need two removed docs-writer files in git history"
fi

# Old identity fields with an empty email are still kit fields.
seed identity
first="$(git -C "$REPO_ROOT" log --format=%H -- claude/CLAUDE.md.template | tail -1)"
git -C "$REPO_ROOT" show "$first:claude/CLAUDE.md.template" |
  sed 's/${USER_NAME}/Old Name/g; s/${USER_EMAIL}//g' >"$T/identity/.claude/CLAUDE.md"
grep -qxF -- "- Name: Old Name" "$T/identity/.claude/CLAUDE.md" ||
  fail "need an old template with separate identity fields"
install identity
[ "$RC" -eq 0 ] || fail "identity upgrade" "$H/err"
if grep -qF 'Old Name' "$H/.claude/CLAUDE.md"; then fail "stale name"; fi

# CLAUDE_HOME a link to a folder: the kit's path rules name both the link and
# the folder it resolves to, and the self-check misses no kit rule.
mkdir -p "$T/lh/real"
ln -s "$T/lh/real" "$T/lh/link"
install lh "$T/lh/link"
[ "$RC" -eq 0 ] || fail "the install into a linked home failed" "$H/err"
python3 -I - "$T/lh" <<'PY' || fail "the rules do not name both paths"
import json, os, sys
t = sys.argv[1]
ask = json.load(open(f"{t}/real/settings.json", encoding="utf-8"))["permissions"]["ask"]
real = os.path.realpath(f"{t}/real")  # below HOME unless the temp folder is itself a link
at = "~/real" if real == f"{t}/real" else "/" + real
for rule in ("Edit(~/link/settings.json)", f"Edit({at}/settings.json)"):
    assert rule in ask, (rule, ask)
PY
HOME="$H" CLAUDE_HOME="$T/lh/link" GIT_CONFIG_GLOBAL="$H/.gitconfig" XDG_CONFIG_HOME="$H/.config" \
  PIPELINEKIT_STATE_DIR="$H/state" python3 "$T/lh/link/skills/kit/check.py" --no-remote >"$H/check" 2>&1 || true
! grep -qE 'kit (ask|deny) rules? missing' "$H/check" || fail "the self-check misses a kit rule" "$H/check"

# A CLAUDE_HOME with a space: refused with one line before anything is
# created, and no git setting is changed.
H="$T/refused" RC=0
mkdir -p "$H"
HOME="$H" CLAUDE_HOME="$T/space home" GIT_CONFIG_GLOBAL="$H/.gitconfig" XDG_CONFIG_HOME="$H/.config" \
  PIPELINEKIT_STATE_DIR="$H/state" PIPELINEKIT_GIT_HOOKS=1 bash "$REPO_ROOT/scripts/install.sh" --no-serena \
  >"$T/refused.out" 2>"$T/refused.err" || RC=$?
[ "$RC" -ne 0 ] || fail "the install into a home with a space went on" "$T/refused.out"
[ "$(cat "$T/refused.err")" = "[install][error] CLAUDE_HOME $T/space home is not an absolute path of letters, digits and ._/@+- only, so the judge-loop and ship skills could not run from it; nothing was changed. Choose such a path, or leave CLAUDE_HOME unset to install into ~/.claude" ] ||
  fail "stderr is not the one line refusing the home" "$T/refused.err"
[ ! -e "$T/space home" ] && [ -z "$(ls -A "$H")" ] || fail "the refused install created files"

# The default home in a HOME with a space, first with no email: the missing
# email is named, and the line that says how to enable the git hooks later can
# be pasted as it is printed. A second install with an email doubles no hook,
# every hook starts from its path, the self-check is healthy, and a line the
# user added to CLAUDE.md is kept under "## Local".
EMAIL='' install "space user" "$T/space user/.claude/"
[ "$RC" -eq 0 ] || fail "the install into a HOME with a space failed" "$H/err"
grep -qxF "[install][warn] no email for CLAUDE.md: set USER_EMAIL or git config --global user.email, then run the installer again" "$H/err" ||
  fail "no warning about the missing email" "$H/err"
grep -qxF 'Identity: Test User.' "$H/.claude/CLAUDE.md" || fail "empty email brackets"
cmd="$(sed -n 's/^\[install\] git: global hooks not enabled (enable later: \(.*\))$/\1/p' "$H/out")"
[ -n "$cmd" ] || fail "no line saying how to enable the git hooks" "$H/out"
GIT_CONFIG_GLOBAL="$H/.gitconfig" bash -c "$cmd"
[ "$(git config --file "$H/.gitconfig" core.hooksPath)" = "$H/.claude/git-hooks" ] ||
  fail "the pasted line set another hooksPath: $cmd"
echo "- Merges: ask first" >>"$H/.claude/CLAUDE.md"
install "space user"
[ "$RC" -eq 0 ] || fail "a second install into a HOME with a space failed" "$H/err"
[ "$(sed -n '/^## Local$/,$p' "$H/.claude/CLAUDE.md")" = "$(printf '## Local\n\n- Merges: ask first')" ] ||
  fail "the line the user added is not kept under ## Local" "$H/.claude/CLAUDE.md"
grep -qF "CLAUDE.md: kept 1 line of yours" "$H/err" || fail "the kept line is not named" "$H/err"
HOME="$H" CLAUDE_HOME="$H/.claude" GIT_CONFIG_GLOBAL="$H/.gitconfig" XDG_CONFIG_HOME="$H/.config" \
  PIPELINEKIT_STATE_DIR="$H/state" python3 "$H/.claude/skills/kit/check.py" --no-remote >"$H/check" 2>&1 &&
  ! grep -qE '\[(warn|fail)\]' "$H/check" && grep -qxF "Result: healthy" "$H/check" ||
  fail "the self-check is not healthy in a HOME with a space" "$H/check"
HOME="$H" python3 -I - "$H/.claude" "$REPO_ROOT/claude/config/settings.template.json" <<'PY' ||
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
  fail "the hooks in a HOME with a space are wired wrong"

# An upgrade: earlier versions wired bash-guard.py 13 times, each with an `if`
# pattern. The next install leaves the one entry that has none, keeps the
# user's own hook, and the self-check finds the new entry wired.
python3 -I - "$H/.claude" <<'PY'
import json, sys
path = sys.argv[1] + "/settings.json"
d = json.load(open(path))
old = [("git", "git"), ("docker", "docker"), ("docker", "podman"), ("fetch", "curl"), ("fetch", "wget")]
old += [("sql", p) for p in ("psql", "mysql", "mariadb", "sqlite3")]
old += [("wait", w) for w in ("sleep", "while", "until", "for")]
entries = [{"type": "command", "command": "echo mine", "if": "Bash(git *)"}]
for args in old:
    e = {"type": "command", "command": sys.argv[1] + "/hooks/bash-guard.py", "args": list(args), "timeout": 15, "if": f"Bash({args[1]} *)"}
    entries.append(e)
(group,) = [g for g in d["hooks"]["PreToolUse"] if g["matcher"] == "Bash"]
group["hooks"] = entries
json.dump(d, open(path, "w"))
PY
HOME="$H" CLAUDE_HOME="$H/.claude" GIT_CONFIG_GLOBAL="$H/.gitconfig" XDG_CONFIG_HOME="$H/.config" \
  PIPELINEKIT_STATE_DIR="$H/state" python3 "$H/.claude/skills/kit/check.py" --quick --no-remote >"$H/check" 2>&1 || true
grep -qF "kit hook no longer wired: PreToolUse Bash -> bash-guard.py" "$H/check" ||
  fail "the self-check does not name the missing bash-guard.py entry" "$H/check"
install "space user"
[ "$RC" -eq 0 ] || fail "the upgrade failed" "$H/err"
if grep -F 'removed hook entry' "$H/out"; then fail "named an old default"; fi
python3 -I - "$H/.claude" <<'PY' || fail "the upgrade left old bash-guard.py entries"
import json, sys
d = json.load(open(sys.argv[1] + "/settings.json"))
hs = [h for g in d["hooks"]["PreToolUse"] if g["matcher"] == "Bash" for h in g["hooks"]]
mine, guard = hs
assert mine["command"] == "echo mine" and mine["if"] == "Bash(git *)", mine
assert guard["command"].endswith("/hooks/bash-guard.py") and guard["args"] == [] and "if" not in guard, guard
PY
HOME="$H" CLAUDE_HOME="$H/.claude" GIT_CONFIG_GLOBAL="$H/.gitconfig" XDG_CONFIG_HOME="$H/.config" \
  PIPELINEKIT_STATE_DIR="$H/state" python3 "$H/.claude/skills/kit/check.py" --no-remote >"$H/check" 2>&1 &&
  grep -qxF "Result: healthy" "$H/check" || fail "the self-check is not healthy after the upgrade" "$H/check"

# settings.json that is not valid JSON stops the install while it still names a
# retired hook: the script stays until a later install has replaced the entry.
seed retired; H="$T/retired" OLD="$T/retired/.claude/hooks/post-edit-format.sh"
mkdir -p "$H/.claude/hooks"
c="$(git -C "$REPO_ROOT" rev-list -1 --all -- claude/hooks/post-edit-format.sh)"
git -C "$REPO_ROOT" show "$c^:claude/hooks/post-edit-format.sh" >"$OLD"
wired="{\"hooks\": {\"PostToolUse\": [{\"hooks\": [{\"type\": \"command\", \"command\": \"$OLD\"}]}]}}"
printf '%s,\n' "$wired" >"$H/.claude/settings.json"
install retired
[ "$RC" -ne 0 ] || fail "an install over an invalid settings.json went on"
grep -qF 'settings.json is not valid JSON' "$H/err" || fail "the invalid settings.json is not named" "$H/err"
[ -f "$OLD" ] || fail "a stopped install removed a hook that settings.json still names"
printf '%s\n' "$wired" >"$H/.claude/settings.json"
install retired
[ "$RC" -eq 0 ] || fail "the install failed after settings.json was repaired" "$H/err"
[ ! -e "$OLD" ] || fail "the retired hook is still there"
if grep -qF 'post-edit-format.sh' "$H/.claude/settings.json"; then
  fail "settings.json still names the retired hook"
fi

# The cases below came from test_install.sh, which installs with this identity.
export USER_NAME="Test User" USER_EMAIL="test@example.com"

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
  { echo "test_install_edges: unexpected backup name ${B[0]##*/}" >&2; exit 1; }
grep -qx "my own design notes" "${B[0]}/SKILL.md"
grep -qxF "[install] kept your own frontend-design skill in ${B[0]}" "$FH/out"
fd_install
[ "$(fd_backups)" -eq 1 ]
if grep -qF 'kept your own' "$FH/out"; then
  echo "test_install_edges: a second install backed up the kit's own copy" >&2; exit 1
fi

# (b) The kit's own copy, edited after the install: replaced, no backup.
fd_home b
fd_install
echo "my edit" >>"$FH/.claude/skills/frontend-design/SKILL.md"
fd_install
[ "$(fd_backups)" -eq 0 ]
fd_is_kit

# A listed file with no usable digest cannot be compared safely.
echo "another edit" >>"$FH/.claude/skills/deploy/SKILL.md"
python3 - "$FH/.claude/pipelinekit/manifest.json" <<'PYTHON'
import json, sys
m = json.load(open(sys.argv[1]))
m["files"]["skills/deploy/SKILL.md"] = ""
json.dump(m, open(sys.argv[1], "w"))
PYTHON
if fd_install; then fail "accepted an unusable skill digest"; fi
grep -qF 'cannot compare skills/deploy/SKILL.md' "$FH/out" || fail "missing comparison error" "$FH/out"
grep -qxF 'another edit' "$FH/.claude/skills/deploy/SKILL.md" || fail "lost the edit"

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
fd_install || { echo "test_install_edges: install failed with a damaged manifest" >&2; cat "$FH/out" >&2; exit 1; }
[ "$(fd_backups)" -eq 1 ]
B=("$FH"/.claude/pipelinekit/backup/*)
grep -qx "mine" "${B[0]}/SKILL.md"
fd_is_kit

# (f) A hand-made folder and a manifest whose skills entry is not a list: backed up.
fd_home f
mkdir -p "$FH/.claude/skills/frontend-design" "$FH/.claude/pipelinekit"
echo "mine as well" >"$FH/.claude/skills/frontend-design/SKILL.md"
echo '{"skills": "frontend-design"}' >"$FH/.claude/pipelinekit/manifest.json"
fd_install || { echo "test_install_edges: install failed with a misshapen manifest" >&2; cat "$FH/out" >&2; exit 1; }
[ "$(fd_backups)" -eq 1 ]
B=("$FH"/.claude/pipelinekit/backup/*)
grep -qx "mine as well" "${B[0]}/SKILL.md"
fd_is_kit

# (g) A file of that name: moved to a backup, also once the manifest lists the skill.
fd_home g
echo "a file, not a skill" >"$FH/.claude/skills/frontend-design"
fd_install || { echo "test_install_edges: install failed with a file in place of the skill" >&2; cat "$FH/out" >&2; exit 1; }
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
      echo "test_install_edges: a stopped install left $p" >&2; exit 1
    fi
  done
  if [ -d "$FH/.claude/pipelinekit/backup" ] && [ -z "$(ls -A "$FH/.claude/pipelinekit/backup")" ]; then
    echo "test_install_edges: a stopped install left an empty backup folder" >&2; exit 1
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
    echo "test_install_edges: install went on with an own folder it could not move" >&2; exit 1
  fi
  if ! grep -qxF "[install][error] could not move your own skills/frontend-design to $FH/.claude/pipelinekit/backup. It is untouched and nothing of the kit was copied. Move or rename it yourself, then run the installer again." "$FH/err"; then
    echo "test_install_edges: no line saying the own folder could not be moved" >&2; cat "$FH/err" >&2; exit 1
  fi
  if grep -qF "$1:" "$FH/err"; then
    echo "test_install_edges: the raw $1 error was shown" >&2; cat "$FH/err" >&2; exit 1
  fi
  if [ "$(ls -A "$own")" != "SKILL.md" ] || [ "$(cat "$own/SKILL.md")" != "my own, kept" ]; then
    echo "test_install_edges: the own folder changed" >&2; exit 1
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
fd_install || { echo "test_install_edges: install failed with a broken manifest" >&2; cat "$FH/out" >&2; exit 1; }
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
  fd_install || { echo "test_install_edges: install failed with the kit's own kit-judge.md ($c)" >&2; cat "$FH/out" >&2; exit 1; }
  [ "$(fd_backups)" -eq 0 ]
  if grep -qF 'kept your own' "$FH/out"; then
    echo "test_install_edges: a copy of the kit's own kit-judge.md was backed up ($c)" >&2; exit 1
  fi
  cmp "$REPO_ROOT/claude/agents/kit-judge.md" "$FH/.claude/agents/kit-judge.md"
done
# Home k again: the manifest lists kit-builder.md, which is now a hard link to a
# file outside the home. The install replaces the link and never writes through it.
FH="$T/fd-k"
echo outside >"$T/hl-outside.md"
rm "$FH/.claude/agents/kit-builder.md"
ln "$T/hl-outside.md" "$FH/.claude/agents/kit-builder.md"
fd_install || { echo "test_install_edges: install failed with a hard-linked agent" >&2; cat "$FH/out" >&2; exit 1; }
if [ "$(cat "$T/hl-outside.md")" != "outside" ]; then
  echo "test_install_edges: the install wrote through a hard link to a file outside" >&2; exit 1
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
  echo "test_install_edges: install went on with an own agent it could not move" >&2; exit 1
fi
if [ "$(cat "$FH/err")" != "[install][error] could not move your own agents/kit-judge.md to $FH/.claude/pipelinekit/backup. It is untouched and nothing of the kit was copied. Move or rename it yourself, then run the installer again." ]; then
  echo "test_install_edges: stderr is not the one line about the own agent" >&2; cat "$FH/err" >&2; exit 1
fi
# The line is true: no hook, skill or other agent of the kit was copied.
if [ -n "$(find "$FH/.claude/hooks" "$FH/.claude/git-hooks" "$FH/.claude/skills" "$FH/.claude/config" -mindepth 1 2>/dev/null)" ] ||
  [ "$(ls -A "$FH/.claude/agents")" != "kit-judge.md" ]; then
  echo "test_install_edges: kit files were copied before the install stopped" >&2; exit 1
fi
if grep -qE '(mkdir|mv):' "$FH/err"; then
  echo "test_install_edges: the raw mkdir or mv error was shown" >&2; cat "$FH/err" >&2; exit 1
fi
[ "$(cat "$FH/.claude/agents/kit-judge.md")" = "my own judge, kept" ]
test -f "$FH/.claude/pipelinekit/backup"
nothing_copied

# (n) A folder named kit-planner.md holding one file: moved to a backup with its
# file, and the kit's file is installed.
fd_home n
mkdir -p "$FH/.claude/agents/kit-planner.md"
echo "inside" >"$FH/.claude/agents/kit-planner.md/note.txt"
fd_install || { echo "test_install_edges: install failed with a folder in place of an agent" >&2; cat "$FH/out" >&2; exit 1; }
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
fd_install || { echo "test_install_edges: install failed with a folder in place of a listed agent" >&2; cat "$FH/out" >&2; exit 1; }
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
import hashlib, json, sys
m = json.load(open(sys.argv[1]))
m["files"]["skills/ship/old_helper.py"] = hashlib.sha256(b"old helper\n").hexdigest()
json.dump(m, open(sys.argv[1], "w"))
PY
fd_install || { echo "test_install_edges: install failed with own files in kit skills" >&2; cat "$FH/out" >&2; exit 1; }
grep -qxF "[install][warn] will replace edited skills/docs-writer/SKILL.md without a backup" "$FH/out" ||
  fail "missing warning for docs-writer" "$FH/out"
[ "$(fd_backups)" -eq 3 ] ||
  { echo "test_install_edges: expected 3 backups of own skill files" >&2; ls "$FH/.claude/pipelinekit/backup" >&2; exit 1; }
own_files() { (cd "$1" && find . \( -type f -o -type l \) | sort | tr '\n' ' '); }
for want in "docs-writer|./my-notes.md |1 file|my-notes.md" \
            "frontend-design|./examples/a.html ./examples/link.md |2 files|examples/a.html" \
            "kit|./tests/my_case.md |1 file|tests/my_case.md"; do
  IFS='|' read -r s files count first <<<"$want"
  B=("$FH"/.claude/pipelinekit/backup/skills-"$s"-*)
  [[ "${B[0]##*/}" =~ ^skills-$s-[0-9]{8}-[0-9]{6}$ ]] ||
    { echo "test_install_edges: unexpected backup name ${B[0]##*/}" >&2; exit 1; }
  [ "$(own_files "${B[0]}")" = "$files" ] ||
    { echo "test_install_edges: backup of skills/$s holds $(own_files "${B[0]}")" >&2; exit 1; }
  grep -qxF "[install] kept $count of your own from skills/$s in ${B[0]}" "$FH/out" ||
    { echo "test_install_edges: no line naming the backup of skills/$s" >&2; cat "$FH/out" >&2; exit 1; }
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
  echo "test_install_edges: a second install backed up kit skill files" >&2; exit 1
fi

# (p) A file in place of a kit skill folder, without a manifest: kept in a
# backup, and the skill is installed.
fd_home p
echo "not a skill" >"$FH/.claude/skills/mobile"
fd_install || { echo "test_install_edges: install failed with a file in place of a skill" >&2; cat "$FH/out" >&2; exit 1; }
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
  echo "test_install_edges: install went on with own skill files it could not keep" >&2; exit 1
fi
if [ "$(cat "$FH/err")" != "[install][error] could not copy your own files in skills/docs-writer to $FH/.claude/pipelinekit/backup. They are untouched and nothing of the kit was copied. Move them out of the folder yourself, then run the installer again." ]; then
  echo "test_install_edges: stderr is not the one line about the own skill files" >&2; cat "$FH/err" >&2; exit 1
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
fd_install || { echo "test_install_edges: install failed with an own folder put back" >&2; cat "$FH/out" >&2; exit 1; }
grep -qxF "[install][warn] will replace edited skills/frontend-design/SKILL.md without a backup" "$FH/out" ||
  fail "missing warning for frontend-design" "$FH/out"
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
    echo "test_install_edges: install went on with an own agent it could not move" >&2; exit 1
  fi
  grep -qxF "[install][error] could not move your own agents/kit-judge.md to $FH/.claude/pipelinekit/backup. It is untouched and nothing of the kit was copied. Move or rename it yourself, then run the installer again." "$FH/err" ||
    { echo "test_install_edges: no line about the own agent" >&2; cat "$FH/err" >&2; exit 1; }
  [ "$(cat "$FH/.claude/agents/kit-judge.md")" = "my own judge, kept" ]
  B=("$FH"/.claude/pipelinekit/backup/skills-frontend-design-*)
  [ "$(cat "${B[0]}/SKILL.md")" = "my own design" ]
  grep -qxF "[install] already moved skills/frontend-design to ${B[0]}" "$FH/err" ||
    fail "the failed agent backup did not name the earlier move" "$FH/err"
  test ! -e "$FH/.claude/skills/frontend-design"
  nothing_copied
fi

# Fail only the last move. Both earlier moves must be recoverable from stderr.
seed moves
mkdir -p "$T/moves/.claude"/{skills/frontend-design,agents} "$T/bin"
echo "my planner" >"$T/moves/.claude/agents/kit-planner.md"
echo "my judge" >"$T/moves/.claude/agents/kit-judge.md"
cat >"$T/bin/mv" <<'SH'
#!/bin/sh
case "$1" in */agents/kit-judge.md) exit 1 ;; esac
exec /bin/mv "$@"
SH
chmod +x "$T/bin/mv"
PATH="$T/bin:$PATH" install moves
[ "$RC" -ne 0 ] || fail "the install went on after the last move failed"
for rel in skills/frontend-design agents/kit-planner.md; do
  B=("$H/.claude/pipelinekit/backup/${rel/\//-}"-*)
  [ -e "${B[0]}" ] && grep -qxF "[install] already moved $rel to ${B[0]}" "$H/err" ||
    fail "the failed backup did not name the move of $rel" "$H/err"
done

# (t) An earlier install stopped before its manifest was written, and the kit's
# agent text changed since: the old copy is the kit's, so it is replaced
# without a backup and without the "kept your own" line.
fd_home t
mkdir -p "$FH/.claude/agents"
old_judge="$(git -C "$REPO_ROOT" log --format=%H -- claude/agents/kit-judge.md | tail -n 1)"
git -C "$REPO_ROOT" show "$old_judge:claude/agents/kit-judge.md" >"$FH/.claude/agents/kit-judge.md"
if cmp -s "$REPO_ROOT/claude/agents/kit-judge.md" "$FH/.claude/agents/kit-judge.md"; then
  echo "test_install_edges: no older kit-judge.md in the history to test with" >&2; exit 1
fi
fd_install || { echo "test_install_edges: install failed over an old kit agent" >&2; cat "$FH/out" >&2; exit 1; }
[ "$(fd_backups)" -eq 0 ]
if grep -qF 'kept your own' "$FH/out"; then
  echo "test_install_edges: the kit's own old agent was backed up as yours" >&2; exit 1
fi
cmp "$REPO_ROOT/claude/agents/kit-judge.md" "$FH/.claude/agents/kit-judge.md"

# Lines moved to "## Local" go into that section itself, before the first
# heading of the user's below it. What is there already keeps its place, a
# heading of the user's moves with its own lines, and a heading (or a
# "## Local") inside a code block is no section.
install headings
[ "$RC" -eq 0 ] || fail "the install for the headings case failed" "$H/err"
md="$H/.claude/CLAUDE.md"
cp "$md" "$T/kit.md"
# local_is <what is wrong otherwise>: CLAUDE.md is the kit's text, then
# "## Local" and stdin; and one more install changes and says nothing.
local_is() {
  { cat "$T/kit.md"; printf '\n## Local\n\n'; cat; } >"$T/want.md"
  diff -u "$T/want.md" "$md" >&2 || fail "$1"
  cp "$H/err" "$T/moved.err"
  install headings
  diff -u "$T/want.md" "$md" >&2 || fail "a second install changed CLAUDE.md: $1"
  if grep -qF 'CLAUDE.md: kept' "$H/err"; then fail "a second install named moved lines" "$H/err"; fi
}
# add <kit heading> <text>: put the text right under that heading.
add() {
  python3 -I - "$md" "$1" "$2" <<'PY'
import sys
path, head, new = sys.argv[1:]
text = open(path, encoding="utf-8").read()
assert text.count(head + "\n") == 1, head
open(path, "w", encoding="utf-8").write(text.replace(head + "\n", f"{head}\n\n{new}\n"))
PY
}
cat >"$T/local-start" <<'EOF'
Old rule

````md
## Not a heading
```
# nor this
## Local
````
#nor-this
EOF
cat >"$T/own-headings" <<'EOF'
### Detail
Detail rule

## My notes
Note
EOF
{ printf '\n## Local\n\n'; cat "$T/local-start"; echo; cat "$T/own-headings"; } >>"$md"
add '## Git' 'New rule'
install headings
[ "$RC" -eq 0 ] || fail "the install over the user's headings failed" "$H/err"
{ cat "$T/local-start"; printf '\nNew rule\n\n'; cat "$T/own-headings"; } |
  local_is "a moved line is not at the end of '## Local' itself"
grep -qF "it is now under '## Local'" "$T/moved.err" || fail "the moved line is not named" "$T/moved.err"
if grep -qF 'under a heading of your own' "$T/moved.err"; then
  fail "the warning speaks of a moved heading, and none moved" "$T/moved.err"
fi

# A heading of the user's among the kit's sections takes its lines along, to
# before the next heading of its rank; a line from a later kit section does not
# land under it. A code block above that shows a "## Local" is not the section.
add '## Git' $'## Team\nTeam rule'
add '## Directories' $'Folder rule\n\n```md\n## Local\n\nIn a block\n```'
install headings
[ "$RC" -eq 0 ] || fail "the install over a heading among the kit's failed" "$H/err"
local_is "a moved heading or code block is not where it belongs" <<EOF
$(cat "$T/local-start")

New rule

Folder rule

\`\`\`md
## Local

In a block
\`\`\`

### Detail
Detail rule

## Team
Team rule

## My notes
Note
EOF
grep -qF "Lines that were under a heading of your own moved with it and are still under it." "$T/moved.err" ||
  fail "no word that moved lines are under the user's heading" "$T/moved.err"

# A code block that is never closed in "## Local" does not take a moved line in.
{ cat "$T/kit.md"; printf '\n## Local\n\nOld rule\n\n```\n# open\n'; } >"$md"
add '## Git' 'New rule'
install headings
[ "$RC" -eq 0 ] || fail "the install over an open code block failed" "$H/err"
printf 'Old rule\n\nNew rule\n\n```\n# open\n' | local_is "a moved line is inside an open code block"

# An open fence above Local must not borrow a fence from a block below.
{ cat "$T/kit.md"; printf '\n```\n\n## Local\n\n```\nexample\n```\n'; } >"$md"
install headings
printf '```\nexample\n```\n\n```\n' | local_is "an open fence duplicated Local"

# The skills' path rewrite follows the copy at once: an install that stops later
# (here on a settings.json that is not JSON) leaves a skill that already names
# its home.
KB="$T/broken/kit"
mkdir -p "$KB" && printf '{' >"$KB/settings.json"
install broken "$KB"
[ "$RC" -ne 0 ] || fail "an install over a broken settings.json passed" "$H/out"
grep -qxF "allowed-tools: Bash(python3 $KB/skills/judge-loop/loop.py *), Bash(python3 $KB/skills/ship/ship_stack.py update *)" "$KB/skills/judge-loop/SKILL.md" ||
  fail "the stopped install left the skill naming ~/.claude" "$H/err"
grep -qF "Bash(python3 $KB/skills/judge-loop/loop.py status *), Bash(python3 $KB/skills/judge-loop/loop.py skip *)" "$KB/skills/ship/SKILL.md" ||
  fail "the stopped install left the ship skill naming ~/.claude" "$H/err"

echo "test_install_edges: PASS"
