#!/usr/bin/env bash
# Installer cases test_install.sh has no room for, each in a throwaway HOME:
# a planted module in the folder the installer starts from, a kit skill that
# is a link, an own file that cannot be backed up, a ~/.claude rule of the
# user's own in another CLAUDE_HOME, a skill of the user's own named like a kit
# skill, files an older install left at paths the kit no longer has, a
# CLAUDE_HOME that is a link, one with a space in its path (refused), and a
# HOME with a space in its path and no email.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
T="$(mktemp -d)"
trap 'chmod -R u+rw "$T" 2>/dev/null; rm -rf "$T"' EXIT
export GIT_CONFIG_NOSYSTEM=1
unset PIPELINEKIT_LOG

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
  [ ! -e "$H/.claude/pipelinekit" ] || fail "a stopped install left an empty pipelinekit folder"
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
if [ "${#gone[@]}" -ge 2 ]; then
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
fi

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
# every hook starts from its path, and the self-check is healthy.
EMAIL='' install "space user"
[ "$RC" -eq 0 ] || fail "the install into a HOME with a space failed" "$H/err"
grep -qxF "[install][warn] no email for CLAUDE.md: set USER_EMAIL or git config --global user.email, then run the installer again" "$H/err" ||
  fail "no warning about the missing email" "$H/err"
cmd="$(sed -n 's/^\[install\] git: global hooks not enabled (enable later: \(.*\))$/\1/p' "$H/out")"
[ -n "$cmd" ] || fail "no line saying how to enable the git hooks" "$H/out"
GIT_CONFIG_GLOBAL="$H/.gitconfig" bash -c "$cmd"
[ "$(git config --file "$H/.gitconfig" core.hooksPath)" = "$H/.claude/git-hooks" ] ||
  fail "the pasted line set another hooksPath: $cmd"
install "space user"
[ "$RC" -eq 0 ] || fail "a second install into a HOME with a space failed" "$H/err"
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

echo "test_install_edges: PASS"
