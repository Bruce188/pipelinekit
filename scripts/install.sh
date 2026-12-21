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

KIT_SKILLS=(dotnet-conventions deploy exchange-api-keys docs-writer frontend-design mobile kit ship judge-loop)
KIT_AGENTS=(kit-planner.md kit-builder.md kit-judge.md)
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

Copies hooks, git hooks, skills, the agents kit-planner, kit-builder and
kit-judge, and config into \$CLAUDE_HOME (default ~/.claude),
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
# Hooks: copy runtime files only (tests stay in the repo).
find "$REPO_ROOT/claude/hooks" -maxdepth 1 -type f \( -name '*.sh' -o -name '*.py' \) \
  -exec cp -p {} "$CLAUDE_HOME/hooks/" \;
chmod +x "$CLAUDE_HOME"/hooks/*.sh "$CLAUDE_HOME"/hooks/*.py
cp -p "$REPO_ROOT"/claude/git-hooks/* "$CLAUDE_HOME/git-hooks/"
chmod +x "$CLAUDE_HOME"/git-hooks/*
# frontend-design is a public skill name, so a user may already have a folder of
# that name; the kit owns it from now on. A link is removed (never followed); a
# folder the kit did not install and that differs from the kit's is moved to a
# backup once, and so is anything else of that name (a file is never the kit's).
# A missing or damaged manifest counts as "not installed by the kit".
FD="$CLAUDE_HOME/skills/frontend-design"
listed=0
if python3 -c 'import json,sys; m=json.load(open(sys.argv[1])); s=m.get("skills"); sys.exit(0 if isinstance(s,list) and "frontend-design" in s else 1)' "$CLAUDE_HOME/pipelinekit/manifest.json" 2>/dev/null; then
  listed=1
fi
if [[ -L "$FD" ]]; then
  target="$(readlink "$FD" || true)"
  rm -f "$FD"
  log "removed the link skills/frontend-design -> $target"
elif [[ -e "$FD" ]] && { [[ ! -d "$FD" ]] || { [[ "$listed" == 0 ]] &&
  ! diff -rq "$FD" "$REPO_ROOT/claude/skills/frontend-design" >/dev/null 2>&1; }; }; then
  FD_BACKUPS="$CLAUDE_HOME/pipelinekit/backup"
  FD_BACKUP="$FD_BACKUPS/skills-frontend-design-$(date -u +%Y%m%dT%H%M%SZ)"
  # A read-only folder or a file named backup: one line of ours, not mkdir's or mv's.
  { mkdir -p "$FD_BACKUPS" && mv "$FD" "$FD_BACKUP"; } 2>/dev/null ||
    die "could not move your own skills/frontend-design to $FD_BACKUPS. It is untouched and the skills were not installed. Move or rename it yourself, then run the installer again."
  log "kept your own frontend-design skill in $FD_BACKUP"
fi
for s in "${KIT_SKILLS[@]}"; do
  rm -rf "${CLAUDE_HOME:?}/skills/$s"
  cp -R "$REPO_ROOT/claude/skills/$s" "$CLAUDE_HOME/skills/$s"
done
find "$CLAUDE_HOME/skills" -name __pycache__ -type d -prune -exec rm -rf {} +
chmod +x "$CLAUDE_HOME/skills/kit/check.py" "$CLAUDE_HOME/skills/ship/ship.py" \
  "$CLAUDE_HOME/skills/judge-loop/loop.py"
# judge-loop in another home: the judge-loop and ship skills name its helper as
# ~/.claude/...; from another home that path is wrong, so the installed copies
# name this home
# instead, right after the copy (an install that stops later still leaves a
# skill that names its home) and before the manifest hashes it. Only an
# absolute path that a permission pattern can hold is written in.
if [[ "$CLAUDE_HOME" != "$HOME/.claude" ]]; then
  if [[ "$CLAUDE_HOME" =~ ^/[A-Za-z0-9._/@+-]+$ ]]; then
    python3 - "$CLAUDE_HOME" "$CLAUDE_HOME/skills/judge-loop/SKILL.md" \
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
# agents/ is the user's folder too: only the kit's three files are touched. A
# link is removed (never followed). A file the last install did not list in its
# manifest and that differs from the kit's is moved to a backup once, and so is
# anything else of that name. A missing or damaged manifest lists nothing.
listed_files="$(python3 -c 'import json, sys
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
    ! grep -qxF "agents/$a" <<<"$listed_files"; }; }; then
    backup="$CLAUDE_HOME/pipelinekit/backup/agents-$a-$TS"
    # A read-only folder or a file named backup: one line of ours, not mkdir's or mv's.
    { mkdir -p "$CLAUDE_HOME/pipelinekit/backup" && mv "$dst" "$backup"; } 2>/dev/null ||
      die "could not move your own agents/$a to $CLAUDE_HOME/pipelinekit/backup. It is untouched and the kit's $a was not installed. Move or rename it yourself, then run the installer again."
    log "kept your own $a in $backup"
  fi
  rm -f "$dst"
  cp "$REPO_ROOT/claude/agents/$a" "$dst"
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
CLAUDE_HOME="$CLAUDE_HOME" USER_NAME="$USER_NAME" USER_EMAIL="$USER_EMAIL" python3 - \
  "$REPO_ROOT/claude/CLAUDE.md.template" "$RENDERED" <<'PY'
import os, sys
s = open(sys.argv[1], encoding="utf-8").read()
for k in ("CLAUDE_HOME", "USER_NAME", "USER_EMAIL"):
    s = s.replace("${%s}" % k, os.environ[k])
open(sys.argv[2], "w", encoding="utf-8").write(s)
PY
# The old file's lines that no version of the kit's template holds are the
# user's own: they go under "## Local" at the end of the new file, and the
# installer names the ones it moved there. What is under "## Local" in the old
# file is kept as it is, kit lines too.
CLAUDE_MD="$CLAUDE_HOME/CLAUDE.md"
# No heredoc inside $(...): bash 3.2 (macOS) cannot parse that.
if ! CLAUDE_HOME="$CLAUDE_HOME" USER_NAME="$USER_NAME" USER_EMAIL="$USER_EMAIL" python3 - \
  "$CLAUDE_MD" "$RENDERED" "$REPO_ROOT" "$CLAUDE_MD.bak-$TS" >"$RENDERED.moved" <<'PY'
import os, re, subprocess, sys

old_path, new_path, repo, bak = sys.argv[1:]
LOCAL = "## Local"
TEMPLATE = "claude/CLAUDE.md.template"
FILLED = r"\$\{(CLAUDE_HOME|USER_NAME|USER_EMAIL)\}"
# The message names a line as it is, whatever the locale can show.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if not os.path.isfile(old_path):
    sys.exit(0)
try:
    # Bytes that are not UTF-8 go back out as they came in.
    old = open(old_path, encoding="utf-8-sig", errors="surrogateescape").read().splitlines()
except OSError as exc:
    sys.exit(f"[install][error] cannot read {old_path} ({exc.strerror}); it is untouched")
rendered = open(new_path, encoding="utf-8").read()

# Every committed version of the template, and the one being installed.
# Without the history (a shallow clone, a copy without .git) only the
# installed one counts, and the message says so.
texts = [open(os.path.join(repo, TEMPLATE), encoding="utf-8").read()]
try:
    shallow = subprocess.run(["git", "-C", repo, "rev-parse", "--is-shallow-repository"],
                             capture_output=True, text=True, timeout=60)
    objs = subprocess.run(["git", "-C", repo, "rev-list", "--all", "--objects", "--", TEMPLATE],
                          capture_output=True, text=True, timeout=60).stdout.split("\n")
    blobs = sorted({o.split(" ", 1)[0] for o in objs if o.endswith(" " + TEMPLATE)})
    data = subprocess.run(["git", "-C", repo, "cat-file", "--batch"], input="\n".join(blobs).encode() + b"\n",
                          capture_output=True, timeout=60).stdout if blobs else b""
    blind = shallow.returncode != 0 or shallow.stdout.strip() != "false" or not data
except (OSError, subprocess.SubprocessError):
    data, blind = b"", True
at = 0
while at < len(data):
    nl = data.find(b"\n", at)
    head = data[at:nl].split() if nl >= 0 else []
    if len(head) != 3 or head[1] != b"blob":
        break
    size = int(head[2])
    texts.append(data[nl + 1:nl + 1 + size].decode("utf-8", "replace"))
    at = nl + 1 + size + 1


def fence(line):
    """The fence a line opens ("```", "~~~~", ...); empty if none."""
    m = re.match(r"`{3,}|~{3,}", line.strip())
    return m.group(0) if m else ""


def units(lines, stops=(), kit=None):
    """(start, end) of each unit: a fenced code block is one; a fence that is
    never closed is a line of its own, as is every other line. So is a fence
    left open: one whose block runs past a "## Local" line or holds another
    fence, with a line in stops followed by a kit line before that."""
    out, at = [], 0
    while at < len(lines):
        end, mark = at + 1, fence(lines[at])
        if mark:
            close = next((j for j in range(at + 1, len(lines)) if len(lines[j].strip()) >= len(mark)
                          and set(lines[j].strip()) == {mark[0]}), None)
            if close is not None:
                upto = next((j for j in range(at + 1, close) if lines[j].rstrip() == LOCAL), close)
                crossed = upto < close or any(fence(l) for l in lines[at + 1:close])
                if not crossed or not any(lines[j].rstrip() in stops and kit(next((l for l in lines[j + 1:upto] if l.strip()), ""))
                                          for j in range(at + 1, upto)):
                    end = close + 1
        out.append((at, end))
        at = end
    return out


# A value the installer fills in matches the one it fills in now. In a line
# with two of them (the identity line) they match any name and address, so an
# identity line with an old name is the kit's too.
ANY = {"CLAUDE_HOME": r"\S+", "USER_NAME": r"[^<>]*", "USER_EMAIL": r"(?:[^\s<>@]+@[^\s<>]+)?"}
exact, patterns, headings, current = {LOCAL}, set(), set(), None
for text in texts:
    lines = text.splitlines()
    for line in lines:
        parts = re.split(FILLED, line.rstrip())
        if len(parts) == 3:
            exact.add((parts[0] + os.environ[parts[1]] + parts[2]).rstrip())
        elif len(parts) > 3:
            exact.add("".join(os.environ[p] if i % 2 else p for i, p in enumerate(parts)).rstrip())
            patterns.add("".join(ANY[p] if i % 2 else re.escape(p) for i, p in enumerate(parts)))
        else:
            exact.add(parts[0])
    # The template's headings, outside its fenced blocks.
    found = {lines[a].rstrip() for a, b in units(lines) if b == a + 1 and lines[a].startswith("#")}
    headings |= found
    current = found if current is None else current
patterns = [re.compile(p) for p in patterns]


def kit(line):
    line = line.rstrip()
    return line in exact or any(p.fullmatch(line) for p in patterns)


# A fence the user left open ends at the next kit heading.
parts = units(old, headings, kit)
alone = [a for a, b in parts if b == a + 1]


def kit_section(i, seen):
    """Whether line i starts a section of the installed template that is not
    above it: its heading, then a kit line."""
    after = next((l for l in old[i + 1:] if l.strip()), None)
    return old[i].rstrip() in current - seen and after is not None and kit(after)


# "## Local" is the first such line, outside a fenced block, with no kit
# section after it that is not also above it. One the user wrote mid-file, or
# in a fenced block, is a line like any other.
local_at, seen = len(old), set()
for n, i in enumerate(alone):
    if old[i].rstrip() == LOCAL and not any(kit_section(j, seen) for j in alone[n + 1:]):
        local_at = i
        break
    seen.add(old[i].rstrip())
kept = old[local_at + 1:]
while kept and not kept[0].strip():
    kept.pop(0)
while kept and not kept[-1].strip():
    kept.pop()

# Above "## Local", a unit is the user's when any line of it is. Moved units
# that were apart get a blank line between.
moved, last = [], None
for a, b in (p for p in parts if p[0] < local_at):
    lines = old[a:b]
    if lines[0].strip() and not all(kit(l) for l in lines):
        if moved and last != a:
            moved.append("")
        moved.extend(l.rstrip() for l in lines)
        last = b
local = kept + ([""] if kept and moved else []) + moved
if local:
    with open(new_path, "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(rendered.rstrip("\n") + "\n\n" + LOCAL + "\n\n" + "\n".join(local) + "\n")
named = [line for line in moved if line]
if named:
    def shown(line):
        line = "".join(ch if ch.isprintable() else "?" for ch in line.strip())
        return "'" + (line if len(line) <= 80 else line[:77] + "...") + "'"
    names = ", ".join(shown(line) for line in named[:5])
    more = f" and {len(named) - 5} more" if len(named) > 5 else ""
    which = "the kit's template does not have" if blind else "no version of the kit's template has"
    blind = (". The kit's checkout has no history of its template (a shallow clone or a copy without "
             ".git), so lines of older kit versions may be among them" if blind else "")
    print(f"CLAUDE.md: kept {len(named)} line{'s' * (len(named) != 1)} of yours that {which}; they are "
          f"now under '{LOCAL}' at the end of the file (the old file is in {bak}): {names}{more}{blind}")
PY
then
  rm -f "$RENDERED" "$RENDERED.moved"
  die "the install stopped before writing CLAUDE.md; your CLAUDE.md is untouched. Fix the error above, then run the installer again."
fi
MOVED="$(cat "$RENDERED.moved")"
rm -f "$RENDERED.moved"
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
CLAUDE_HOME="$CLAUDE_HOME" python3 - "$SETTINGS" "$REPO_ROOT/claude/config/settings.template.json" \
  "$REPO_ROOT/claude/skills/kit" <<'PY'
import json, os, sys

sys.dont_write_bytecode = True  # leave no __pycache__ in the checkout
sys.path.insert(0, sys.argv[3])
from hook_command import program  # the script a command runs, also after python3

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
    first = program(cmd if isinstance(cmd, str) else "")
    return next((first[len(p):] for p in prefixes if first.startswith(p)), None)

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
                pass  # re-added from the template below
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
    python3 - "$CJ" <<'PY'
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
CLAUDE_HOME="$CLAUDE_HOME" bash "$REPO_ROOT/scripts/verify.sh"
log "start a new session to load the agents (kit-planner, kit-builder, kit-judge)"
