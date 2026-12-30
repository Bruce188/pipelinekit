#!/usr/bin/env bash
# scripts/cloud/setup.sh, the setup script of a cloud environment: a fresh HOME,
# a second run, a refused commit and push, and one clear line for a failed step
# with exit code 0, so the session still starts. No network: the kit comes from
# a local repository made of this checkout's files.
set -euo pipefail
# The script is for Linux containers: it needs flock and /proc.
[ "$(uname -s)" = Linux ] || { echo "SKIP test_cloud_setup: needs Linux"; exit 0; }
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SETUP="$REPO_ROOT/scripts/cloud/setup.sh"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
export HOME="$T/home" GIT_CONFIG_GLOBAL="$T/home/.gitconfig" GIT_CONFIG_NOSYSTEM=1
export XDG_CONFIG_HOME="$T/home/.config" TMPDIR="$T"
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.com GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.com
unset CLAUDE_HOME USER_NAME USER_EMAIL PIPELINEKIT_GIT_HOOKS PIPELINEKIT_STATE_DIR XDG_STATE_HOME \
  PIPELINEKIT_REF ALLOW_MAIN_PUSH GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR GIT_PREFIX
mkdir "$HOME"
fail() { echo "test_cloud_setup: $*" >&2; exit 1; }

# The kit as a remote: branch main and tag v9, and a branch from before the
# installer had the options the script needs.
K="$T/kit"
mkdir "$K"
(cd "$REPO_ROOT" && git ls-files -z -co --exclude-standard | tar --null -cf - -T - 2>/dev/null) | tar -xf - -C "$K"
git -C "$K" init -q -b main
git -C "$K" add -A
git -C "$K" commit -q --no-verify -m 'feat: kit'
git -C "$K" tag v9
FIRST="$(git -C "$K" rev-parse HEAD)"
git -C "$K" switch -q -c old
printf '#!/bin/sh\ntouch "$HOME/old-installer-ran"\n' >"$K/scripts/install.sh"
git -C "$K" commit -q --no-verify -am 'feat: old kit'
git -C "$K" switch -q main
export PIPELINEKIT_REPO="$K"

# run <args...>: the script as the environment starts it, from a folder that is
# no repository; its output in $OUT. It must end with 0 whatever happens.
run() {
  local rc=0
  OUT="$(cd "$T" && bash "$SETUP" "$@" </dev/null 2>&1)" || rc=$?
  [ "$rc" = 0 ] || fail "exit code $rc, the session would not start: $OUT"
}
# failed <step> <text>: one line, and it names the step and the reason.
failed() {
  [ "$(printf '%s\n' "$OUT" | wc -l)" -eq 1 ] || fail "not one line: $OUT"
  case "$OUT" in
    "pipelinekit setup: step \"$1\" failed: "*"$2"*"The session still starts"*) ;;
    *) fail "expected step \"$1\" and \"$2\", got: $OUT" ;;
  esac
}
fresh() { rm -rf "$HOME"; mkdir "$HOME"; }

# Clone can fail after Git has written HEAD but before it writes the index.
dest="$HOME/.local/share/pipelinekit"
# Signal the setup shell while its command has the log open.
mkdir "$T/signals"
cat >"$T/signals/timeout" <<'SH'
#!/usr/bin/env bash
shift 3
if [[ $2 == clone && $MODE != install || $1 == env && $MODE == install ]]; then
  case "$MODE" in
    pause)
      touch "$HOME/running"
      for ((i=0; i<400; i++)); do
        [ ! -e "$HOME/resume" ] || break
        sleep 0.05
      done
      [ -e "$HOME/resume" ] || exit 1
      mkdir -p "$5"
      touch "$HOME/done"
      exit 128 ;;
    disk) echo 'cp: No space left on device' >&2; echo 'fatal: checkout failed'; exit 128 ;;
    kill) "$@" && kill -KILL "$PPID" ;;
    *) kill -TERM "$PPID" ;;
  esac
else
  exec "$@"
fi
SH
chmod +x "$T/signals/timeout"
# Even if the log loses every byte, preserve Git's disk diagnostic.
disk_error() {
  fresh
  mkdir -p "$HOME/.local/state/pipelinekit"
  local device
  for device in /dev/null /dev/full; do
    printf '%s\n' '#!/bin/sh' "exec $(command -v tee) $device" >"$T/signals/tee"
    chmod +x "$T/signals/tee"
    MODE=disk PATH="$T/signals:$PATH" run main
    failed "get the kit" 'No space left'
    rm "$T/signals/tee"
  done
}

# A second run must detect the full disk before truncating the previous log.
full_again() {
  local log="$HOME/.local/state/pipelinekit/cloud-setup.log"
  local free
  for free in 0 4 16; do
    echo previous >"$log"
    printf '%s\n' '#!/bin/sh' "echo disk 100 100 $free 100% /" >"$T/signals/df"
    chmod +x "$T/signals/df"
    PATH="$T/signals:$PATH" run main
    failed "write the log" 'No space left'
    [ "$(cat "$log")" = previous ] || fail "lost the previous log"
  done
  rm "$T/signals/df"
  ln -sf /dev/null "$log"
  cat >"$T/signals/git" <<'SH'
#!/bin/bash
if [[ $3 == checkout ]]; then
  echo 'fatal: No space left on device' >&2
  exit 128
fi
exec "$REAL_GIT" "$@"
SH
  chmod +x "$T/signals/git"
  REAL_GIT="$(command -v git)" PATH="$T/signals:$PATH" run main
  failed "get the kit" 'No space left'
  rm "$T/signals/git"
}

wait_for() {
  local i
  for ((i=0; i<400; i++)); do
    [ ! -e "$1" ] || return 0
    sleep 0.05
  done
  fail "timeout waiting for $1"
}

# A clone outliving its shell must retain the lock until it stops writing.
overlap() {
  fresh
  MODE=pause PATH="$T/signals:$PATH" bash "$SETUP" main >/dev/null 2>&1 &
  local owner=$!
  wait_for "$HOME/running"
  run main
  local concurrent="$OUT"
  kill -KILL "$owner"
  wait "$owner" 2>/dev/null || :
  run main
  local orphan="$OUT"
  touch "$HOME/resume"
  wait_for "$HOME/done"
  # The writer signals just before exit. Wait for its output pipe to drain.
  flock -w 5 "$HOME/.local/state/pipelinekit" true || fail "stale setup lock"
  run main
  [[ "$OUT" == *" installed"* ]] || fail "$OUT"
  if compgen -G "$dest.clone.*" >/dev/null; then fail "orphan left staging files"; fi
  [[ "$concurrent" == *"another run is active"* ]] || fail "$concurrent"
  [[ "$orphan" == *"another run is active"* ]] || fail "$orphan"
}

stale() {
  fresh
  mkdir -p "$dest.clone.aaaaaaaa" "$dest.clone.bbbbbbbb"
  mkdir "$dest.clone.cccccccc"
  echo "$$" >"$dest.clone.cccccccc/.setup-owner"
  touch -d yesterday "$dest.clone.cccccccc/.setup-owner"
  echo "$$ 1" >"$dest.clone.aaaaaaaa/.setup-owner"
  touch -d yesterday "$dest.clone.bbbbbbbb"
  run nope
  [ ! -e "$dest.clone.aaaaaaaa" ] || fail "reused pid"
  [ ! -e "$dest.clone.cccccccc" ] || fail "reused legacy pid"
  [ ! -e "$dest.clone.bbbbbbbb" ] || fail "old ownerless staging"
}

partial() {
  fresh
  git clone -q --no-checkout "$K" "$dest"
  touch "$dest/.git/index.lock"
  head -c 35 "$K/README.md" >"$dest/README.md"
  echo mine >"$dest/extra"
  run main
  failed "get the kit" 'move the folder aside'
  [ "$(cat "$dest/extra")" = mine ] || fail "lost untracked file"
  rm "$dest/extra"
  run main
  [[ "$OUT" == *" installed"* ]] || fail "partial checkout: $OUT"
  cmp "$K/README.md" "$dest/README.md"
}

rendered() {
  for phrase in 'without a backup' 'conflicting ignored files'; do
    grep -q "$phrase" "$REPO_ROOT/documentation/projects.html" || fail "missing $phrase"
  done
}

download() {
  local remote
  for remote in "$K" ""; do
    fresh
    git init -q "$dest"
    touch "$dest/.git/objects/pack/tmp_pack_abcdef"
    git -C "$dest" remote add origin elsewhere
    run main
    failed "get the kit" "not a clone"
    git -C "$dest" remote remove origin
    [ -z "$remote" ] || git -C "$dest" remote add origin "$remote"
    echo mine >"$dest/mine.log"
    run main
    [[ "$OUT" == *failed* && $(cat "$dest/mine.log") == mine ]] || fail "$OUT"
    git -C "$dest" add -f mine.log
    rm "$dest/mine.log"
    run main
    [[ "$OUT" == *failed* && $(git -C "$dest" show :mine.log) == mine ]] || fail "$OUT"
    rm "$dest/.git/index"
    echo 'ref: refs/heads/.invalid' >"$dest/.git/HEAD"
    run main
    [[ "$OUT" == *" installed"* ]] || fail "$OUT"
  done
  fresh
  git init -q "$dest"
  git -C "$dest" remote add origin "$K"
  touch "$dest/.git/objects/pack/tmp_pack_abcdef"
  git -C "$dest" commit -qm 'feat: mine' --allow-empty
  git -C "$dest" update-ref refs/stash HEAD
  git -C "$dest" update-ref -d HEAD
  run main
  [[ "$OUT" == *failed* ]] && git -C "$dest" rev-parse --verify -q refs/stash >/dev/null || fail "$OUT"
}

killed_update() {
  local point pid i
  git -C "$K" switch -qc batch
  mkdir "$K/batch"
  for ((i=1000; i<3000; i++)); do echo new >"$K/batch/$i"; done
  echo changed >>"$K/README.md"
  git -C "$K" add README.md batch
  git -C "$K" commit -qm 'feat: batch'
  git -C "$K" switch -q main
  for point in 1001 1800 2700; do
    fresh
    git clone -q "$K" "$dest"
    setsid bash "$SETUP" batch >/dev/null 2>&1 &
    pid=$!
    while [ ! -e "$dest/batch/$point" ]; do
      kill -0 "$pid" 2>/dev/null || fail "missed checkout"
    done
    kill -KILL -- "-$pid"
    wait "$pid" 2>/dev/null || :
    [ -f "$dest/.git/index.lock" ] || fail "missed lock"
    if [ "$point" = 1001 ]; then
      # Keep an independent Git reader alive without the setup flock.
      mkfifo "$T/input"
      exec 8<>"$T/input"
      git -C "$dest" cat-file --batch <&8 >"$T/reader" &
      pid=$!
      echo HEAD >&8
      while [ ! -s "$T/reader" ]; do kill -0 "$pid" || fail "reader exited"; done
      run batch
      kill "$pid"
      wait "$pid" 2>/dev/null || :
      exec 8>&-
      failed "get the kit" "git process is active"
      [ -f "$dest/.git/index.lock" ] || fail "removed active lock"
    fi
    if [ "$point" = 1800 ]; then
      echo mine >"$dest/README.md"
      run batch
      failed "get the kit" "local changes"
      [ "$(cat "$dest/README.md")" = mine ] || fail "lost edit"
      cp "$K/README.md" "$dest/"
    fi
    run batch
    [[ "$OUT" == *" installed"* ]] || fail "$OUT"
    git -C "$dest" diff --exit-code origin/batch || fail "partial tree"
  done
}

# A full id pins the commit even when a tag has that name.
git -C "$K" tag "$FIRST" old
run "$FIRST"
[[ "$OUT" == *"(${FIRST:0:7}) installed"* ]] || fail "commit pin: $OUT"
git -C "$K" tag -d "$FIRST" >/dev/null
fresh
git -C "$K" tag origin/main old
run main
[[ "$OUT" == *"(${FIRST:0:7}) installed"* ]] || fail "branch selection: $OUT"
git -C "$K" tag -d origin/main >/dev/null
fresh

# A local tag is no evidence that the branch has been pushed.
git clone -q "$K" "$dest"
git -C "$dest" commit -qm 'feat: local' --allow-empty
git -C "$dest" tag mine
run main
failed "get the kit" 'local commits'
[ "$(git -C "$dest" rev-parse HEAD)" = "$(git -C "$dest" rev-parse mine)" ] || fail "reset local branch"
fresh

# A log left as a link must never truncate another file.
mkdir -p "$HOME/.local/state/pipelinekit"
echo mine >"$T/notes"
ln -s "$T/notes" "$HOME/.local/state/pipelinekit/cloud-setup.log"
run nope
[ "$(cat "$T/notes")" = mine ] || fail "truncated log link target"
fresh

disk_error
killed_update
download
overlap
full_again
stale
partial
rendered
for mode in clone install disk; do
  fresh
  MODE="$mode" PATH="$T/signals:$PATH" run main
  case "$mode" in
    clone) failed "get the kit" stopped ;;
    install) failed "install the kit" stopped ;;
    disk) failed "get the kit" 'No space left' ;;
  esac
  if [ "$mode" != disk ]; then
    grep -Fxq "$OUT" "$HOME/.local/state/pipelinekit/cloud-setup.log" || fail "stop missing from log"
  fi
done
fresh
MODE=kill PATH="$T/signals:$PATH" bash "$SETUP" main >/dev/null 2>&1 && fail "expected SIGKILL"
leftovers=("$dest".clone.*)
[ -d "${leftovers[0]}" ] || fail "kill missed the checkout"
mkdir "$dest.clone.abcdefgh" "$dest.clone.12345678"
echo "$$" >"$dest.clone.12345678/.setup-owner"
echo mine >"$dest.clone.abcdefgh/notes"
run main
[ ! -e "${leftovers[0]}" ] || fail "stale checkout survived"
[ -f "$dest.clone.abcdefgh/notes" ] || fail "unrelated folder removed"
[ -d "$dest.clone.12345678" ] || fail "active setup removed"
run nope
failed "get the kit" 'no branch'
[[ "$OUT" != *"without the kit"* ]] || fail "$OUT"

# A failed update must not run the installer or discard local work.
skill="$HOME/.claude/skills/kit/SKILL.md"
echo mine >"$skill"
git -C "$dest" commit -q --allow-empty --no-verify -m 'feat: local'
local_head="$(git -C "$dest" rev-parse HEAD)"
run main
failed "get the kit" 'local commit'
[ "$(git -C "$dest" rev-parse HEAD)" = "$local_head" ] || fail "lost commit"
[ "$(cat "$skill")" = mine ] || fail "installer ran"
fresh
git clone -q "$K" "$dest"
echo notes >>"$dest/.git/info/exclude"
echo mine >"$dest/notes"
git -C "$K" switch -qc incoming
echo new >"$K/notes"
git -C "$K" add notes
git -C "$K" commit -qm 'feat: track notes' --no-verify
git -C "$K" switch -q main
run incoming
failed "get the kit" ignored
[ "$(cat "$dest/notes")" = mine ] && [ ! -e "$HOME/.claude" ] || fail "lost ignored file"

# A checkout interrupted before Git populated the index. An edit, even
# among hundreds of missing files, must prevent automatic recovery.
fresh
git clone -q --no-checkout "$K" "$dest"
touch "$dest/.git/index.lock"
git -C "$K" archive HEAD claude | tar -xf - -C "$dest"
echo mine >"$dest/README.md"
run main
failed "get the kit" 'local changes'
[ "$(cat "$dest/README.md")" = mine ] && [ ! -e "$HOME/.claude" ] || fail "lost edit"
cp "$K/README.md" "$dest/"
run main
[[ "$OUT" == *" installed"* ]] || fail "killed checkout: $OUT"
# A finished clone with all files removed from the index is ambiguous.
git -C "$dest" read-tree --empty
rm "$dest/README.md"
run main
failed "get the kit" 'move the folder aside'
[ ! -e "$dest/README.md" ] || fail "replaced staged changes"
fresh
git clone -q "$K" "$dest"
echo mine >"$dest/untracked"
run main
failed "get the kit" 'move the folder aside'
[ "$(cat "$dest/untracked")" = mine ] || fail "lost untracked work"
rm "$dest/untracked"
rm -r "$dest/claude"
run main
failed "get the kit" 'local changes'
[ ! -e "$dest/claude" ] || fail "undid local deletions"
git -C "$dest" rm -qr .
run main
failed "get the kit" 'local changes'
[ ! -e "$dest/README.md" ] || fail "undid staged deletions"

mkdir "$T/fault"
export REAL_GIT
REAL_GIT="$(command -v git)"
cat >"$T/fault/git" <<'SH'
#!/usr/bin/env bash
if [ "$1" != clone ]; then exec "$REAL_GIT" "$@"; fi
"$REAL_GIT" clone --no-checkout "${@:2}" || exit 1
if [ "$FAULT" = killed ]; then kill -KILL "$$"; fi
echo 'fatal: No space left on device' >&2
exit 128
SH
chmod +x "$T/fault/git"
for fault in full killed leftover; do
  fresh
  if [ "$fault" = leftover ]; then
    git clone -q --no-checkout "$K" "$dest"
    touch "$dest/.git/index.lock"
    cp "$K/README.md" "$dest/"
  else
    FAULT="$fault" PATH="$T/fault:$PATH" run main
    if [ "$fault" = full ]; then
      failed "get the kit" 'No space left'
    else
      failed "get the kit" 'killed'
    fi
    [ ! -e "$dest" ] || fail "$fault left a checkout"
    [ -z "$(ls -A "${dest%/*}")" ] || fail "$fault left temporary files"
  fi
  run main
  case "$OUT" in *" installed"*) ;; *) fail "retry after $fault: $OUT" ;; esac
done
echo mine >"$dest/README.md"
run main
failed "get the kit" 'has local changes'
[ "$(cat "$dest/README.md")" = mine ] || fail "lost a local edit"
fresh

# ---------- failed steps ----------
run nope
failed "get the kit" 'no branch, tag or full commit id named nope'
[ ! -e "$HOME/.claude" ] || fail "something was installed"
run v9 # the clone of the failed run is no obstacle
case "$OUT" in *"v9 (${FIRST:0:7}) installed"*) ;; *) fail "after a failed run: $OUT" ;; esac
run '--upload-pack=x'
failed "read the version" 'not a version name'
fresh
PIPELINEKIT_REPO="$T/none" run main
failed "get the kit" 'none'
fresh
run old
failed "check the version" 'old'
[ ! -e "$HOME/old-installer-ran" ] || fail "an installer without the options was started"
fresh
mkdir -p "$HOME/.local/share/pipelinekit"
echo mine >"$HOME/.local/share/pipelinekit/notes"
run main
failed "get the kit" 'not a clone of'
[ "$(cat "$HOME/.local/share/pipelinekit/notes")" = mine ] || fail "a folder of the user was changed"
fresh
mkdir "$HOME/.claude"
echo '{ broken' >"$HOME/.claude/settings.json"
run main
failed "install the kit" 'not valid JSON'
fresh
git config --global core.hooksPath /elsewhere
run main
failed "switch on the git hooks" '/elsewhere'
fresh
printf 'x' >"$HOME/.local"
run main
failed "write the log" '.local'
mkdir "$T/bin"
for p in bash sh env git dirname mkdir cat sed tail tr cut date uname; do
  ln -s "$(command -v "$p")" "$T/bin/$p"
done
fresh
PATH="$T/bin" run main
failed "check the tools" 'python3'
for p in python3 flock tee; do ln -s "$(command -v "$p")" "$T/bin/$p"; done
PATH="$T/bin" run main
failed "check the tools" timeout

# ---------- a fresh machine ----------
fresh
start=$SECONDS
run main
[ $((SECONDS - start)) -lt 300 ] || fail "took $((SECONDS - start)) s"
[ "$(printf '%s\n' "$OUT" | wc -l)" -eq 1 ] || fail "not one line: $OUT"
case "$OUT" in
  "pipelinekit setup: main (${FIRST:0:7}) installed"*"git hooks on"*) ;;
  *) fail "last line: $OUT" ;;
esac
for f in CLAUDE.md settings.json skills/kit/SKILL.md agents/kit-judge.md git-hooks/commit-msg; do
  [ -f "$HOME/.claude/$f" ] || fail "$f is missing"
done
[ ! -e "$HOME/.claude.json" ] || fail "serena was registered"

# ---------- a second run ----------
listing() { (cd "$HOME" && find . -type f -not -path './.local/*' | LC_ALL=C sort); }
listing >"$T/before"
cp "$HOME/.claude/settings.json" "$T/settings.before"
echo edited >>"$HOME/.claude/skills/kit/SKILL.md"
sleep 1 # another stamp for a backup, if one is made
run main
case "$OUT" in *" installed"*) ;; *) fail "second run: $OUT" ;; esac
cmp "$K/claude/skills/kit/SKILL.md" "$HOME/.claude/skills/kit/SKILL.md" || fail "skill not replaced"
grep -q 'without a backup' "$REPO_ROOT/docs-source/projects.md" || fail "missing overwrite warning"
listing | diff "$T/before" - || fail "the second run left other files"
cmp "$T/settings.before" "$HOME/.claude/settings.json" || fail "settings.json changed"
[ "$(git config --global --get-all core.hooksPath | wc -l)" -eq 1 ] || fail "hooksPath set twice"

# ---------- a newer commit, a tag, a commit id ----------
echo new >"$K/NEW"
git -C "$K" add NEW
git -C "$K" commit -q --no-verify -m 'feat: newer'
NEXT="$(git -C "$K" rev-parse HEAD)"
run main
case "$OUT" in *"main (${NEXT:0:7})"*) ;; *) fail "not the newer commit: $OUT" ;; esac
run v9
case "$OUT" in *"v9 (${FIRST:0:7})"*) ;; *) fail "not the tag: $OUT" ;; esac
run "$NEXT"
case "$OUT" in *"(${NEXT:0:7})"*) ;; *) fail "not the commit: $OUT" ;; esac
PIPELINEKIT_REF=v9 run
case "$OUT" in *"v9 (${FIRST:0:7})"*) ;; *) fail "PIPELINEKIT_REF not read: $OUT" ;; esac
run
case "$OUT" in *"main (${NEXT:0:7})"*) ;; *) fail "not the default the script names: $OUT" ;; esac
grep -q '^DEFAULT_REF=main ' "$SETUP" || fail "the default version is not named at the top"

# ---------- the rules hold ----------
git init -q --bare "$T/remote.git"
git init -q -b main "$T/work"
cd "$T/work"
git remote add origin "$T/remote.git"
echo a >a
git add a
if git commit -q -m 'changed some stuff' 2>"$T/err"; then fail "a bad commit message went through"; fi
grep -q 'commit-msg.format' "$T/err" || fail "$(cat "$T/err")"
git commit -q -m 'feat: add a'
if git push -q origin main 2>"$T/err"; then fail "a push to main went through"; fi
grep -q 'pre-push.protected-branch' "$T/err" || fail "$(cat "$T/err")"
[ -z "$(git -C "$T/remote.git" for-each-ref)" ] || fail "main is on the remote"
git push -q origin main:refs/heads/feat/a 2>"$T/err" || fail "$(cat "$T/err")"
cd "$T"

# ---------- the text to paste, as the docs page shows it ----------
PAGE="$REPO_ROOT/docs-source/projects.md"
sed -n '/^<!-- setup-script -->$/,/^```$/p' "$PAGE" | sed '1,/^```bash$/d;/^```$/d' >"$T/paste.sh"
grep -q 'scripts/cloud/setup.sh' "$T/paste.sh" || fail "no text to paste in $PAGE"
mkdir "$T/fake"
cat >"$T/fake/curl" <<'SH'
#!/usr/bin/env bash
[ -z "${NO_NET:-}" ] || { echo 'curl: (22) 404' >&2; exit 22; }
[[ " $* " == *" --max-time 10 "* ]] || exit 28
while [ $# -gt 0 ]; do case "$1" in -o) out=$2; shift ;; https://*) url=$1 ;; esac; shift; done
[[ "$out" == "$TMPDIR/"* && -f "$out" && ! -L "$out" ]] || exit 23
case "$url" in https://raw.githubusercontent.com/Bruce188/pipelinekit/main/scripts/cloud/setup.sh) cp "$SETUP" "$out" ;; *) exit 22 ;; esac
SH
chmod +x "$T/fake/curl"
export SETUP
fresh
OUT="$(PATH="$T/fake:$PATH" bash "$T/paste.sh" 2>&1)" || fail "the pasted text ended with $?"
case "$OUT" in *"main (${NEXT:0:7}) installed"*) ;; *) fail "pasted text: $OUT" ;; esac
OUT="$(NO_NET=1 PATH="$T/fake:$PATH" bash "$T/paste.sh" 2>/dev/null)" || fail "no network: ended with $?"
failed "download the setup script" ''
if grep -niE 'token|secret|password|api_?key' "$SETUP" "$T/paste.sh"; then fail "a secret is mentioned"; fi
python3 "$REPO_ROOT/tests/cloud_recovery.py"
echo "test_cloud_setup: OK"
