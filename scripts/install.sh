#!/usr/bin/env bash
# pipelinekit installer. Overlays claude/ into $CLAUDE_HOME in place.
# Idempotent: re-run to update. Never moves or deletes $CLAUDE_HOME and never
# touches projects/, sessions/, jobs/, plugins/, todos/ or credentials.
#
# Env:
#   CLAUDE_HOME     target dir (default: $HOME/.claude)
#   USER_NAME       identity for CLAUDE.md (default: git config user.name, else the login name)
#   USER_EMAIL      identity for CLAUDE.md (default: git config user.email)
#   SERENA_REF      serena commit to install (default: pinned SHA below)
#   SERENA_ALLOW_ROLLING=1  allow SERENA_REF=main
#   CLAUDE_INSTALL_SKIP_SERENA=1  skip serena install/registration
#   PIPELINEKIT_GIT_HOOKS=1|0  set (or skip) the global core.hooksPath without asking

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
VERSION="$(cat "$REPO_ROOT/VERSION" 2>/dev/null || echo unknown)"
CLAUDE_HOME="${CLAUDE_HOME:-$HOME/.claude}"
while [[ "$CLAUDE_HOME" == */ && "$CLAUDE_HOME" != / ]]; do CLAUDE_HOME="${CLAUDE_HOME%/}"; done
TS="$(date +%Y%m%d-%H%M%S)"
# serena 2.1.0. Keep in sync with .mcp.json / .mcp.json.template.
SERENA_PIN=5e4f5cd173c7ff3eed37ee3f1de6c266b937c5dc
SERENA_REF="${SERENA_REF:-$SERENA_PIN}"

KIT_SKILLS=(dotnet-conventions deploy exchange-api-keys docs-writer frontend-design mobile kit ship judge-loop garden)
KIT_AGENTS=(kit-planner.md kit-builder.md kit-judge.md kit-strong-judge.md kit-sweeper.md)
# The skill files that run as programs; no other installed skill file is executable.
KIT_SKILL_SCRIPTS=(kit/check.py kit/update.py ship/ship.py judge-loop/loop.py garden/garden.py)
# Shipped by earlier versions. Removed on upgrade only if unmodified (see kit_file).
RETIRED_SKILLS=(commit-conventions security-conventions expo ios)
RETIRED_HOOKS=(block-dangerous-commands.sh block-push-main.sh block-stage-sensitive.sh env-scrub.py
  validate-commit-msg.sh pre-edit-protect.sh scan-tool-output.sh commit-msg-wrapper.sh
  scan-secrets-staged.sh _pathguard.py _promptguard.py _never_stage_match.py denial_tracker.py __init__.py
  post-edit-format.sh)
RETIRED_AGENTS=(docs-writer.md)

log()  { printf '[install] %s\n' "$*"; }
warn() { printf '[install][warn] %s\n' "$*" >&2; }
die()  { printf '[install][error] %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<EOF
pipelinekit v$VERSION
Usage: bash scripts/install.sh [--no-serena] [--git-hooks|--no-git-hooks] [--help]

Copies hooks, git hooks, skills, the agents kit-planner, kit-builder,
kit-judge, kit-strong-judge and kit-sweeper, and config into \$CLAUDE_HOME
(default ~/.claude), keeps files of your own found in the kit's skill folders
in a backup,
removes unmodified files that older kit versions installed, renders CLAUDE.md,
merges hook wiring, permissions (deny/ask) and attribution-off into
settings.json (backing it up first), installs global git hooks (asks first),
installs and registers the serena MCP server, records what it installed in
\$CLAUDE_HOME/pipelinekit/manifest.json, then runs scripts/verify.sh.
EOF
}

for arg in "$@"; do
  case "$arg" in
    -h|--help) usage; exit 0 ;;
    --no-serena) CLAUDE_INSTALL_SKIP_SERENA=1 ;;
    --git-hooks) PIPELINEKIT_GIT_HOOKS=1 ;;
    --no-git-hooks) PIPELINEKIT_GIT_HOOKS=0 ;;
    *) usage >&2; die "unknown argument: $arg" ;;
  esac
done

# The hooks are POSIX scripts started through their shebang; Windows cannot run them.
case "$(uname -s)" in
  MINGW*|MSYS*|CYGWIN*)
    die "native Windows shells are not supported. Install inside WSL and run Claude Code there (Claude Code Desktop: pick the WSL environment). See docs-source/installation.md" ;;
esac
command -v python3 >/dev/null || die "python3 is required"
# Another home is written into the judge-loop and ship skills in place of
# ~/.claude/, so it must be a path their Bash command patterns can hold.
if [[ "$CLAUDE_HOME" != "$HOME/.claude" && ! "$CLAUDE_HOME" =~ ^/[A-Za-z0-9._/@+-]+$ ]]; then
  die "CLAUDE_HOME $CLAUDE_HOME is not an absolute path of letters, digits and ._/@+- only, so the judge-loop and ship skills could not run from it; nothing was changed. Choose such a path, or leave CLAUDE_HOME unset to install into ~/.claude"
fi
log "pipelinekit v$VERSION -> $CLAUDE_HOME"

# kit_file <installed file> <repo path>: true if the installed file is
# byte-identical to a committed version of <repo path>, i.e. this kit put it
# there and nobody edited it. Needs git history; without it nothing is removed.
kit_file() {
  local h
  [[ -f "$1" ]] || return 1
  h="$(git -C "$REPO_ROOT" hash-object "$1" 2>/dev/null)" || return 1
  git -C "$REPO_ROOT" rev-list --all --objects -- "$2" 2>/dev/null | grep -qxF "$h $2"
}

# ---------- your own files in the kit's places ----------
# Everything of yours that a kit file would replace goes to a backup first, and
# only then is any kit file copied: an install that stops here has copied
# nothing of the kit. A skills/frontend-design link it removed stays removed,
# the backups it made stay in pipelinekit/backup/, and the backup folders it
# made and left empty are removed.
# Where they are kept: a path without a doubled slash, also when CLAUDE_HOME
# ends in a slash.
mkdir -p "$CLAUDE_HOME"
BACKUPS="$(CDPATH='' cd -- "$CLAUDE_HOME" && pwd)/pipelinekit/backup"
made_pk=0 made_bk=0
[[ -e "$CLAUDE_HOME/pipelinekit" || -L "$CLAUDE_HOME/pipelinekit" ]] || made_pk=1
[[ -e "$BACKUPS" || -L "$BACKUPS" ]] || made_bk=1
moved=()
stop() {
  [[ "$made_bk" == 0 ]] || rmdir "$BACKUPS" 2>/dev/null || true
  [[ "$made_pk" == 0 ]] || rmdir "$CLAUDE_HOME/pipelinekit" 2>/dev/null || true
  # A failed skill copy prints its own error. In either case, name every
  # earlier move on stderr too: those files are no longer in place.
  if (( ${#moved[@]} )); then
    printf '[install] already moved %s\n' "${moved[@]}" >&2
  fi
  if (( $# )); then die "$1"; fi
  exit 1
}

# frontend-design is a public skill name, so a user may already have a folder of
# that name; the kit owns it from now on. A link is removed (never followed); a
# folder the kit did not install and that differs from the kit's is moved to a
# backup once, and so is anything else of that name (a file is never the kit's).
# A missing or damaged manifest counts as "not installed by the kit".
FD="$CLAUDE_HOME/skills/frontend-design"
listed=0
if python3 -I -c 'import json,sys; m=json.load(open(sys.argv[1])); s=m.get("skills"); sys.exit(0 if isinstance(s,list) and "frontend-design" in s else 1)' "$CLAUDE_HOME/pipelinekit/manifest.json" 2>/dev/null; then
  listed=1
fi
if [[ -L "$FD" ]]; then
  target="$(readlink "$FD" || true)"
  rm -f "$FD"
  log "removed the link skills/frontend-design -> $target"
elif [[ -e "$FD" ]] && { [[ ! -d "$FD" ]] || { [[ "$listed" == 0 ]] &&
  ! diff -rq "$FD" "$REPO_ROOT/claude/skills/frontend-design" >/dev/null 2>&1; }; }; then
  FD_BACKUP="$BACKUPS/skills-frontend-design-$TS"
  # A read-only folder or a file named backup: one line of ours, not mkdir's or mv's.
  { mkdir -p "$BACKUPS" && mv "$FD" "$FD_BACKUP"; } 2>/dev/null ||
    stop "could not move your own skills/frontend-design to $BACKUPS. It is untouched and nothing of the kit was copied. Move or rename it yourself, then run the installer again."
  moved+=("skills/frontend-design to $FD_BACKUP")
  log "kept your own frontend-design skill in $FD_BACKUP"
fi
# Files of your own inside a kit skill folder: each folder is replaced as a
# whole below, so every file the kit did not put there is copied to a backup
# first, one folder per skill, and named, also one at a path the kit's skill
# has. The kit's own files go without a backup: one the last install's manifest
# lists (an edited copy too), one equal to the checkout's or to a version the
# kit committed (an older install's tests/), caches. A link is kept as a link, and
# a file in place of a skill folder is kept as it is. All skills are looked at
# before any is replaced, so a copy that fails leaves every skill as it was.
python3 -I - "$REPO_ROOT/claude" "$CLAUDE_HOME" "$TS" "$BACKUPS" "${KIT_SKILLS[@]}" <<'PY' || stop
import filecmp, json, os, re, shutil, subprocess, sys

src, home, ts, backups, skills = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5:]
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(src, "skills/kit"))
from check_base import sha256
CACHES = {"__pycache__", ".pytest_cache", ".ruff_cache"}
try:
    with open(os.path.join(home, "pipelinekit", "manifest.json"), encoding="utf-8") as f:
        listed = json.load(f).get("files")
except (FileNotFoundError, ValueError, AttributeError):
    listed = None
except OSError as exc:
    sys.exit(f"[install][error] cannot read the install manifest ({exc.strerror})")
listed = listed if isinstance(listed, dict) else {}


def fail(skill):
    sys.exit(
        f"[install][error] could not copy your own files in skills/{skill} to {backups}. "
        "They are untouched and nothing of the kit was copied. "
        "Move them out of the folder yourself, then run the installer again."
    )


def raise_(err):
    raise err


def git(*args):
    """The output of a git command in the checkout, "" when it fails."""
    try:
        return subprocess.run(["git", "-C", os.path.dirname(src), *args],
                              capture_output=True, text=True).stdout
    except OSError:
        return ""


def own(skill):
    """The user's files in the installed skill, relative to it ("" for the skill itself)."""
    top = os.path.join(home, "skills", skill)
    if os.path.islink(top) or not os.path.lexists(top):
        return []  # a link goes without its target being touched
    if not os.path.isdir(top):
        return [""]
    committed = None  # "<blob> claude/<rel>" of every version, read once when needed

    def kit(p, rel):
        nonlocal committed
        if rel in listed:
            digest = listed[rel]
            if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
                sys.exit(f"[install][error] cannot compare {shown(rel)}: invalid hash in the install manifest")
            try:
                current = sha256(p)
                if current == digest:
                    return True
                incoming = os.path.join(src, rel)
                action = "remove"
                if os.path.isfile(incoming):
                    if current == sha256(incoming):
                        return True
                    action = "replace"
                print(f"[install][warn] will {action} edited {shown(rel)} "
                      "without a backup", file=sys.stderr)
            except OSError as exc:
                sys.exit(f"[install][error] cannot compare {shown(rel)} ({exc.strerror})")
            return True
        if os.path.isfile(os.path.join(src, rel)) and filecmp.cmp(p, os.path.join(src, rel), shallow=False):
            return True
        if committed is None:
            committed = set(git("rev-list", "--all", "--objects", "--", f"claude/skills/{skill}").splitlines())
        return f"{git('hash-object', p).strip()} claude/{rel}" in committed

    found = []
    for root, dirs, files in os.walk(top, onerror=raise_):
        links = [d for d in dirs if os.path.islink(os.path.join(root, d))]
        dirs[:] = sorted(d for d in dirs if d not in CACHES and d not in links)
        for n in files + links:
            p = os.path.join(root, n)
            if n.endswith(".pyc"):
                continue
            if os.path.islink(p) or (os.path.isfile(p) and not kit(p, os.path.relpath(p, home))):
                found.append(os.path.relpath(p, top))
    return sorted(found)


def shown(rel):
    return "".join(c if c.isprintable() else "?" for c in rel)


for skill in skills:
    top = os.path.join(home, "skills", skill)
    dst = None
    try:
        rels = own(skill)
        if not rels:
            continue
        dst = base = os.path.join(backups, f"skills-{skill}-{ts}")
        n = 1
        while os.path.lexists(dst):
            n += 1
            dst = f"{base}-{n}"
        os.makedirs(backups, exist_ok=True)
        if rels == [""]:
            shutil.copy2(top, dst)
            print(f"[install] kept your own file skills/{skill} in {dst}")
            continue
        for rel in rels:
            s, d = os.path.join(top, rel), os.path.join(dst, rel)
            os.makedirs(os.path.dirname(d), exist_ok=True)
            if os.path.islink(s):
                os.symlink(os.readlink(s), d)
            else:
                shutil.copy2(s, d)
    except OSError:
        # A partial copy goes; the user's files are still in place.
        if dst and os.path.isdir(dst) and not os.path.islink(dst):
            shutil.rmtree(dst, ignore_errors=True)
        elif dst and os.path.lexists(dst):
            try:
                os.remove(dst)
            except OSError:
                pass
        fail(skill)
    count = f"{len(rels)} file" + ("" if len(rels) == 1 else "s")
    print(f"[install] kept {count} of your own from skills/{skill} in {dst}")
    for rel in rels[:10]:
        print(f"[install]   {shown(rel)}")
    if len(rels) > 10:
        print(f"[install]   and {len(rels) - 10} more")
PY
# agents/ is the user's folder too: only the kit's files are touched. A link is
# removed when the kit's files are copied (never followed). A file the last
# install did not list in its manifest, that differs from the kit's and that is
# no committed version of it (an install that stopped before its manifest
# leaves the kit's old text) is
# moved to a backup once, and so is anything else of that name. A missing or
# damaged manifest lists nothing.
# Compare with the last install, not the incoming version: a normal upgrade
# can change an agent too. Only inspect the kit names, never follow a link.
listed_agents="$(python3 -I -c 'import json, os, re, sys
home, src = sys.argv[1:3]
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(src, "skills/kit"))
from check_base import sha256
try:
    with open(os.path.join(home, "pipelinekit/manifest.json"), encoding="utf-8") as f:
        m = json.load(f)
except (FileNotFoundError, ValueError):
    m = {}
except OSError as exc:
    sys.exit(f"[install][error] cannot read the install manifest ({exc.strerror})")
files = m.get("files") if isinstance(m, dict) else None
for name in sys.argv[3:]:
    rel = "agents/" + name
    if not isinstance(files, dict) or rel not in files:
        continue
    print(rel)
    path = os.path.join(home, rel)
    digest = files[rel]
    if os.path.islink(path) or not os.path.isfile(path):
        continue
    if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
        sys.exit(f"[install][error] cannot compare {rel}: invalid manifest hash")
    try:
        current = sha256(path)
        if current != digest and current != sha256(os.path.join(src, rel)):
            print("edited " + rel)
    except OSError as exc:
        sys.exit(f"[install][error] cannot compare {rel} ({exc.strerror})")' \
    "$CLAUDE_HOME" "$REPO_ROOT/claude" "${KIT_AGENTS[@]}")" || stop
for a in "${KIT_AGENTS[@]}"; do
  dst="$CLAUDE_HOME/agents/$a"
  if [[ ! -L "$dst" && -e "$dst" ]] && { [[ ! -f "$dst" ]] || { ! cmp -s "$dst" "$REPO_ROOT/claude/agents/$a" &&
    ! grep -qxF "agents/$a" <<<"$listed_agents" && ! kit_file "$dst" "claude/agents/$a"; }; }; then
    backup="$BACKUPS/agents-$a-$TS"
    # A read-only folder or a file named backup: one line of ours, not mkdir's or mv's.
    { mkdir -p "$BACKUPS" && mv "$dst" "$backup"; } 2>/dev/null ||
      stop "could not move your own agents/$a to $BACKUPS. It is untouched and nothing of the kit was copied. Move or rename it yourself, then run the installer again."
    moved+=("agents/$a to $backup")
    log "kept your own $a in $backup"
  fi
done

# ---------- files ----------
mkdir -p "$CLAUDE_HOME"/{hooks,git-hooks,skills,agents,config}
# Hooks: copy runtime files only (tests stay in the repo). bash-guard.py goes
# last: a session that runs it meanwhile finds the helpers it imports. A copy that
# fails stops the installer before that (with \; find would hide it).
find "$REPO_ROOT/claude/hooks" -maxdepth 1 -type f \( -name '*.sh' -o -name '*.py' \) \
  ! -name bash-guard.py \
  -exec sh -c 'd=$1; shift; for f; do cp -p "$f" "$d" || exit 1; done' sh "$CLAUDE_HOME/hooks/" {} +
# Every Bash command needs a working guard, even during an update.
guard_tmp="$(mktemp "$CLAUDE_HOME/hooks/.bash-guard.XXXXXX")"
trap 'rm -f "$guard_tmp"' EXIT
cp -p "$REPO_ROOT/claude/hooks/bash-guard.py" "$guard_tmp"
chmod +x "$guard_tmp"
mv -f "$guard_tmp" "$CLAUDE_HOME/hooks/bash-guard.py"
trap - EXIT
chmod +x "$CLAUDE_HOME"/hooks/*.py
cp -p "$REPO_ROOT"/claude/git-hooks/* "$CLAUDE_HOME/git-hooks/"
chmod +x "$CLAUDE_HOME"/git-hooks/*
# Skill tests stay in the repo, as the hook tests do. A checkout on a Windows
# drive (WSL) marks every file executable, so the modes are set here.
for s in "${KIT_SKILLS[@]}"; do
  if [[ -L "$CLAUDE_HOME/skills/$s" ]]; then
    log "removed the link skills/$s -> $(readlink "$CLAUDE_HOME/skills/$s" || true) (its target is untouched)"
  fi
  rm -rf "${CLAUDE_HOME:?}/skills/$s"
  cp -R "$REPO_ROOT/claude/skills/$s" "$CLAUDE_HOME/skills/$s"
  find "$CLAUDE_HOME/skills/$s" -name tests -type d -prune -exec rm -rf {} +
  find "$CLAUDE_HOME/skills/$s" -type f -exec chmod a-x {} +
done
find "$CLAUDE_HOME/skills" -name __pycache__ -type d -prune -exec rm -rf {} +
for f in "${KIT_SKILL_SCRIPTS[@]}"; do
  chmod +x "$CLAUDE_HOME/skills/$f"
done
# judge-loop in another home: the judge-loop and ship skills name its helper as
# ~/.claude/...; from another home that path is wrong, so the installed copies
# name this home instead (the check at the start holds it to a path their Bash
# command patterns can hold), right after the copy (an install that stops
# later still leaves a skill that names its home) and before the manifest
# hashes it.
if [[ "$CLAUDE_HOME" != "$HOME/.claude" ]]; then
  python3 -I - "$CLAUDE_HOME" "$CLAUDE_HOME/skills/judge-loop/SKILL.md" \
    "$CLAUDE_HOME/skills/ship/SKILL.md" <<'PY'
import sys
home = sys.argv[1].rstrip("/")
for path in sys.argv[2:]:
    with open(path, encoding="utf-8") as f:
        s = f.read()
    with open(path, "w", encoding="utf-8") as f:
        f.write(s.replace("~/.claude/", home + "/"))
PY
fi
for a in "${KIT_AGENTS[@]}"; do
  dst="$CLAUDE_HOME/agents/$a"
  if [[ -L "$dst" ]]; then
    log "removed the link agents/$a (its target is untouched)"
  fi
  rm -f "$dst"
  cp "$REPO_ROOT/claude/agents/$a" "$dst"
  if grep -qxF "edited agents/$a" <<<"$listed_agents"; then
    warn "replaced edited agents/$a without a backup"
  fi
done
cp -p "$REPO_ROOT/claude/config/never-stage.txt" "$CLAUDE_HOME/config/never-stage.txt"
log "copied ${#KIT_SKILLS[@]} skills, ${#KIT_AGENTS[@]} agents, hooks, git hooks, config"

# Files from older kit versions: remove the ones we installed, keep edited ones.
retire() { # retire <installed file> <repo path> <rm args...>
  local dst=$1 src=$2; shift 2
  if kit_file "$dst" "$src"; then
    rm "$@" && log "removed retired $src"
  else
    warn "kept $dst: not an unmodified kit copy; delete it yourself if unused"
  fi
}
for s in "${RETIRED_SKILLS[@]}"; do
  [[ -e "$CLAUDE_HOME/skills/$s" ]] || continue
  retire "$CLAUDE_HOME/skills/$s/SKILL.md" "claude/skills/$s/SKILL.md" -rf "${CLAUDE_HOME:?}/skills/$s"
done
rm -rf "${CLAUDE_HOME:?}/hooks/__pycache__"
for a in "${RETIRED_AGENTS[@]}"; do
  [[ -e "$CLAUDE_HOME/agents/$a" ]] || continue
  retire "$CLAUDE_HOME/agents/$a" "claude/agents/$a" -f "$CLAUDE_HOME/agents/$a"
done

# ---------- CLAUDE.md ----------
# Containers and cron jobs often have no USER and no git identity: fall back
# to the login name, and go on without one rather than stop half-way.
USER_NAME="${USER_NAME:-$(git config --global user.name 2>/dev/null || echo "${USER:-$(id -un 2>/dev/null || true)}")}"
[[ -n "$USER_NAME" ]] ||
  warn "no name for CLAUDE.md: set USER_NAME or git config --global user.name, then run the installer again"
USER_EMAIL="${USER_EMAIL:-$(git config --global user.email 2>/dev/null || echo "")}"
[[ -n "$USER_EMAIL" ]] ||
  warn "no email for CLAUDE.md: set USER_EMAIL or git config --global user.email, then run the installer again"
RENDERED="$(mktemp)"
MOVED_FILE="$(mktemp)"
# Compare with the template being replaced and the one being installed.
# Other lines move under "## Local"; what is there already stays as it is.
CLAUDE_MD="$CLAUDE_HOME/CLAUDE.md"
# No heredoc inside $(...): bash 3.2 (macOS) cannot parse that.
if ! CLAUDE_HOME="$CLAUDE_HOME" USER_NAME="$USER_NAME" USER_EMAIL="$USER_EMAIL" \
  python3 -I - "$CLAUDE_MD" "$RENDERED" "$REPO_ROOT" "$CLAUDE_MD.bak-$TS" >"$MOVED_FILE" <<'PY'
import json, os, re, subprocess, sys

# A moved line the locale cannot encode must not stop the install.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
old_path, new_path, repo, bak = sys.argv[1:]
LOCAL = "## Local"
TEMPLATE = "claude/CLAUDE.md.template"

def render(text, home):
    if not os.environ["USER_EMAIL"]:
        text = text.replace(" <${USER_EMAIL}>", "")
    text = text.replace("${CLAUDE_HOME}", home)
    for key in ("USER_NAME", "USER_EMAIL"):
        # A Git identity occupies one line, even with a multiline override.
        text = text.replace("${%s}" % key, " ".join(os.environ[key].splitlines()))
    return text

template = open(os.path.join(repo, TEMPLATE), encoding="utf-8").read()
home = os.environ["CLAUDE_HOME"]
rendered = render(template, home)
with open(new_path, "w", encoding="utf-8") as f:
    f.write(rendered)
if not os.path.isfile(old_path):
    sys.exit(0)
try:
    # Bytes that are not UTF-8 go back out as they came in.
    text = open(old_path, encoding="utf-8-sig", errors="surrogateescape").read()
except OSError as exc:
    sys.exit(f"[install][error] cannot read {old_path} ({exc.strerror}); it is untouched")
# Only a newline ends a line: a form feed or U+2028 in a rule stays in it.
old = [l[:-1] if l.endswith("\r") else l for l in text.split("\n")]
if old[-1] == "":
    old.pop()

def units(lines):
    # (start, end, heading level) of each unit: a fenced code block is one, so
    # what looks like a heading inside it is none. A fence closes only on a run
    # of its mark at least as long as the opener; one that is never closed is a
    # line of its own, with level None.
    # Index the nearest possible close for each mark and length. Each
    # closing run costs at most its length, even with many open fences.
    closes, blocks = {}, {}
    following = local_block = block_end = None
    next_local = len(lines)
    for i in reversed(range(len(lines))):
        line = lines[i].strip()
        if line == LOCAL:
            # A quoted Local followed by the real one is still quoted.
            local_block = following if block_end and block_end <= next_local else None
            next_local = i
        elif line:
            fence = re.match(r"`{3,}(?=[^`]*$)|~{3,}", line)
            if not fence:
                continue
            run = fence[0]
            end = closes.get((run[0], len(run)))
            # An opener just above Local must not consume a complete
            # block below it, even when that block starts with a bare run.
            if local_block is not None and end in (local_block, blocks[local_block] - 1):
                end = None
            blocks[i] = end + 1 if end is not None else None
            # A bare closer followed by another opener belongs to the
            # preceding example, not to the next block.
            block_end = blocks[i] if line != run or end == following else None
            following = i
            local_block = None
            if line == run:
                for size in range(3, len(run) + 1):
                    closes[run[0], size] = i
    at = 0
    while at < len(lines):
        end, level = at + 1, 0
        if at in blocks:
            if blocks[at]:
                end = blocks[at]
            else:
                level = None
        else:
            heading = re.match(r" {0,3}(#{1,6})(\s|$)", lines[at])
            level = len(heading[1]) if heading else 0
        yield at, end, level
        at = end

local_at = next((at for at, end, level in units(old) if level and old[at].rstrip() == LOCAL), len(old))
kept = old[local_at + 1:]
while kept and not kept[0].strip():
    kept.pop(0)
while kept and not kept[-1].strip():
    kept.pop()

def git(*args, data=None):
    return subprocess.run(["git", "-C", repo, *args], input=data, capture_output=True,
                          check=True, timeout=10).stdout

guessed = False  # no older template to compare with: kept lines may be the kit's

def previous_template():
    global guessed
    # Compare unchanged instructions, ignoring the identity and ## Local.
    # Count both missing and extra lines. With fewer matches than missing
    # lines, a file of the user's own (the empty template) fits better.
    def fixed(lines):
        return {s.rstrip() for s in lines if s.strip() and "${" not in s}

    content = fixed(old[:local_at])
    if "# User-Level Instructions" not in content:
        return template

    def differences(text):
        lines = text.replace("${CLAUDE_HOME}", installed_home(text)).splitlines()
        return len(fixed(lines) ^ content)

    # A line the user added today might also occur in some unrelated release.
    # The manifest still points at the installed revision during an update.
    try:
        with open(os.path.join(home, "pipelinekit", "manifest.json"), encoding="utf-8") as f:
            manifest = json.load(f)
        commit = manifest.get("commit") if isinstance(manifest, dict) else None
        if re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", str(commit)):
            installed = git("cat-file", "blob", f"{commit}:{TEMPLATE}").decode()
            if differences(installed) < len(content):
                return installed
    except (OSError, ValueError, subprocess.SubprocessError):
        pass

    # No usable manifest (an early install or a restored file). Look for
    # one matching version, never the union of every historical rule.
    try:
        objs = git("rev-list", "--all", "--objects", "--", TEMPLATE).splitlines()
        blobs = [o.split()[0] for o in objs if o.endswith(b" " + TEMPLATE.encode())]
        data = git("cat-file", "--batch", data=b"\n".join(blobs) + b"\n")
    except (OSError, subprocess.SubprocessError):
        guessed = True
        return template
    candidates = ["", template]
    at = 0
    while at < len(data):
        nl = data.find(b"\n", at)
        head = data[at:nl].split() if nl >= 0 else []
        if len(head) != 3 or head[1] != b"blob":
            break
        size = int(head[2])
        candidates.append(data[nl + 1:nl + 1 + size].decode("utf-8", "replace"))
        at = nl + 1 + size + 1
    guessed = all(c == template for c in candidates[2:])
    return min(candidates, key=differences)

def installed_home(text):
    # A moved install can still name its original directory. Recover it
    # only from a field in place between the same two template lines, not
    # from a standalone import with a familiar suffix.
    lines = text.splitlines()
    token = "${CLAUDE_HOME}"
    for i in range(1, len(lines) - 1):
        if lines[i].count(token) != 1:
            continue
        prefix, suffix = lines[i].split(token)
        for j in range(1, local_at - 1):
            line = old[j]
            if line.startswith(prefix) and line.endswith(suffix):
                path = line[len(prefix):len(line) - len(suffix)]
                if path and old[j-1:j+2] == [s.replace(token, path) for s in lines[i-1:i+2]]:
                    return path
    return home

previous = previous_template()
fields = set()
# Recognize fields only in the sections that generated them. A rule above
# the title may shift the header, and the identity may have changed. Only
# the first such header is the kit's; a later copy is the user's own.
identity = pair = False
for i in range(local_at):
    if (not identity and old[i:i+2] == ["# User-Level Instructions", ""]
            and old[i+3:i+5] == ["", "## Git"]
            and re.fullmatch(r"Identity: [^<>]*(?: <[^<>\s]*>)?\.", old[i+2])):
        fields.add(i + 2)
        identity = True
    if not pair and old[i:i+2] == ["## User Identity", ""] and i + 3 < local_at:
        if ("- Name: ${USER_NAME}\n- Email: ${USER_EMAIL}" in previous
                and re.fullmatch(r"- Name: .+", old[i+2])
                and re.fullmatch(r"- Email:(?: \S+@\S+)?", old[i+3].rstrip())):
            fields.update((i + 2, i + 3))
            pair = True

# Include literal placeholders for a raw template copy. Render one line at
# a time so a replacement can never contribute extra matches. Today's
# identity line is the kit's wherever it is; the old name and email fields
# are handled as a pair above, never as standalone rules.
exact = set()
for text, base in ((template, home), (previous, installed_home(previous))):
    for line in text.splitlines():
        exact.add(line.rstrip())
        if text is template or ("${USER_NAME}" not in line and "${USER_EMAIL}" not in line):
            exact.add(render(line, base).rstrip())

# Above "## Local", a code block is the user's when any line of it is. Moved
# units that were apart get a blank line between. In a file that is no kit
# file (no kit header) every line is the user's. Units under a heading of the
# user's go with it; the others go into "## Local" itself.
# The warning names what is inside a block, not its fence lines.
have = {l.rstrip() for l in old[:local_at]}
kit = "# User-Level Instructions" in have
count = 0
plain, headed, named, last = [], [], [], None
moved, top = plain, 6  # top: the highest rank among the moved headings
for at, end, level in units(old[:local_at]):
    lines = old[at:end]
    generated = kit and level is not None and all(l.rstrip() in exact for l in lines)
    mine = lines[0].strip() and at not in fields and not generated
    if level:
        moved = headed if mine else plain
        top = min(top, level) if mine else top
    if mine:
        if moved and last != (id(moved), at):
            moved.append("")
        moved.extend(lines)
        count += len(lines)
        named.extend([l for l in lines[1:-1] if l.strip()] or lines[:1])
        last = (id(moved), end)

def insert(new, before):
    # Put new lines into what is under "## Local", before that line of it.
    if new:
        gap = [""] if before and kept[before - 1].strip() else []
        kept[before:before] = gap + new + ([""] if before < len(kept) else [])

# A moved heading goes before the first one of its rank or higher, so that no
# line comes under another heading. The other lines go before any heading, and
# before a fence that is never closed. Insert from the bottom up.
by_rank = next((at for at, end, level in units(kept) if level and level <= top), len(kept))
by_place = next((at for at, end, level in units(kept) if level != 0), len(kept))
insert(headed, by_rank)
insert(plain, by_place)
if kept:
    with open(new_path, "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(rendered.rstrip("\n") + "\n\n" + LOCAL + "\n\n" + "\n".join(kept) + "\n")
# Kit lines of the replaced template that the old file lacks: edited or deleted.
edited = kit and any(
    l.strip() and "${" not in l and l.rstrip() not in have for l in previous.splitlines())
if named:
    def shown(line):
        line = "".join(ch if ch.isprintable() else "?" for ch in line.strip())
        return "'" + (line if len(line) <= 80 else line[:77] + "...") + "'"
    names = ", ".join(shown(line) for line in named[:5])
    more = f" and {len(named) - 5} more" if len(named) > 5 else ""
    many = count != 1
    back = (" The kit lines your file lacked are back in their sections; where a kept line "
            "is your edit of one, delete the version you do not want.") if edited else ""
    under = (" Lines that were under a heading of your own moved with it and are still "
             "under it.") if headed else ""
    older = (" Some may be rules of an older kit release: this checkout has no history "
             "to tell them apart.") if guessed else ""
    kind = "the kit cannot place" if guessed else "of yours that the kit's template does not have"
    print(f"CLAUDE.md: kept {count} line{'s' * many} {kind}; "
          f"{'they are' if many else 'it is'} now under '{LOCAL}' at the end of "
          f"the file (the old file is in {bak}): {names}{more}.{under}{back}{older}")
PY
then
  rm -f "$RENDERED" "$MOVED_FILE"
  die "the install stopped before writing CLAUDE.md; your CLAUDE.md is untouched. Fix the reported error, then run the installer again."
fi
MOVED="$(cat "$MOVED_FILE")"
rm -f "$MOVED_FILE"
if [[ -f "$CLAUDE_MD" ]] && ! cmp -s "$RENDERED" "$CLAUDE_MD"; then
  cp -p "$CLAUDE_MD" "$CLAUDE_MD.bak-$TS"
  log "backed up CLAUDE.md -> CLAUDE.md.bak-$TS"
  [[ -z "$MOVED" ]] || warn "$MOVED"
fi
mv "$RENDERED" "$CLAUDE_HOME/CLAUDE.md"
chmod 644 "$CLAUDE_HOME/CLAUDE.md"

# ---------- settings.json ----------
SETTINGS="$CLAUDE_HOME/settings.json"
[[ -f "$SETTINGS" ]] && cp -p "$SETTINGS" "$SETTINGS.bak-$TS"
CLAUDE_HOME="$CLAUDE_HOME" python3 -I - "$SETTINGS" "$REPO_ROOT/claude/config/settings.template.json" \
  "$REPO_ROOT/claude/skills/kit" <<'PY'
import json, os, re, sys

sys.dont_write_bytecode = True  # no __pycache__ left in the checkout
sys.path.insert(0, sys.argv[3])
from check import home_rules  # as the self-check reads rules
from hook_command import entry  # read as a shell reads a command

path = sys.argv[1]
home = os.environ["CLAUDE_HOME"]
hooks_dir = os.path.join(home, "hooks")
if os.path.exists(path):
    try:
        data = json.load(open(path, encoding="utf-8"))
    except json.JSONDecodeError as exc:
        sys.exit(f"[install][error] {path} is not valid JSON ({exc}); fix it and re-run")
else:
    data = {}
if not isinstance(data, dict):
    sys.exit(f"[install][error] {path} is not a JSON object")

# Hook commands use ${CLAUDE_HOME}; path rules name ~/.claude/..., turned into this home below.
tmpl = json.loads(open(sys.argv[2], encoding="utf-8").read().replace("${CLAUDE_HOME}", home))
KIT_SCRIPTS = {os.path.basename(h["command"]) for gs in tmpl["hooks"].values() for g in gs for h in g["hooks"]}
# Hooks and helpers that earlier kit versions wired into settings.json.
REMOVED = {"block-dangerous-commands.sh", "block-push-main.sh", "block-stage-sensitive.sh", "env-scrub.py",
           "validate-commit-msg.sh", "pre-edit-protect.sh", "scan-tool-output.sh", "denial_tracker.py",
           "_pathguard.py", "_promptguard.py", "_never_stage_match.py",
           "post-edit-format.sh"}

prefixes = (hooks_dir + "/", "~/.claude/hooks/", "$HOME/.claude/hooks/", "${HOME}/.claude/hooks/")

def script(h):
    # None unless the entry surely runs a plain file under the hooks folder.
    first = entry(h)[0]
    name = next((first[len(p):] for p in prefixes if first.startswith(p)), None)
    return name if name and re.fullmatch(r"[\w./-]+", name) else None

# Compare each command and its arguments with the forms the kit ships.
# Older installers wrote shell commands with the same arguments.
expected = {}
for event, groups in tmpl["hooks"].items():
    for g in groups:
        for h in g["hooks"]:
            expected.setdefault((event, script(h)), []).append(h)

# Before the single Bash guard, each command had its own entry. Recognize
# those defaults on upgrade, including shell commands without a condition.
guards = expected["PreToolUse", "bash-guard.py"]
for kind, commands in (
    ("git", "git"), ("docker", "docker podman"), ("fetch", "curl wget"),
    ("sql", "psql mysql mariadb sqlite3"), ("gh", "gh"),
    ("wait", "sleep while until for"),
):
    for command in commands.split():
        guards.append({"args": [kind, command], "if": f"Bash({command} *)"})
guards.append({"args": ["merge"]})

sessions = 0
edited = []
hooks = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
removed = []
for event in list(hooks):
    groups = []
    for g in hooks[event] if isinstance(hooks[event], list) else []:
        kept = []
        for h in g.get("hooks", []) if isinstance(g, dict) else []:
            name = script(h)
            if name is None:
                kept.append(h)
            elif name in KIT_SCRIPTS:
                cmd = h["command"]
                first, rest = entry(h)
                args = h.get("args", rest)
                if event == "SessionStart" and name == "session-check.py":
                    sessions += 1
                matches = any(
                    args == item["args"] and (
                        ("args" not in h and "if" not in h)
                        or h.get("if") == item.get("if")
                    )
                    for item in expected.get((event, name), [])
                )
                if "args" in h:
                    if not matches:
                        removed.append(f"{cmd} args: {json.dumps(args)}")
                elif not rest and cmd.endswith(" " + first):
                    edited.append(cmd)
                elif not matches or cmd != " ".join([first, *rest]):
                    removed.append(cmd)
            elif name in REMOVED or not os.path.isfile(os.path.join(hooks_dir, name)):
                removed.append(h.get("command"))
            else:
                kept.append(h)
        if kept:
            groups.append({**g, "hooks": kept})
    if groups:
        hooks[event] = groups
    else:
        del hooks[event]

added = 0
for event, groups in tmpl["hooks"].items():
    hooks.setdefault(event, []).extend(groups)
    added += sum(len(g["hooks"]) for g in groups)
data["hooks"] = hooks

# Permissions: keep the user's rules and append the kit's in template order
# ("!" carve-outs must follow the rule they carve from). allow etc. untouched.
# Path rules name this home, and the folder it resolves to when it is a link.
# In another home, a ~/.claude/ rule that the last
# install's manifest lists guards the wrong folder and is replaced; one it
# does not list may be the user's own, guarding a real ~/.claude: kept, named.
try:
    with open(os.path.join(home, "pipelinekit", "manifest.json"), encoding="utf-8") as f:
        wrote = json.load(f).get("settings")
except (OSError, ValueError, AttributeError):
    wrote = None
wrote = wrote if isinstance(wrote, dict) else {}
perms = data.get("permissions") if isinstance(data.get("permissions"), dict) else {}
replaced, kept_old = [], []
for kind in ("deny", "ask"):
    pairs = [(r, home_rules(r, home)) for r in tmpl["permissions"][kind]]
    mine = [m for _, ms in pairs for m in ms]
    stale = {r: ", ".join(ms) for r, ms in pairs if r not in ms}
    listed = wrote.get(kind) if isinstance(wrote.get(kind), list) else []
    theirs = perms.get(kind) if isinstance(perms.get(kind), list) else []
    gone = [r for r in theirs if isinstance(r, str) and r in stale and r in listed]
    replaced += [(r, stale[r]) for r in gone]
    kept_old += [r for r in theirs if isinstance(r, str) and r in stale and r not in listed]
    perms[kind] = [r for r in theirs if r not in mine and r not in gone] + mine
data["permissions"] = perms
env = data.get("env") if isinstance(data.get("env"), dict) else {}
env.update(tmpl.get("env", {}))
env.pop("CLAUDE_CODE_SUBPROCESS_ENV_SCRUB", None)  # forces default permission mode
data["env"] = env
# No AI attribution in commits or PRs (empty strings work on all CLI versions).
data["attribution"] = tmpl["attribution"]
data.pop("includeCoAuthoredBy", None)  # deprecated; attribution covers it

tmp = path + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(data, f, indent=2)
    f.write("\n")
os.replace(tmp, path)
print(f"[install] settings.json: {added} kit hooks, "
      f"{len(tmpl['permissions']['deny'])} deny + {len(tmpl['permissions']['ask'])} ask rules, "
      "attribution off")
if sessions > 1:
    print(f"[install]   removed duplicate SessionStart entries for session-check.py: {sessions - 1}")
for c in edited:
    print(f"[install]   replaced edited hook command in settings.json: {c}")
for c in removed:
    print(f"[install]   removed hook entry from settings.json: {c}")
for r, new in replaced:
    print(f"[install]   replaced: {r} -> {new} (the kit's rules name this CLAUDE_HOME)")
for r in kept_old:
    print(f"[install]   kept: {r} (it names ~/.claude, not this CLAUDE_HOME, and no earlier "
          "install here wrote it: remove it if it is not yours)")
PY

# Only now: until settings.json is rewritten it can still name a retired hook.
for h in "${RETIRED_HOOKS[@]}"; do
  [[ -e "$CLAUDE_HOME/hooks/$h" ]] || continue
  retire "$CLAUDE_HOME/hooks/$h" "claude/hooks/$h" -f "$CLAUDE_HOME/hooks/$h"
done

# ---------- serena MCP ----------
if [[ "${CLAUDE_INSTALL_SKIP_SERENA:-0}" == "1" ]]; then
  log "serena: skipped"
else
  if [[ "$SERENA_REF" == "main" && "${SERENA_ALLOW_ROLLING:-0}" != "1" ]]; then
    die "SERENA_REF=main is a rolling ref; pin a commit SHA or set SERENA_ALLOW_ROLLING=1"
  fi
  SERENA_SRC="git+https://github.com/oraios/serena@${SERENA_REF}"
  if [[ "$SERENA_REF" == "$SERENA_PIN" ]]; then target="serena 2.1.0 ($SERENA_REF)"; else target="serena @ $SERENA_REF"; fi
  # serena_version: the version the serena on PATH names, empty if it names none.
  serena_version() { serena --version 2>/dev/null | sed -n 's/^Serena \([0-9][0-9.]*[^ ]*\).*/\1/p' | head -n 1 || true; }
  serena_2() { [[ "$1" =~ ^[0-9]+\. ]] && (( 10#${1%%.*} >= 2 )); }
  # tools_form <serena>: true when it takes --agent-interface, as 2.1.0 does.
  # serena 1.x has no such option. The program is asked, not its version number.
  tools_form() { [[ "$("$1" start-mcp-server --help </dev/null 2>/dev/null)" == *--agent-interface* ]]; }
  # old_why: what keeps the serena on PATH from the kit's registration.
  old_why() {
    local have
    have="$(serena_version)"
    if [[ -z "$have" ]]; then
      echo "could not read the version of $(command -v serena), so it may be a serena 1.x"
    else
      echo "serena $have has no --agent-interface option"
    fi
  }
  if command -v uv >/dev/null 2>&1; then
    fix="Upgrade it (uv tool install --force $SERENA_SRC) and run the installer again"
  else
    fix="Install uv (curl -LsSf https://astral.sh/uv/install.sh | sh), then upgrade serena (uv tool install --force $SERENA_SRC) and run the installer again"
  fi
  upgraded=0 uv_bin="" after=""
  if ! command -v serena >/dev/null 2>&1; then
    if command -v uv >/dev/null 2>&1; then
      log "installing $target"
      if ! uv tool install --quiet "$SERENA_SRC"; then
        warn "serena install failed"
      elif ! command -v serena >/dev/null 2>&1; then
        # --quiet hides uv's own notice that its bin folder is not on PATH.
        uv_bin="$(uv tool dir --bin 2>/dev/null)" || uv_bin=""
        warn "serena: uv installed it in ${uv_bin:-the folder that uv tool dir --bin names}, which is not on PATH, so it is not registered; put that folder on PATH and run the installer again"
      fi
    else
      warn "serena: uv not found (curl -LsSf https://astral.sh/uv/install.sh | sh); skipping"
    fi
  elif ! tools_form serena && command -v uv >/dev/null 2>&1; then
    uv_bin="$(uv tool dir --bin 2>/dev/null)" || uv_bin=""
    if [[ -n "$uv_bin" && -x "$uv_bin/serena" ]] && tools_form "$uv_bin/serena"; then
      upgraded=1 # uv's own serena is new already; another one comes first on PATH
    else
      log "$(old_why); upgrading to $target"
      serena_2 "$(serena_version)" ||
        log "serena 2 rewrites each registered project's .serena/project.yml on its first start; a serena before 1.7.0 cannot read them afterwards"
      if uv tool install --force --quiet "$SERENA_SRC"; then upgraded=1 after=" after the upgrade"; else warn "serena upgrade failed"; fi
    fi
  fi
  if command -v serena >/dev/null 2>&1; then
    # The tools interface: one MCP tool per operation, as before serena 2. Its
    # default for a new config, REPL, runs Python inside the server, out of
    # reach of bash-guard.py and the sandbox; settings.json denies that tool.
    SERENA_ARGS=(start-mcp-server --context claude-code --project-from-cwd)
    if tools_form serena; then
      SERENA_ARGS+=(--agent-interface tools)
      if ! command -v uv >/dev/null 2>&1 && ! command -v uvx >/dev/null 2>&1; then
        warn "serena's Python language server needs uv or uvx. Neither is on PATH here. Add one to the MCP server's PATH."
      fi
    elif [[ "$upgraded" == 1 ]]; then
      # A serena that uv did not install (pip, pipx) in a folder before uv's.
      have="$(serena_version)"
      warn "serena ${have:+$have }is still first on PATH ($(command -v serena))$after: registering it without --agent-interface tools. uv put serena 2 in ${uv_bin:-the folder that uv tool dir --bin names}; put that folder first on PATH or remove the older serena, then run the installer again"
    else
      warn "$(old_why); registering it without --agent-interface tools. $fix"
    fi
    CJ="$HOME/.claude.json"
    [[ -f "$CJ" ]] && cp -p "$CJ" "$CJ.bak-$TS"
    python3 -I - "$CJ" "${SERENA_ARGS[@]}" <<'PY'
import json, os, sys
p = sys.argv[1]
try:
    data = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {}
except json.JSONDecodeError as exc:
    sys.exit(f"[install][warn] {p} is not valid JSON ({exc}); serena not registered")
if not isinstance(data, dict) or not isinstance(data.setdefault("mcpServers", {}), dict):
    sys.exit(f"[install][warn] unexpected shape in {p}; serena not registered")
data["mcpServers"]["serena"] = {
    "type": "stdio",
    "command": "serena",
    "args": sys.argv[2:],
}
tmp = p + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(data, f, indent=2)
    f.write("\n")
os.replace(tmp, p)
PY
    log "serena registered in ~/.claude.json (user scope)"
  fi
fi

# ---------- global git hooks ----------
GH="$CLAUDE_HOME/git-hooks"
GH_Q="$(printf %q "$GH")" # the path as a shell reads it, for a line to paste
CUR="$(git config --global --get core.hooksPath || true)"
if [[ "$CUR" == "$GH" ]]; then
  log "git: core.hooksPath already $GH"
elif [[ -n "$CUR" ]]; then
  warn "git: global core.hooksPath is $CUR; left alone. To use the kit hooks: git config --global core.hooksPath $GH_Q"
else
  ans="${PIPELINEKIT_GIT_HOOKS:-}"
  if [[ -z "$ans" && -t 0 ]]; then
    read -r -p "[install] Set global git core.hooksPath to $GH (commit-msg checks the message, pre-commit and pre-merge-commit check the never-stage list, gitleaks and file size, pre-push guards main)? [y/N] " ans
  fi
  if [[ "$ans" =~ ^(1|y|Y|yes)$ ]]; then
    git config --global core.hooksPath "$GH" && log "git: core.hooksPath -> $GH"
  else
    log "git: global hooks not enabled (enable later: git config --global core.hooksPath $GH_Q)"
  fi
fi
# A repo with its own local core.hooksPath (husky, pre-commit, ...) overrides the global one.
command -v gitleaks >/dev/null || warn "gitleaks not installed: pre-commit will warn and allow"
# Old per-repo install of this kit: remove the dangling commit-msg symlink and the dispatcher.
if GIT_COMMON="$(git -C "$REPO_ROOT" rev-parse --git-common-dir 2>/dev/null)"; then
  [[ "$GIT_COMMON" = /* ]] || GIT_COMMON="$REPO_ROOT/$GIT_COMMON"
  if [[ "$(readlink "$GIT_COMMON/hooks/commit-msg" 2>/dev/null)" == *commit-msg-wrapper.sh ]]; then
    rm -f "$GIT_COMMON/hooks/commit-msg"
  fi
  if head -2 "$GIT_COMMON/hooks/pre-commit" 2>/dev/null | grep -qF '# pipelinekit pre-commit dispatcher'; then
    rm -f "$GIT_COMMON/hooks/pre-commit"
  fi
fi

# ---------- manifest ----------
# What this install consists of; scripts/verify.sh and the /kit command compare
# the live files and settings against it. Written last so it records the final state.
CLAUDE_HOME="$CLAUDE_HOME" CLAUDE_INSTALL_SKIP_SERENA="${CLAUDE_INSTALL_SKIP_SERENA:-0}" \
  python3 "$REPO_ROOT/claude/skills/kit/check.py" --write-manifest "$REPO_ROOT"
log "manifest: $CLAUDE_HOME/pipelinekit/manifest.json"

# ---------- verify ----------
# The agents are copied whatever the verification finds, so the closing line
# is shown either way; a failed verification still fails the install.
rc=0
CLAUDE_HOME="$CLAUDE_HOME" bash "$REPO_ROOT/scripts/verify.sh" || rc=$?
log "start a new session to load the agents (kit-planner, kit-builder, kit-judge, kit-strong-judge, kit-sweeper)"
exit "$rc"
