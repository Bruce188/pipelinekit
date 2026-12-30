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
KIT_DIR="${HOME}/.local/share/pipelinekit"
LOG="${HOME}/.local/state/pipelinekit/cloud-setup.log"
STEP="start"
SAID=""
SAVED=""
STAGING=""
LOG_READY=""
DIAGNOSTIC=""
shopt -s lastpipe
# A signal can arrive while limited has redirected stdout into the log.
exec 3>&1

say() {
  SAID=1
  printf 'pipelinekit setup: %s%s\n' "$*" "${SAVED:+. Saved possible edits in $SAVED}" >&3
}

disk_full() {
  df -Pk "${HOME}" 2>/dev/null | awk 'END {exit ! (NF && $4 ~ /^-?[0-9]+$/ && $4 <= 16)}' 2>/dev/null
}

# fail <reason>: the one line of a failed step.
fail() {
  local reason
  reason="$(printf '%s' "$1" | tr -s '[:cntrl:]' ' ' | cut -c1-300)"
  if disk_full || { [ -n "${LOG_READY}" ] && [ -f "${LOG}" ] &&
    grep -qi 'No space left on device' "${LOG}" 2>/dev/null; }; then
    reason="No space left on device"
  fi
  say "step \"${STEP}\" failed: ${reason:-no reason given}. The session still starts. Run /kit to check any existing install. Log: ${LOG}"
  exit 0
}

# Whatever ends the script, the session starts and one line was printed.
finish() {
  trap '' HUP INT TERM
  if [ -n "${STAGING}" ]; then rm -rf -- "${STAGING}" 2>>"${LOG}"; fi
  if [ -z "${SAID}" ]; then
    local message="step \"${STEP}\" failed: it was stopped. The session still starts. Log: ${LOG}"
    say "${message}"
    printf 'pipelinekit setup: %s\n' "${message}" >>"${LOG}" 2>/dev/null
  fi
  exit 0
}

# limited <seconds> <command...>: its output goes to the log, its input is empty.
limited() {
  local seconds=$1
  shift
  if command -v timeout >/dev/null 2>&1; then
    set -- timeout -k 5 "${seconds}" "$@"
  fi
  capture "$@"
}

# Drain the pipe even when tee cannot write. Keep the most useful line
# in this shell (lastpipe), with disk errors taking priority over later errors.
capture() {
  local line last=""
  local -a status
  DIAGNOSTIC=""
  "$@" </dev/null 2>&1 | tee -a "${LOG}" 2>&1 | while IFS= read -r line || [[ -n $line ]]; do
    last=$line
    case "$line" in
      *"No space left on device"*) DIAGNOSTIC="No space left on device" ;;
      *) if [[ $DIAGNOSTIC != "No space left on device" && $line =~ ^(fatal:|error:|\[install\]\[error\]|[[:space:]]*\[fail\]) ]]; then
           DIAGNOSTIC=$line
         fi ;;
    esac
  done
  status=("${PIPESTATUS[@]}")
  [[ $DIAGNOSTIC != "No space left on device" ]] || fail "$DIAGNOSTIC"
  DIAGNOSTIC=${DIAGNOSTIC:-$last}
  return "${status[0]}"
}

why() {
  if [ "$1" = 137 ]; then
    echo "the command was killed"
    return
  fi
  if [ "$1" = 124 ]; then
    echo "it took longer than $2 seconds"
    return
  fi
  echo "${DIAGNOSTIC:-exit code $1}"
}

kit_git() { git -C "${KIT_DIR}" "$@" 2>>"${LOG}"; }

# Linux start ticks (field 22). The process name can itself contain spaces.
start_ticks() {
  local fields
  fields="$(cat "/proc/$1/stat" 2>/dev/null)" || return 1
  awk '$1 != "Z" {print $20}' <<<"${fields##*) }"
}

clean_staging() {
  local dir pid started modified current boot hz
  for dir in "${KIT_DIR}".clone.????????; do
    [ -d "${dir}" ] && [ ! -L "${dir}" ] || continue
    pid="" started=""
    if [ -f "${dir}/.setup-owner" ] && [ ! -L "${dir}/.setup-owner" ]; then
      read -r pid started <"${dir}/.setup-owner" || :
    fi
    if [[ "${pid}" =~ ^[1-9][0-9]*$ ]]; then
      if kill -0 "${pid}" 2>/dev/null; then
        current="$(start_ticks "${pid}")" || continue
        if [ -n "${started}" ]; then
          [ "${current}" != "${started}" ] || continue
        elif [ -n "${current}" ]; then
          # A legacy pid alone is stale only if it started after the marker.
          modified="$(stat -c %Y "${dir}/.setup-owner")" || continue
          boot="$(awk '/^btime / {print $2}' /proc/stat)" || continue
          hz="$(getconf CLK_TCK)" || continue
          (( boot + current / hz > modified )) || continue
        fi
      fi
    else
      # Killed between mktemp and writing the marker. Leave unrelated files alone.
      modified="$(stat -c %Y "${dir}")" || continue
      (( $(date +%s) - modified >= 600 )) || continue
      [ ! -s "${dir}/.setup-owner" ] || continue
      rm -f -- "${dir}/.setup-owner" 2>>"${LOG}"
      rmdir -- "${dir}" 2>>"${LOG}"
      continue
    fi
    rm -rf -- "${dir}" 2>>"${LOG}"
  done
}

stage() {
  STAGING="$(mktemp -d "${KIT_DIR}.clone.XXXXXXXX" 2>>"${LOG}")" ||
    fail "cannot create a temporary checkout"
  printf '%s %s\n' "$$" "$(start_ticks "$$")" 2>>"${LOG}" >"${STAGING}/.setup-owner" || fail "cannot mark temporary checkout"
}

# A killed first checkout leaves the index lock before publishing the index.
# An empty published index could instead be staged deletions. Never replace it.
interrupted_clone() {
  local history extra path file size
  [ -f "${KIT_DIR}/.git/index.lock" ] && [ ! -e "${KIT_DIR}/.git/index" ] || return 1
  history="$(kit_git reflog show --format='%H %gs' HEAD)" || return 1
  [[ "${history}" != *$'\n'* && "${history}" == "$(kit_git rev-parse HEAD) clone: from "* ]] || return 1
  local -x GIT_INDEX_FILE="${STAGING}/index"
  kit_git read-tree HEAD || return 1
  extra="$(kit_git ls-files --others)" || return 1
  [ -z "${extra}" ] || return 1

  # Apart from missing paths, allow only a truncated prefix of a tracked file.
  kit_git diff --name-only -z --diff-filter=d HEAD -- >"${STAGING}/changed" || return 1
  while IFS= read -r -d '' path; do
    file="${KIT_DIR}/${path}"
    [ -f "${file}" ] && [ ! -L "${file}" ] || return 1
    kit_git cat-file blob "HEAD:${path}" >"${STAGING}/original" || return 1
    size="$(stat -c %s "${file}")" || return 1
    [ "${size}" -lt "$(stat -c %s "${STAGING}/original")" ] || return 1
    cmp -s -n "${size}" "${file}" "${STAGING}/original" || return 1
  done <"${STAGING}/changed"
}

# A direct clone killed during transfer can lack even remote.origin.url.
# Require the temporary pack and an otherwise empty, unborn repository.
interrupted_download() {
  local dir="${KIT_DIR}/.git" entries refs types remotes
  [ ! -e "$dir/index" ] && [ ! -e "$dir/index.lock" ] || return 1
  compgen -G "$dir/objects/pack/tmp_pack_*" >/dev/null || return 1
  entries="$(find "$KIT_DIR" -mindepth 1 -maxdepth 1 ! -name .git -print -quit)" || return 1
  [ -z "$entries" ] || return 1
  grep -Fxq 'ref: refs/heads/.invalid' "$dir/HEAD" || kit_git symbolic-ref -q HEAD >/dev/null || return 1
  remotes="$(kit_git remote)" || return 1
  [[ -z $remotes || $remotes == origin ]] || return 1
  refs="$(kit_git for-each-ref)" || return 1
  [ -z "$refs" ] || return 1
  types="$(kit_git cat-file --batch-all-objects --batch-check='%(objecttype)')" || return 1
  [[ $types != *commit* ]]
}

# The state directory flock is held. A separate Git invocation can still
# own index.lock. Check Linux process state before touching a partial tree.
checkout_record() {
  local error
  error="$(python3 - "$KIT_DIR" "$@" 2>>"$LOG" <<'PY'
import hashlib
import os
from pathlib import Path
import stat
import subprocess
import sys
import time

root = Path(sys.argv[1]).resolve()
os.chdir(root)
lock = Path(".git/index.lock")
journal = Path(".git/pipelinekit-checkout")

saved = False

def refuse(reason="has local changes"):
    print(reason, file=sys.stderr if saved else sys.stdout)
    sys.exit(1)

def inside(path):
    return path == root or root in path.parents

action = sys.argv[2]

def git(*args, data=None):
    return subprocess.check_output(["git", "--no-optional-locks", *args], input=data)

def sync_dir(path):
    fd = os.open(path, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

def parents(path):
    while b"/" in path:
        path = path.rsplit(b"/", 1)[0]
        yield path

def folded(path):
    return os.fsdecode(path).casefold()

def guard(paths, others):
    if not others:
        return
    files = {folded(p) for p in paths}
    dirs = {folded(d) for p in paths for d in parents(p)}
    occupied = files | dirs
    for path in others:
        if (folded(path) in occupied or
                any(folded(d) in files for d in parents(path))):
            refuse("ignored files may be overwritten")

def ref_locks(branch):
    locks = [Path(".git/HEAD.lock"), Path(".git/config.lock")]
    if branch:
        ref = "refs/heads/" + os.fsdecode(branch)
        git("check-ref-format", ref)
        locks.append(Path(".git", ref + ".lock"))
    return locks

if action == "begin":
    branch = os.fsencode(sys.argv[4])
    if any(os.path.lexists(p) for p in ref_locks(branch)):
        refuse("git reference or config is locked")
    old = git("rev-parse", "HEAD").strip()
    new = git("rev-parse", sys.argv[3] + "^{commit}").strip()
    others = git("ls-files", "-z", "--others")
    if others:
        guard(git("ls-tree", "-rz", "--name-only", new).split(b"\0")[:-1],
              others.split(b"\0")[:-1])
    # A leading slash cannot occur in a Git path. Keep the legacy record
    # readable and reserve a unique sibling for any ambiguous short writes.
    suffix = b"/" + os.urandom(12).hex().encode()
    tmp = journal.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    with tmp.open("xb") as stream:
        stream.write(b"\0".join((old, new, suffix, b"/" + branch, others)))
        stream.flush()
        os.fsync(stream.fileno())
    tmp.replace(journal)
    sync_dir(journal.parent)
    sys.exit(0)

# Snapshot the inode before checking /proc. Never unlink a replacement.
record = journal.read_bytes().split(b"\0") if journal.exists() else None
locks = [lock]
if record:
    old, new, *protected = record
    suffix = old
    if protected[0].startswith(b"/"):
        suffix = protected.pop(0)[1:]
        branch = protected.pop(0)
        if not branch.startswith(b"/"):
            refuse()
        locks.extend(ref_locks(branch[1:]))
stale = {p: p.lstat() for p in locks if os.path.lexists(p)}
if not Path("/proc/self/fd").is_dir():
    refuse("cannot check for active git processes")

def uses_checkout(process):
    name = (process / "comm").read_text().strip()
    if name != "git" and not name.startswith("git-"):
        return False
    cwd = (process / "cwd").readlink()
    args = (process / "cmdline").read_bytes().split(b"\0")
    env = (process / "environ").read_bytes().split(b"\0")
    paths = [os.fsdecode(arg) for arg in args[1:] if arg and not arg.startswith(b"-")]
    paths.extend(os.fsdecode(item.split(b"=", 1)[1]) for item in env
                 if item.startswith((b"GIT_DIR=", b"GIT_WORK_TREE=")))
    return (inside(cwd) or any(inside((cwd / path).resolve()) for path in paths)
            or any(inside(fd.readlink()) for fd in (process / "fd").iterdir()))

# An exiting process is unreadable for a moment. One that stays unreadable
# belongs to someone else, so the repair must not go on.
deadline = time.monotonic() + 2
for process in Path("/proc").glob("[0-9]*"):
    while True:
        try:
            if uses_checkout(process):
                refuse("another git process is active")
        except (FileNotFoundError, ProcessLookupError):
            pass
        except PermissionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.02)
            continue
        break

if not record:
    # An interrupted first clone has its own validation below.
    sys.exit(0)

def tree(commit):
    result = {}
    for entry in git("ls-tree", "-rz", commit).split(b"\0")[:-1]:
        info, path = entry.split(b"\t", 1)
        mode, _, oid = info.split()
        result[path] = mode, oid
    return result

head = git("rev-parse", "HEAD").strip()
if head not in (old, new):
    refuse()
if not suffix or any(c not in b"0123456789abcdef" for c in suffix):
    refuse()
backup = root.with_name(root.name + ".saved." + suffix.decode())
if backup.is_symlink():
    refuse()

# The index can be either complete tree, regardless of lock presence.
# Never roll back staged user work or move a ref during repair.
before, after = tree(old), tree(new)
index = {}
for entry in git("ls-files", "--stage", "-z").split(b"\0")[:-1]:
    info, path = entry.split(b"\t", 1)
    mode, oid, stage = info.split()
    if stage != b"0":
        refuse()
    index[path] = mode, oid
if index not in (before, after):
    refuse()
target = before if head == old else after
changed = {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}
guard(changed, set(protected) - {b""})
remove, missing, ambiguous = [], [], []
dirs = {d for p in changed for d in parents(p)}

def leaf_mode(path):
    try:
        for parent in reversed(list(parents(path))):
            if not stat.S_ISDIR(os.lstat(parent).st_mode):
                # Only a validated leaf may stand in for a directory.
                if parent not in changed:
                    refuse()
                return None
        return os.lstat(path).st_mode
    except FileNotFoundError:
        return None

# Inspect leaves, never follow a link at a directory boundary. A directory
# occupying a former leaf is represented by its children in the other tree.
for path in sorted(changed):
    bits = leaf_mode(path)
    if bits is None or (stat.S_ISDIR(bits) and path in dirs):
        if path in target:
            missing.append(path)
        continue
    if stat.S_ISLNK(bits):
        mode, data = b"120000", os.readlink(path)
    elif stat.S_ISREG(bits):
        mode = b"100755" if bits & 0o100 else b"100644"
        with open(path, "rb") as stream:
            data = stream.read()
    else:
        refuse()
    oid = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest().encode()
    versions = {t[path] for t in (before, after) if path in t}
    if (mode, oid) == target.get(path):
        continue
    if (mode, oid) not in versions:
        if not stat.S_ISREG(bits) or not any(
                m != b"120000" and git("cat-file", "blob", obj).startswith(data)
                for m, obj in versions):
            refuse()
        ambiguous.append(path)
    remove.append(path)
    if path in target:
        missing.append(path)

# Save prefixes before unlinking anything. Hard links need no data blocks
# even on a full disk. A second interruption can reuse the same copies.
for path in ambiguous:
    dest = backup / os.fsdecode(path)
    folder = root.parent
    for part in dest.relative_to(root.parent).parts[:-1]:
        folder = folder / part
        if folder.is_symlink():
            refuse()
        folder.mkdir(mode=0o700, exist_ok=True)
        sync_dir(folder.parent)
    if os.path.lexists(dest):
        if not dest.is_symlink() and os.path.samefile(path, dest):
            sync_dir(dest.parent)
            continue
        dest = dest.with_name(dest.name + "." + os.urandom(8).hex())
    os.link(path, dest)
    sync_dir(dest.parent)
if backup.exists():
    saved = True
    print(backup, flush=True)

for path, snapshot in stale.items():
    if not os.path.samestat(snapshot, path.lstat()):
        refuse("git lock changed")
    path.unlink()
if index != target:
    git("read-tree", head)
for path in remove:
    os.unlink(path)
# Only remove empty directories blocking a leaf. Unknown children stay.
for directory in sorted(dirs, reverse=True):
    if directory in target or any(d in target for d in parents(directory)):
        bits = leaf_mode(directory)
        if bits is not None and stat.S_ISDIR(bits):
            os.rmdir(directory)
if missing:
    git("checkout-index", "-z", "--stdin", data=b"\0".join(missing) + b"\0")
if git("status", "--porcelain", "-uall"):
    refuse()
journal.unlink()
sync_dir(journal.parent)
PY
)" || {
    case "$error" in
      /*) SAVED="$error"; error="" ;;
    esac
    fail "${error:-cannot verify interrupted checkout}; ${advice}"
  }
  [ -z "$error" ] || SAVED="$error"
}

checkout() {
  local journal="$KIT_DIR/.git/pipelinekit-checkout" rc=0
  if [ -z "$STAGING" ]; then
    [ ! -e "$KIT_DIR/.git/index.lock" ] || fail "git index is locked"
    local branch=""
    if [ "$1" = -B ]; then branch="$2"; fi
    checkout_record begin "${!#}" "$branch"
  fi
  capture git -C "${KIT_DIR}" checkout --quiet --no-overwrite-ignore "$@" || rc=$?
  if [ -z "$STAGING" ] && [ "$rc" = 0 ]; then
    [ -z "$(kit_git --no-optional-locks status --porcelain -uall || echo failed)" ] ||
      fail "checkout incomplete"
    rm -f -- "$journal" 2>>"$LOG" || fail "cannot clear checkout record"
  fi
  return "$rc"
}

get_kit() {
  local rc=0 backup changes commits target="${KIT_DIR}" repair="" tags=refs/tags
  local advice="save your work and move the folder aside before retrying"
  clean_staging
  if [ -e "${KIT_DIR}" ]; then
    local url="" invalid="${KIT_DIR} is there and is not a clone of ${REPO}"
    [ -d "${KIT_DIR}/.git" ] && [ ! -L "$KIT_DIR" ] && [ ! -L "$KIT_DIR/.git" ] || fail "$invalid"
    url="$(kit_git config --local --get-all remote.origin.url)" || [ "$?" = 1 ] || fail "$invalid"
    [[ -z $url || $url == "$REPO" ]] || fail "$invalid"
    if interrupted_download; then
      stage
      repair=1
    else
      [ "$url" = "$REPO" ] || fail "$invalid"
      commits="$(kit_git rev-list -1 HEAD --branches --not --remotes=origin --tags --glob="refs/pipelinekit/origin-tags/*")" ||
        fail "cannot check local commits; ${advice}"
      [ -z "${commits}" ] || fail "${KIT_DIR} has local commits; ${advice}"
      if [ -e "$KIT_DIR/.git/index.lock" ] || [ -e "$KIT_DIR/.git/pipelinekit-checkout" ]; then
        checkout_record recover
      fi
      changes="$(kit_git --no-optional-locks status --porcelain -uall)" || fail "cannot check for local changes; ${advice}"
      if [ -n "${changes}" ]; then
        stage
        if ! interrupted_clone; then
          fail "${KIT_DIR} has local changes; ${advice}"
        fi
        repair=1
      fi
    fi
  else
    stage
  fi
  if [ -n "${STAGING}" ]; then
    KIT_DIR="${STAGING}/checkout"
    limited "${GET_LIMIT}" git clone --quiet "${REPO}" "${KIT_DIR}" || rc=$?
  else
    # Keep the remote's tags separate from local tags, which may point
    # at unpublished work. Prune only the remote copies.
    tags=refs/pipelinekit/origin-tags
    limited "${GET_LIMIT}" git -C "${KIT_DIR}" fetch --quiet --prune --no-tags origin \
      '+refs/heads/*:refs/remotes/origin/*' "+refs/tags/*:$tags/*" || rc=$?
    if [ "$rc" = 0 ]; then
      commits="$(kit_git rev-list -1 HEAD --branches --not --remotes=origin --glob="$tags/*")" ||
        fail "cannot check local commits; ${advice}"
      [ -z "$commits" ] || fail "${KIT_DIR} has local commits; ${advice}"
    fi
  fi
  [ "${rc}" = 0 ] || fail "$(why "${rc}" "${GET_LIMIT}")"

  # A branch is checked out as a branch, so that /kit can look for updates.
  if [[ "${REF}" =~ ^[0-9a-fA-F]{40}$ ]]; then
    kit_git cat-file -e "${REF}^{commit}" || fail "no commit with id ${REF}"
    checkout --detach "${REF}" || rc=$?
  elif kit_git show-ref --verify --quiet "refs/remotes/origin/${REF}"; then
    checkout -B "${REF}" "refs/remotes/origin/${REF}" || rc=$?
  elif kit_git show-ref --verify --quiet "$tags/${REF}"; then
    checkout --detach "$tags/${REF}" || rc=$?
  else
    fail "${REPO} has no branch, tag or full commit id named ${REF}"
  fi
  if [ "${rc}" != 0 ]; then
    if [ -n "$(kit_git ls-files --others --ignored --exclude-standard)" ]; then
      fail "${KIT_DIR} has ignored files that may be overwritten; ${advice}"
    fi
    fail "$(why "${rc}" 0)"
  fi
  if [ -n "${STAGING}" ]; then
    if [ -n "${repair}" ]; then
      backup="$(mktemp -d "${target}.partial.XXXXXXXX" 2>>"${LOG}")" ||
        fail "cannot save the incomplete checkout"
      mv -- "${target}" "${backup}/" 2>>"${LOG}" || fail "cannot move the incomplete checkout"
      echo "Saved incomplete checkout in ${backup}" >>"${LOG}"
    fi
    mv -T -- "${KIT_DIR}" "${target}" 2>>"${LOG}" || fail "cannot publish the checkout"
    KIT_DIR="${target}"
  fi
}

main() {
  local rc=0 commit option tool hooks error new_log
  trap finish EXIT
  trap 'exit 0' HUP INT TERM

  STEP="write the log"
  error="$(mkdir -p "${LOG%/*}" "${KIT_DIR%/*}" 2>&1)" ||
    fail "cannot write below ${HOME}/.local${error:+: ${error}}"

  STEP="read the version"
  REF="${1:-${PIPELINEKIT_REF:-${DEFAULT_REF}}}"
  [[ "${REF}" =~ ^[A-Za-z0-9][A-Za-z0-9._/+-]*$ ]] || fail "${REF} is not a version name"

  STEP="check the tools"
  for tool in git python3 flock tee; do
    command -v "${tool}" >/dev/null 2>&1 || fail "${tool} is not installed"
  done

  # Lock the state directory before truncating the shared log. Children
  # inherit the descriptor so a surviving clone keeps its staging area.
  STEP="start setup"
  { exec 9<"${LOG%/*}"; } 2>/dev/null || fail "cannot open the state directory"
  flock -n 9 || fail "another run is active"
  STEP="write the log"
  # Truncating a previous log can hide a full disk on the second run.
  disk_full && fail "No space left on device"
  # Replace the directory entry without writing through an existing link.
  new_log="$(mktemp "$LOG.XXXXXXXX" 2>&1)" || fail "$new_log"
  error="$(mv -T -- "$new_log" "$LOG" 2>&1)" || {
    rm -f -- "$new_log"
    fail "$error"
  }
  LOG_READY=1

  STEP="get the kit"
  get_kit
  commit="$(kit_git rev-parse HEAD)"

  STEP="check the version"
  for option in --no-serena --git-hooks; do
    grep -qF -- "${option})" "${KIT_DIR}/scripts/install.sh" 2>>"${LOG}" ||
      fail "the installer of ${REF} has no ${option} option, so it is too old for this script; name a newer version"
  done

  # Sessions read ~/.claude, so nothing may send the install elsewhere.
  STEP="install the kit"
  limited "${INSTALL_LIMIT}" env -u CLAUDE_HOME bash "${KIT_DIR}/scripts/install.sh" \
    --no-serena --git-hooks || rc=$?
  [ "${rc}" = 0 ] || fail "$(why "${rc}" "${INSTALL_LIMIT}")"

  # The installer leaves a core.hooksPath that somebody else set alone.
  STEP="switch on the git hooks"
  hooks="$(git config --global --get core.hooksPath)"
  [ "${hooks}" = "${HOME}/.claude/git-hooks" ] ||
    fail "git's global core.hooksPath is ${hooks:-not set}, not the kit's"

  say "${REF} (${commit:0:7}) installed in ~/.claude, git hooks on, ${SECONDS} s"
}

# Called on the last line, so a download that was cut short runs nothing.
main "$@"
