#!/usr/bin/env bash
# pipelinekit installer. Overlays claude/ into $CLAUDE_HOME in place.
# Idempotent: re-run to update. Never moves or deletes $CLAUDE_HOME and never
# touches projects/, sessions/, jobs/, plugins/, todos/ or credentials.
#
# Env:
#   CLAUDE_HOME     target dir (default: $HOME/.claude)
#   USER_NAME       identity for CLAUDE.md (default: git config user.name)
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
TS="$(date +%Y%m%d-%H%M%S)"
# Keep in sync with .mcp.json / .mcp.json.template.
SERENA_REF="${SERENA_REF:-9b292a6c8b03c8306f117efeabb0ea7afdb0b3c0}"

KIT_SKILLS=(dotnet-conventions deploy exchange-api-keys docs-writer frontend-design mobile kit ship judge-loop garden)
KIT_AGENTS=(kit-planner.md kit-builder.md kit-judge.md kit-strong-judge.md kit-sweeper.md)
# Skills whose tests/ stay in the repo; the same list as NO_TESTS_SKILLS in check_base.py.
NO_TESTS_SKILLS=(judge-loop)
# Shipped by earlier versions. Removed on upgrade only if unmodified (see kit_file).
RETIRED_SKILLS=(commit-conventions security-conventions expo ios)
RETIRED_HOOKS=(block-dangerous-commands.sh block-push-main.sh block-stage-sensitive.sh env-scrub.py
  validate-commit-msg.sh pre-edit-protect.sh scan-tool-output.sh commit-msg-wrapper.sh
  scan-secrets-staged.sh _pathguard.py _promptguard.py _never_stage_match.py denial_tracker.py __init__.py)
RETIRED_AGENTS=(docs-writer.md)

log()  { printf '[install] %s\n' "$*"; }
warn() { printf '[install][warn] %s\n' "$*" >&2; }
die()  { printf '[install][error] %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<EOF
pipelinekit v$VERSION
Usage: bash scripts/install.sh [--no-serena] [--git-hooks|--no-git-hooks] [--help]

Copies hooks, git hooks, skills, the agents kit-planner, kit-builder,
kit-judge, kit-strong-judge and kit-sweeper, and config into \$CLAUDE_HOME (default ~/.claude),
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
log "pipelinekit v$VERSION -> $CLAUDE_HOME"
mkdir -p "$CLAUDE_HOME"/{hooks,git-hooks,skills,agents,config}

# kit_file <installed file> <repo path>: true if the installed file is
# byte-identical to a committed version of <repo path>, i.e. this kit put it
# there and nobody edited it. Needs git history; without it nothing is removed.
kit_file() {
  local h
  [[ -f "$1" ]] || return 1
  h="$(git -C "$REPO_ROOT" hash-object "$1" 2>/dev/null)" || return 1
  git -C "$REPO_ROOT" rev-list --all --objects -- "$2" 2>/dev/null | grep -qxF "$h $2"
}

# ---------- files ----------
# Your own files of a kit name are moved aside before any kit file is
# copied: an install that stops on one has copied nothing yet.
# Where your own files of a kit name are kept: an absolute path without a
# doubled slash, whether CLAUDE_HOME is relative or ends in a slash.
BACKUPS="$(CDPATH='' cd -- "$CLAUDE_HOME" && pwd)/pipelinekit/backup"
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
  FD_BACKUP="$BACKUPS/skills-frontend-design-$(date -u +%Y%m%dT%H%M%SZ)"
  # A read-only folder or a file named backup: one line of ours, not mkdir's or mv's.
  { mkdir -p "$BACKUPS" && mv "$FD" "$FD_BACKUP"; } 2>/dev/null ||
    die "could not move your own skills/frontend-design to $BACKUPS. It is untouched, and the install stopped before copying any kit file. Move or rename it yourself, then run the installer again."
  log "kept your own frontend-design skill in $FD_BACKUP"
fi
# agents/ is the user's folder too: only the kit's five files are touched. A
# link is removed (never followed). A file the last install did not list in its
# manifest, that differs from the kit's and that is no committed version of it
# (an install that stopped before its manifest leaves the kit's old text) is
# moved to a backup once, and so is anything else of that name. A missing or
# damaged manifest lists nothing.
listed_files="$(python3 -I -c 'import json, sys
m = json.load(open(sys.argv[1], encoding="utf-8"))
f = m.get("files") if isinstance(m, dict) else None
for k in f if isinstance(f, dict) else ():
    if "\n" not in k and "\r" not in k:
        print(k)' "$CLAUDE_HOME/pipelinekit/manifest.json" 2>/dev/null)" || listed_files=""
for a in "${KIT_AGENTS[@]}"; do
  dst="$CLAUDE_HOME/agents/$a"
  if [[ -L "$dst" ]]; then
    rm -f "$dst"
    log "removed the link agents/$a (its target is untouched)"
  elif [[ -e "$dst" ]] && { [[ ! -f "$dst" ]] || { ! cmp -s "$dst" "$REPO_ROOT/claude/agents/$a" &&
    ! grep -qxF "agents/$a" <<<"$listed_files" && ! kit_file "$dst" "claude/agents/$a"; }; }; then
    backup="$BACKUPS/agents-$a-$TS"
    # A read-only folder or a file named backup: one line of ours, not mkdir's or mv's.
    { mkdir -p "$BACKUPS" && mv "$dst" "$backup"; } 2>/dev/null ||
      die "could not move your own agents/$a to $BACKUPS. It is untouched, and the install stopped before copying any kit file. Move or rename it yourself, then run the installer again."
    log "kept your own $a in $backup"
  fi
done
# Hooks: copy runtime files only (tests stay in the repo).
find "$REPO_ROOT/claude/hooks" -maxdepth 1 -type f \( -name '*.sh' -o -name '*.py' \) \
  -exec cp -p {} "$CLAUDE_HOME/hooks/" \;
chmod +x "$CLAUDE_HOME"/hooks/*.sh "$CLAUDE_HOME"/hooks/*.py
cp -p "$REPO_ROOT"/claude/git-hooks/* "$CLAUDE_HOME/git-hooks/"
chmod +x "$CLAUDE_HOME"/git-hooks/*
for s in "${KIT_SKILLS[@]}"; do
  rm -rf "${CLAUDE_HOME:?}/skills/$s"
  cp -R "$REPO_ROOT/claude/skills/$s" "$CLAUDE_HOME/skills/$s"
done
for s in "${NO_TESTS_SKILLS[@]}"; do
  rm -rf "${CLAUDE_HOME:?}/skills/$s/tests"
done
find "$CLAUDE_HOME/skills" -name __pycache__ -type d -prune -exec rm -rf {} +
chmod +x "$CLAUDE_HOME/skills/kit/check.py" "$CLAUDE_HOME/skills/ship/ship.py" \
  "$CLAUDE_HOME/skills/judge-loop/loop.py" "$CLAUDE_HOME/skills/garden/garden.py"
# judge-loop in another home: the judge-loop and ship skills name its helper as
# ~/.claude/...; from another home that path is wrong, so the installed copies
# name this home
# instead, right after the copy (an install that stops later still leaves a
# skill that names its home) and before the manifest hashes it. Only an
# absolute path that a permission pattern can hold is written in.
if [[ "$CLAUDE_HOME" != "$HOME/.claude" ]]; then
  if [[ "$CLAUDE_HOME" =~ ^/[A-Za-z0-9._/@+-]+$ ]]; then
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
  else
    warn "judge-loop: CLAUDE_HOME is not an absolute path a permission pattern can hold; the judge-loop and ship skills still name ~/.claude and will not find loop.py from this home: install into an absolute path of letters, digits and ._/@+-"
  fi
fi
# The kit's agents, now that your own files of those names are moved aside.
for a in "${KIT_AGENTS[@]}"; do
  rm -f "$CLAUDE_HOME/agents/$a"
  cp "$REPO_ROOT/claude/agents/$a" "$CLAUDE_HOME/agents/$a"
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
for h in "${RETIRED_HOOKS[@]}"; do
  [[ -e "$CLAUDE_HOME/hooks/$h" ]] || continue
  retire "$CLAUDE_HOME/hooks/$h" "claude/hooks/$h" -f "$CLAUDE_HOME/hooks/$h"
done
rm -rf "${CLAUDE_HOME:?}/hooks/__pycache__"
for a in "${RETIRED_AGENTS[@]}"; do
  [[ -e "$CLAUDE_HOME/agents/$a" ]] || continue
  retire "$CLAUDE_HOME/agents/$a" "claude/agents/$a" -f "$CLAUDE_HOME/agents/$a"
done

# ---------- CLAUDE.md ----------
USER_NAME="${USER_NAME:-$(git config --global user.name 2>/dev/null || echo "$USER")}"
USER_EMAIL="${USER_EMAIL:-$(git config --global user.email 2>/dev/null || echo "")}"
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

local_at = next((i for i, l in enumerate(old) if l.rstrip() == LOCAL), len(old))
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
            and re.fullmatch(r"Identity: [^<>]* <[^<>\s]*>\.", old[i+2])):
        fields.add(i + 2)
        identity = True
    if not pair and old[i:i+2] == ["## User Identity", ""] and i + 3 < local_at:
        if ("- Name: ${USER_NAME}\n- Email: ${USER_EMAIL}" in previous
                and re.fullmatch(r"- Name: .+", old[i+2])
                and re.fullmatch(r"- Email: \S+@\S+", old[i+3])):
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

# Above "## Local", units: a fenced code block is one (the user's when any
# line of it is; a fence that is never closed is a line of its own), every
# other line is one. Moved units that were apart get a blank line between.
# In a file that is no kit file (no kit header) every line is the user's.
# A fence closes only on a run of its mark at least as long as the opener.
# The warning names what is inside a block, not its fence lines.
have = {l.rstrip() for l in old[:local_at]}
kit = "# User-Level Instructions" in have
moved, named, at, last = [], [], 0, None
while at < local_at:
    line, end = old[at], at + 1
    if line.lstrip().startswith(("```", "~~~")):
        mark = line.lstrip()[0]
        size = len(line.lstrip()) - len(line.lstrip().lstrip(mark))
        while end < local_at and not (len(old[end].strip()) >= size and set(old[end].strip()) == {mark}):
            end += 1
        end = end + 1 if end < local_at else at + 1
    lines = old[at:end]
    if line.strip() and at not in fields and not (kit and all(l.rstrip() in exact for l in lines)):
        if moved and last != at:
            moved.append("")
        moved.extend(l.rstrip() for l in lines)
        named.extend([l for l in lines[1:-1] if l.strip()] or lines[:1])
        last = end
    at = end
local = kept + ([""] if kept and moved else []) + moved
if local:
    with open(new_path, "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(rendered.rstrip("\n") + "\n\n" + LOCAL + "\n\n" + "\n".join(local) + "\n")
# Kit lines of the replaced template that the old file lacks: edited or deleted.
edited = kit and any(
    l.strip() and "${" not in l and l.rstrip() not in have for l in previous.splitlines())
if named:
    def shown(line):
        line = "".join(ch if ch.isprintable() else "?" for ch in line.strip())
        return "'" + (line if len(line) <= 80 else line[:77] + "...") + "'"
    names = ", ".join(shown(line) for line in named[:5])
    more = f" and {len(named) - 5} more" if len(named) > 5 else ""
    many = len(named) != 1
    back = (" The kit lines your file lacked are back in their sections; where a kept line "
            "is your edit of one, delete the version you do not want.") if edited else ""
    older = (" Some may be rules of an older kit release: this checkout has no history "
             "to tell them apart.") if guessed else ""
    print(f"CLAUDE.md: kept {len(named)} line{'s' * many} of yours that the kit's template "
          f"does not have; {'they are' if many else 'it is'} now under '{LOCAL}' at the end of "
          f"the file (the old file is in {bak}): {names}{more}.{back}{older}")
PY
then
  rm -f "$RENDERED" "$MOVED_FILE"
  die "the install stopped before writing CLAUDE.md; your CLAUDE.md is untouched. Fix the error above, then run the installer again."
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
import json, os, re, shlex, sys

sys.dont_write_bytecode = True  # leave no __pycache__ in the checkout
sys.path.insert(0, sys.argv[3])
from hook_command import program, split, words  # read as a shell reads a command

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

# Hook commands use ${CLAUDE_HOME}; permission rules keep a literal ~/.claude/...
tmpl = json.loads(open(sys.argv[2], encoding="utf-8").read().replace("${CLAUDE_HOME}", home))
KIT_SCRIPTS = {os.path.basename(h["command"]) for gs in tmpl["hooks"].values() for g in gs for h in g["hooks"]}
# Hooks and helpers that earlier kit versions wired into settings.json.
REMOVED = {"block-dangerous-commands.sh", "block-push-main.sh", "block-stage-sensitive.sh", "env-scrub.py",
           "validate-commit-msg.sh", "pre-edit-protect.sh", "scan-tool-output.sh", "denial_tracker.py",
           "_pathguard.py", "_promptguard.py", "_never_stage_match.py"}

prefixes = (hooks_dir + "/", "~/.claude/hooks/", "$HOME/.claude/hooks/", "${HOME}/.claude/hooks/")

def script(cmd):
    # None unless the command surely runs a plain file under the hooks folder.
    first = program(cmd if isinstance(cmd, str) else "")
    name = next((first[len(p):] for p in prefixes if first.startswith(p)), None)
    return name if name and re.fullmatch(r"[\w./-]+", name) else None

def extended(cmd):
    # Words after the script, a second command after ; && | and the like, or
    # a script inside a command string (bash -c "...").
    lexer = shlex.shlex(" ".join(cmd.split()), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        return bool(split(cmd)[1]) or len(list(lexer)) != len(words(cmd)) or program(cmd) not in words(cmd)
    except ValueError:
        return True

hooks = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
removed = []
for event in list(hooks):
    groups = []
    for g in hooks[event] if isinstance(hooks[event], list) else []:
        kept = []
        for h in g.get("hooks", []) if isinstance(g, dict) else []:
            name = script(h.get("command"))
            if name is None:
                kept.append(h)
            elif name in KIT_SCRIPTS:
                # Re-added from the template below; named when it did more.
                if extended(h["command"]):
                    removed.append(h["command"])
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
perms = data.get("permissions") if isinstance(data.get("permissions"), dict) else {}
for kind in ("deny", "ask"):
    mine = tmpl["permissions"][kind]
    theirs = perms.get(kind) if isinstance(perms.get(kind), list) else []
    perms[kind] = [r for r in theirs if r not in mine] + mine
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
print(f"[install] settings.json: {added} kit hooks, -{len(removed)} stale hook entries, "
      f"{len(tmpl['permissions']['deny'])} deny + {len(tmpl['permissions']['ask'])} ask rules, "
      "attribution off")
for c in removed:
    print(f"[install]   removed: {c}")
PY

# ---------- serena MCP ----------
if [[ "${CLAUDE_INSTALL_SKIP_SERENA:-0}" == "1" ]]; then
  log "serena: skipped"
else
  if [[ "$SERENA_REF" == "main" && "${SERENA_ALLOW_ROLLING:-0}" != "1" ]]; then
    die "SERENA_REF=main is a rolling ref; pin a commit SHA or set SERENA_ALLOW_ROLLING=1"
  fi
  if ! command -v serena >/dev/null 2>&1; then
    if command -v uv >/dev/null 2>&1; then
      log "installing serena @ $SERENA_REF"
      uv tool install --quiet "git+https://github.com/oraios/serena@${SERENA_REF}" || warn "serena install failed"
    else
      warn "serena: uv not found (curl -LsSf https://astral.sh/uv/install.sh | sh); skipping"
    fi
  fi
  if command -v serena >/dev/null 2>&1; then
    CJ="$HOME/.claude.json"
    [[ -f "$CJ" ]] && cp -p "$CJ" "$CJ.bak-$TS"
    python3 -I - "$CJ" <<'PY'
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
    "args": ["start-mcp-server", "--context", "claude-code", "--project-from-cwd"],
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
CUR="$(git config --global --get core.hooksPath || true)"
if [[ "$CUR" == "$GH" ]]; then
  log "git: core.hooksPath already $GH"
elif [[ -n "$CUR" ]]; then
  warn "git: global core.hooksPath is $CUR; left alone. To use the kit hooks: git config --global core.hooksPath $GH"
else
  ans="${PIPELINEKIT_GIT_HOOKS:-}"
  if [[ -z "$ans" && -t 0 ]]; then
    read -r -p "[install] Set global git core.hooksPath to $GH (commit-msg, pre-commit gitleaks and file size, pre-merge-commit file size, pre-push main guard)? [y/N] " ans
  fi
  if [[ "$ans" =~ ^(1|y|Y|yes)$ ]]; then
    git config --global core.hooksPath "$GH" && log "git: core.hooksPath -> $GH"
  else
    log "git: global hooks not enabled (enable later: git config --global core.hooksPath $GH)"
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
