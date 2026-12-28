#!/usr/bin/env bash
# The installer's serena step, against a fake uv and a fake serena in throwaway
# homes. PATH holds only the fakes and the system folders, so no serena or uv
# of the caller's is found or run.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
REF="$(sed -n 's/^SERENA_PIN=\([0-9a-f]*\)$/\1/p' "$REPO_ROOT/scripts/install.sh")"
[[ "$REF" =~ ^[0-9a-f]{40}$ ]] || { echo "test_install_serena: no pinned SERENA_REF in install.sh" >&2; exit 1; }
NEW="start-mcp-server --context claude-code --project-from-cwd --agent-interface tools"
OLD="start-mcp-server --context claude-code --project-from-cwd"

# The project .mcp.json files pin the same commit as the installer.
for f in .mcp.json .mcp.json.template; do
  python3 - "$REPO_ROOT/$f" "$REF" <<'PY'
import json, sys
path, ref = sys.argv[1:]
args = json.load(open(path, encoding="utf-8"))["mcpServers"]["serena"]["args"]
assert f"git+https://github.com/oraios/serena@{ref}" in args, (path, args)
assert args[-2:] == ["--agent-interface", "tools"], (path, args)
PY
done
if grep -rhoE 'oraios/serena @ ?[0-9a-f]{40}|serena@[0-9a-f]{40}|\([0-9a-f]{40}\)' "$REPO_ROOT/.mcp.json" "$REPO_ROOT/.mcp.json.template" |
  grep -v "$REF" | grep -q .; then
  echo "test_install_serena: a .mcp.json comment names another serena commit" >&2; exit 1
fi

# fake_serena <bin> <version> [tools]: a serena that answers --version and
# start-mcp-server --help as the real ones do. Installed with uv in a throwaway
# home, serena 1.x at 9b292a6 prints "Serena 1.5.4.dev0" and serena 2.1.0 at
# 5e4f5cd prints "Serena 2.1.0". The help of 2.1.0 names the option on the line
#   "  --agent-interface [tools|repl]  Override the configured agent interface:"
# and the help of 9b292a6 ("Usage: serena start-mcp-server [OPTIONS]" ...) has
# no line naming --agent-interface.
fake_serena() {
  local opt=""
  [ "${3:-}" != tools ] || opt="  --agent-interface [tools|repl]  Override the configured agent interface:"
  printf '#!/bin/sh\n[ "$1" = --version ] && echo "Serena %s" && exit 0\n[ "$1 $2" = "start-mcp-server --help" ] && echo "Usage: serena start-mcp-server [OPTIONS]" && echo "%s" && exit 0\nexit 3\n' "$2" "$opt" >"$1/serena"
  chmod +x "$1/serena"
}
# home <case> [serena version] [uv: ok|fail|nodir|away|awaynodir|none]: a fresh
# home in $H with its bin; with nodir, uv installs but cannot name its bin
# folder; with away, uv's bin folder is $H/uvbin, which is not on PATH.
home() {
  H="$T/$1"
  mkdir -p "$H/bin"
  [ -z "${2:-}" ] || fake_serena "$H/bin" "$2"
  local uvbin="$H/bin"
  case "${3:-ok}" in away*) uvbin="$H/uvbin" && mkdir "$uvbin" ;; esac
  case "${3:-ok}" in
    none) ;;
    *)
      cat >"$H/bin/uv" <<SH
#!/bin/sh
[ "\$1 \$2 \$3" = "tool dir --bin" ] && { case "${3:-ok}" in *nodir) exit 1 ;; esac; echo "$uvbin"; exit 0; }
echo "\$*" >>"$H/uv.log"
[ "${3:-ok}" = fail ] && exit 1
cp "$H/new/serena" "$uvbin/serena"
SH
      # What uv installs: the pinned serena 2.1.0.
      mkdir "$H/new" && fake_serena "$H/new" 2.1.0 tools
      chmod +x "$H/bin/uv" ;;
  esac
}
run_install() { # output in $H/out, stderr also in $H/err; PATH holds $DIRS (default $H/bin)
  local rc=0
  env -u CLAUDE_INSTALL_SKIP_SERENA -u SERENA_REF -u SERENA_ALLOW_ROLLING \
    PATH="${DIRS:-$H/bin}:/usr/bin:/bin" HOME="$H" CLAUDE_HOME="$H/.claude" USER_NAME="Test User" USER_EMAIL="t@example.com" \
    GIT_CONFIG_GLOBAL="$H/.gitconfig" XDG_CONFIG_HOME="$H/.config" GIT_CONFIG_NOSYSTEM=1 \
    PIPELINEKIT_STATE_DIR="$H/state" PIPELINEKIT_GIT_HOOKS=0 \
    bash "$REPO_ROOT/scripts/install.sh" >"$H/out" 2>"$H/err" || rc=$?
  cat "$H/err" >>"$H/out"
  [ "$rc" -eq 0 ] || { echo "test_install_serena: the install ($H) exited $rc" >&2; cat "$H/out" >&2; exit 1; }
}
registered() {
  python3 -c 'import json, sys; print(" ".join(json.load(open(sys.argv[1]))["mcpServers"]["serena"]["args"]))' "$H/.claude.json"
}
expect() { # expect <what> <want> <have>
  [ "$2" = "$3" ] || { echo "test_install_serena: $1: want '$2', have '$3'" >&2; cat "$H/out" >&2; exit 1; }
}

# (a) No serena: installed at the pin and registered with the tools interface.
home a "" ok
# A project can override --agent-interface tools, but cannot opt itself in.
mkdir -p "$H/clone/.serena"
printf '%s\n' 'project_name: clone' 'language_servers: []' 'agent_interface: REPL' >"$H/clone/.serena/project.yml"
(cd "$H/clone" && run_install)
expect "uv call (a)" "tool install --quiet git+https://github.com/oraios/serena@$REF" "$(cat "$H/uv.log")"
grep -qxF "[install] installing serena 2.1.0 ($REF)" "$H/out" ||
  { echo "test_install_serena: no line naming the version installed" >&2; cat "$H/out" >&2; exit 1; }
expect "registration (a)" "$NEW" "$(registered)"

# Check the actual one-session command from the upgrading page without
# executing anything from the page or requiring Claude Code on the runner.
python3 - "$H" "$REPO_ROOT/docs-source/upgrading.md" <<'PY'
import json, shlex, sys
from fnmatch import fnmatchcase
from pathlib import Path

home, page = map(Path, sys.argv[1:])
servers = json.loads((home / ".claude.json").read_text())["mcpServers"]
deny = json.loads((home / ".claude/settings.json").read_text())["permissions"]["deny"]
assert "mcp__serena__serena_repl" in deny, deny

blocks = page.read_text(encoding="utf-8").split("```bash\n")
commands = [b.split("\n```")[0] for b in blocks if b.startswith("claude --strict-mcp-config ")]
assert len(commands) == 1, "expected the trusted-project REPL command in upgrading.md"
*options, config = shlex.split(commands[0])
assert options == ["claude", "--strict-mcp-config", "--mcp-config"], options
[(name, server)] = json.loads(config)["mcpServers"].items()
assert name == "trusted_serena" and name not in servers, name
tool = f"mcp__{name}__serena_repl"
assert f"mcp__{name}" not in deny and not any(fnmatchcase(tool, rule) for rule in deny), deny
assert server == {"command": "serena", "args": [
    "start-mcp-server", "--context", "claude-code", "--project", ".", "--agent-interface", "repl"
]}, server
PY

# (k) No serena, and uv cannot install it: a warning, and nothing registered.
home k "" fail
run_install
grep -qxF '[install][warn] serena install failed' "$H/err" ||
  { echo "test_install_serena: no warning for the failed install" >&2; cat "$H/out" >&2; exit 1; }
test ! -e "$H/.claude.json" || { echo "test_install_serena: a serena was registered without one" >&2; exit 1; }
[ "$(grep -c '^\[install\]\[warn\] serena' "$H/err")" -eq 1 ] ||
  { echo "test_install_serena: more than the one warning for the failed install" >&2; cat "$H/err" >&2; exit 1; }

# (o) No serena, and uv installs it in a folder that is not on PATH: one
# warning naming the folder, and nothing registered. (p) The same when uv
# cannot name the folder: the warning names it by the uv command.
for c in o:"$T/o/uvbin":away p:"the folder that uv tool dir --bin names":awaynodir; do
  home "${c%%:*}" "" "${c##*:}"
  run_install
  dir="${c#*:}" && dir="${dir%:*}"
  grep -qxF "[install][warn] serena: uv installed it in $dir, which is not on PATH, so it is not registered; put that folder on PATH and run the installer again" "$H/err" ||
    { echo "test_install_serena: no warning for a serena off PATH (${c%%:*})" >&2; cat "$H/out" >&2; exit 1; }
  [ "$(grep -c '^\[install\]\[warn\] serena' "$H/err")" -eq 1 ] ||
    { echo "test_install_serena: more than one warning for a serena off PATH (${c%%:*})" >&2; cat "$H/err" >&2; exit 1; }
  test ! -e "$H/.claude.json" || { echo "test_install_serena: a serena off PATH was registered (${c%%:*})" >&2; exit 1; }
done

# (b) A serena 1.x on PATH: upgraded to the pin, with a note that the project
# files move one way, and registered with the tools interface.
home b "1.5.4.dev0" ok
echo '{"keep": 1}' >"$H/.claude.json"
run_install
expect "uv call (b)" "tool install --force --quiet git+https://github.com/oraios/serena@$REF" "$(cat "$H/uv.log")"
grep -qxF "[install] serena 1.5.4.dev0 has no --agent-interface option; upgrading to serena 2.1.0 ($REF)" "$H/out" ||
  { echo "test_install_serena: no line about the upgrade" >&2; cat "$H/out" >&2; exit 1; }
grep -qF 'a serena before 1.7.0 cannot read them afterwards' "$H/out" ||
  { echo "test_install_serena: no note that the project files move one way" >&2; cat "$H/out" >&2; exit 1; }
expect "registration (b)" "$NEW" "$(registered)"
python3 -c 'import json, sys; assert json.load(open(sys.argv[1]))["keep"] == 1' "$H/.claude.json"

# (c) The pinned serena 2.1.0 on PATH: left as it is, without a word.
home c "2.1.0" ok
fake_serena "$H/bin" 2.1.0 tools
run_install
test ! -e "$H/uv.log" || { echo "test_install_serena: uv ran for a serena 2" >&2; exit 1; }
if grep -qE '^\[install\]\[warn\] .*serena|upgrading to' "$H/out"; then
  echo "test_install_serena: a serena 2 was named for an upgrade" >&2; cat "$H/out" >&2; exit 1
fi
expect "registration (c)" "$NEW" "$(registered)"

# (q) A compatible serena without uv or uvx still registers, with one warning.
home q "" none
fake_serena "$H/bin" 2.1.0 tools
run_install
expect "registration (q)" "$NEW" "$(registered)"
expect "serena warning without uv or uvx" \
  "[install][warn] serena's Python language server needs uv or uvx. Neither is on PATH here. Add one to the MCP server's PATH." \
  "$(grep '^\[install\]\[warn\] serena' "$H/err")"

# (r) uvx alone is enough for the Python language server.
home r "" none
fake_serena "$H/bin" 2.1.0 tools
printf '#!/bin/sh\nexit 0\n' >"$H/bin/uvx"
chmod +x "$H/bin/uvx"
run_install
expect "registration with uvx alone" "$NEW" "$(registered)"
expect "serena warning with uvx alone" "" "$(grep '^\[install\]\[warn\] serena' "$H/out")"

# (l) A serena 2 whose start-mcp-server takes no --agent-interface: upgraded
# to the pin, without the note on project files that serena 2 already wrote.
home l "2.0.0" ok
run_install
expect "uv call (l)" "tool install --force --quiet git+https://github.com/oraios/serena@$REF" "$(cat "$H/uv.log")"
grep -qxF "[install] serena 2.0.0 has no --agent-interface option; upgrading to serena 2.1.0 ($REF)" "$H/out" ||
  { echo "test_install_serena: no line about upgrading a serena 2 without the option" >&2; cat "$H/out" >&2; exit 1; }
if grep -qF 'a serena before 1.7.0 cannot read them afterwards' "$H/out"; then
  echo "test_install_serena: the note on project files for a serena 2" >&2; exit 1
fi
expect "registration (l)" "$NEW" "$(registered)"

# (m) The same serena 2 and no uv: registered without the option it lacks.
home m "2.0.0" none
run_install
grep -qxF "[install][warn] serena 2.0.0 has no --agent-interface option; registering it without --agent-interface tools. Install uv (curl -LsSf https://astral.sh/uv/install.sh | sh), then upgrade serena (uv tool install --force git+https://github.com/oraios/serena@$REF) and run the installer again" "$H/err" ||
  { echo "test_install_serena: no warning for a serena 2 without the option" >&2; cat "$H/out" >&2; exit 1; }
expect "registration (m)" "$OLD" "$(registered)"

# (d) A serena 1.x and no uv: one warning that says to install uv and gives
# the upgrade command, and the 1.x form, which that serena can start.
home d "1.5.4.dev0" none
run_install
grep -qxF "[install][warn] serena 1.5.4.dev0 has no --agent-interface option; registering it without --agent-interface tools. Install uv (curl -LsSf https://astral.sh/uv/install.sh | sh), then upgrade serena (uv tool install --force git+https://github.com/oraios/serena@$REF) and run the installer again" "$H/err" ||
  { echo "test_install_serena: no warning naming uv and the upgrade command" >&2; cat "$H/out" >&2; exit 1; }
[ "$(grep -c '^\[install\]\[warn\] serena' "$H/err")" -eq 1 ] ||
  { echo "test_install_serena: more than one warning for one serena 1.x" >&2; cat "$H/err" >&2; exit 1; }
expect "registration (d)" "$OLD" "$(registered)"

# (e) The upgrade fails: a warning, and the 1.x form.
home e "1.5.4.dev0" fail
run_install
grep -qF '[install][warn] serena upgrade failed' "$H/err" ||
  { echo "test_install_serena: no warning for the failed upgrade" >&2; cat "$H/out" >&2; exit 1; }
grep -qxF "[install][warn] serena 1.5.4.dev0 has no --agent-interface option; registering it without --agent-interface tools. Upgrade it (uv tool install --force git+https://github.com/oraios/serena@$REF) and run the installer again" "$H/err" ||
  { echo "test_install_serena: no upgrade command after the failed upgrade" >&2; cat "$H/out" >&2; exit 1; }
expect "registration (e)" "$OLD" "$(registered)"

# (f) A serena that names no version, and no uv: registered in the 1.x form,
# with one warning that says to install uv and gives the upgrade command.
home f "" none
printf '#!/bin/sh\nexit 2\n' >"$H/bin/serena"
chmod +x "$H/bin/serena"
run_install
grep -qxF "[install][warn] could not read the version of $H/bin/serena, so it may be a serena 1.x; registering it without --agent-interface tools. Install uv (curl -LsSf https://astral.sh/uv/install.sh | sh), then upgrade serena (uv tool install --force git+https://github.com/oraios/serena@$REF) and run the installer again" "$H/err" ||
  { echo "test_install_serena: no warning for an unknown version" >&2; cat "$H/out" >&2; exit 1; }
expect "registration (f)" "$OLD" "$(registered)"

# (i) A serena that names no version, with uv: upgraded to the pin, as it may
# be a serena 1.x, and registered with the tools interface.
home i "" ok
printf '#!/bin/sh\nexit 2\n' >"$H/bin/serena"
chmod +x "$H/bin/serena"
run_install
expect "uv call (i)" "tool install --force --quiet git+https://github.com/oraios/serena@$REF" "$(cat "$H/uv.log")"
grep -qxF "[install] could not read the version of $H/bin/serena, so it may be a serena 1.x; upgrading to serena 2.1.0 ($REF)" "$H/out" ||
  { echo "test_install_serena: no line about upgrading a serena without a version" >&2; cat "$H/out" >&2; exit 1; }
expect "registration (i)" "$NEW" "$(registered)"

# (j) The same serena in a folder before uv's: still first on PATH after the
# upgrade, named in a warning, and registered in the 1.x form.
home j "" ok
mkdir "$H/old" && printf '#!/bin/sh\nexit 2\n' >"$H/old/serena" && chmod +x "$H/old/serena"
DIRS="$H/old:$H/bin" run_install
grep -qxF "[install][warn] serena is still first on PATH ($H/old/serena) after the upgrade: registering it without --agent-interface tools. uv put serena 2 in $H/bin; put that folder first on PATH or remove the older serena, then run the installer again" "$H/err" ||
  { echo "test_install_serena: no warning naming the unversioned serena still first on PATH" >&2; cat "$H/out" >&2; exit 1; }
expect "registration (j)" "$OLD" "$(registered)"

# (g) A serena 1.x that uv did not install (pip, pipx) in a folder after uv's
# on PATH: after the upgrade, the serena 2 that uv put first is registered.
home g "" ok
mkdir "$H/old" && fake_serena "$H/old" "1.5.4"
DIRS="$H/bin:$H/old" run_install
expect "uv call (g)" "tool install --force --quiet git+https://github.com/oraios/serena@$REF" "$(cat "$H/uv.log")"
expect "registration (g)" "$NEW" "$(registered)"

# (h) The same serena 1.x in a folder before uv's: still first on PATH after
# the upgrade. A warning names it and the folder uv put serena 2 in, and the
# 1.x form is registered. Run again, uv is not asked a second time: its own
# serena is serena 2 already, and the warning names no upgrade.
home h "" ok
mkdir "$H/old" && fake_serena "$H/old" "1.5.4"
for run in 1 2; do
  after=" after the upgrade"
  [ "$run" = 1 ] || after=""
  shadowed="[install][warn] serena 1.5.4 is still first on PATH ($H/old/serena)$after: registering it without --agent-interface tools. uv put serena 2 in $H/bin; put that folder first on PATH or remove the older serena, then run the installer again"
  DIRS="$H/old:$H/bin" run_install
  grep -qxF "$shadowed" "$H/err" ||
    { echo "test_install_serena: no warning naming the serena still first on PATH (run $run)" >&2; cat "$H/out" >&2; exit 1; }
  if grep -qF 'Upgrade it (' "$H/err"; then
    echo "test_install_serena: told to upgrade a serena it has just upgraded" >&2; exit 1
  fi
  expect "uv calls (h, run $run)" 1 "$(grep -c 'tool install' "$H/uv.log")"
  expect "registration (h)" "$OLD" "$(registered)"
done

# (n) The same serena 1.x before uv's, and uv cannot name its bin folder: the
# upgrade runs once, and the warning names the folder by the uv command.
home n "" nodir
mkdir "$H/old" && fake_serena "$H/old" "1.5.4"
DIRS="$H/old:$H/bin" run_install
expect "uv calls (n)" "tool install --force --quiet git+https://github.com/oraios/serena@$REF" "$(cat "$H/uv.log")"
grep -qxF "[install][warn] serena 1.5.4 is still first on PATH ($H/old/serena) after the upgrade: registering it without --agent-interface tools. uv put serena 2 in the folder that uv tool dir --bin names; put that folder first on PATH or remove the older serena, then run the installer again" "$H/err" ||
  { echo "test_install_serena: no warning naming uv's folder by its command" >&2; cat "$H/out" >&2; exit 1; }
expect "registration (n)" "$OLD" "$(registered)"

echo "test_install_serena: PASS"
