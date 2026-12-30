#!/usr/bin/env bash
# Update a CLAUDE.md that an older kit, a raw copy of the template or the user
# wrote, each in a throwaway HOME: the user's lines stay, the kit's old ones go.
# Needs the repo's git history (old kit files are read from it).
set -euo pipefail
# shellcheck source=tests/install_lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/install_lib.sh"

# A local update retires a rule and three lines with placeholders. Similar
# user rules must survive and be named on the last line of the installed
# updater, even when it prints other warnings.
(
  export HOME="$T/update" CLAUDE_HOME="$T/update/.claude" GIT_CONFIG_GLOBAL="$T/update/.gitconfig"
  mkdir "$HOME"
  git init -q -b main "$T/origin"
  cd "$T/origin"
  [ "$(git rev-parse --git-path index)" = .git/index ] ||
    { echo "test_install_updates: refusing to stage outside the temporary index" >&2; exit 1; }
  git config user.name "$USER_NAME"
  git config user.email "$USER_EMAIL"
  cp -R "$REPO_ROOT"/{.gitignore,VERSION,claude,scripts} .
  cat >>claude/CLAUDE.md.template <<'EOF'

- An instruction from the previous release.

## User Identity

- Name: ${USER_NAME}
- Email: ${USER_EMAIL}
@${CLAUDE_HOME}/rules/workflow.md
EOF
  git add .
  git commit -qm "feat: install the old template"
  git clone -q . "$T/checkout"
  cp "$REPO_ROOT/claude/CLAUDE.md.template" claude/
  git commit -qam "refactor: retire the old identity and import"
  target="$(git rev-parse HEAD)"
  cd "$T/checkout"
  bash scripts/install.sh --no-serena --git-hooks >"$T/before-update.out" 2>&1
  cat >"$T/rules" <<'EOF'
Merges: ask first
- Name: Use the team convention.
- Email: Ask before sending.
@./team/rules/workflow.md
Identity: Team <team@example.com>.
EOF
  cat "$T/rules" >>"$CLAUDE_HOME/CLAUDE.md"
  # Each edited retired hook warns before the installer reaches CLAUDE.md.
  for hook in env-scrub.py denial_tracker.py _pathguard.py _promptguard.py _never_stage_match.py; do
    echo "# my edit" >"$CLAUDE_HOME/hooks/$hook"
  done
  python3 "$CLAUDE_HOME/skills/kit/update.py" apply --to "$target" >"$T/update.out" ||
    { cat "$T/update.out" >&2; exit 1; }
  { printf '## Local\n\n'; cat "$T/rules"; } >"$T/want-local"
  sed -n '/^## Local$/,$p' "$CLAUDE_HOME/CLAUDE.md" | diff -u "$T/want-local" -
  last="$(tail -n 1 "$T/update.out")"
  [[ "$last" == "Updated "*'Installer warning'*'CLAUDE.md: kept 5 lines'*'## Local'*'CLAUDE.md.bak-'* ]] ||
    { echo "test_install_updates: missing installer warning in update result: $last" >&2; exit 1; }
  while IFS= read -r rule; do
    [[ "$last" == *"'$rule'"* ]] ||
      { echo "test_install_updates: missing '$rule' in update result: $last" >&2; exit 1; }
  done <"$T/rules"
)

# A raw copy of the template must render cleanly. The same import that the
# old kit shipped can also be a new user rule beside today's instructions.
(
  export HOME="$T/merge" CLAUDE_HOME="$T/merge/.claude" GIT_CONFIG_GLOBAL="$T/merge/.gitconfig"
  unset USER_EMAIL
  mkdir -p "$CLAUDE_HOME"
  md="$CLAUDE_HOME/CLAUDE.md"
  reinstall() {
    bash "$REPO_ROOT/scripts/install.sh" --no-serena --git-hooks >"$T/merge.out" 2>&1 ||
      { cat "$T/merge.out" >&2; exit 1; }
  }
  cp "$REPO_ROOT/claude/CLAUDE.md.template" "$md"
  reinstall
  grep -qxF "Identity: $USER_NAME <>." "$md"
  if grep -qxF '## Local' "$md"; then echo "test_install_updates: raw template copied to Local" >&2; exit 1; fi

  { printf 'Merges: ask first\n\n'; cat "$md"; printf '\n- Email:\n@~/.claude/rules/workflow.md\n'; } >"$T/edited"
  mv "$T/edited" "$md"
  USER_NAME="New Name" reinstall
  grep -qxF 'Identity: New Name <>.' "$md"
  cat >"$T/want-local" <<'EOF'
## Local

Merges: ask first

- Email:
@~/.claude/rules/workflow.md
EOF
  sed -n '/^## Local$/,$p' "$md" | diff -u "$T/want-local" -
  grep -qF "): 'Merges: ask first', '- Email:', '@~/.claude/rules/workflow.md'" "$T/merge.out"

  # Rendering a historical name must never turn a fragment into a kit line.
  printf 'Merges: ask first\n' >"$md"
  USER_NAME=$'Ana\nMerges: ask first' USER_EMAIL=new@example.test reinstall
  [ "$(sed -n '/^## Local$/,$p' "$md")" = $'## Local\n\nMerges: ask first' ]
  grep -qF "): 'Merges: ask first'" "$T/merge.out"

  # Before manifests, the kit used different defaults, absolute imports
  # and later a path to never-stage.txt. None should survive a move.
  # Try the first file with no manifest, then restore older files over
  # the current installation, where the manifest belongs to a newer file.
  unset USER_NAME
  rm -f "$CLAUDE_HOME/pipelinekit/manifest.json"
  for rev in '76e4278^' 76dc8d6 76e4278; do
    if ! git -C "$REPO_ROOT" cat-file -e "$rev:claude/CLAUDE.md.template" 2>/dev/null; then
      [ -z "${CI:-}" ] || { echo "test_install_updates: commit $rev is missing in CI" >&2; exit 1; }
      echo "test_install_updates: skipped the template of $rev: not in this clone's history (a shallow clone?)"
      continue
    fi
    git -C "$REPO_ROOT" show "$rev:claude/CLAUDE.md.template" |
      sed 's|${USER_NAME}|developer|g; s|${USER_EMAIL}|you@example.com|g; s|${CLAUDE_HOME}|/old/home|g' >"$md"
    reinstall
    if grep -qxF '## Local' "$md"; then
      echo "test_install_updates: kept generated instructions from $rev" >&2
      sed -n '/^## Local$/,$p' "$md" >&2
      exit 1
    fi
  done

  # A few familiar lines do not identify a previous installation. The
  # example header inside the user's code fence must stay intact too.
  rm -f "$CLAUDE_HOME/pipelinekit/manifest.json"
  cat >"$T/example" <<'EOF'
- Commit, push, or open PRs only when asked.

~~~markdown
# User-Level Instructions

Identity: Team <support@example.test>.

## Git
~~~

````markdown
```sh
x
```
## Git
````
EOF
  cp "$T/example" "$md"
  reinstall
  { printf '## Local\n\n'; cat "$T/example"; } >"$T/want-local"
  sed -n '/^## Local$/,$p' "$md" | diff -u "$T/want-local" -

  # The kit's own identity line is the kit's even when a rule sits right
  # under it, and even when it renders empty.
  rm "$md"
  USER_NAME=Ann USER_EMAIL=a@x.test reinstall
  awk '{ print } /^Identity: Ann <a@x.test>\.$/ { print "Merges: ask first" }' "$md" >"$T/edited"
  mv "$T/edited" "$md"
  USER_NAME=Ann USER_EMAIL=a@x.test reinstall
  [ "$(sed -n '/^## Local$/,$p' "$md")" = $'## Local\n\nMerges: ask first' ]
  rm "$md"
  # No login name either (a failing id), so the identity renders empty.
  mkdir -p "$T/noid-merge"
  printf '#!/bin/sh\nexit 1\n' >"$T/noid-merge/id"
  chmod +x "$T/noid-merge/id"
  for _ in 1 2 3; do PATH="$T/noid-merge:$PATH" USER='' USER_NAME='' USER_EMAIL='' reinstall; done
  grep -qxF 'Identity:  <>.' "$md"
  if grep -qxF '## Local' "$md" || grep -qF 'CLAUDE.md: kept' "$T/merge.out"; then
    echo "test_install_updates: an empty kit identity was kept as a user line" >&2; exit 1
  fi
  USER_NAME=Ann USER_EMAIL=a@x.test reinstall
  grep -qxF 'Identity: Ann <a@x.test>.' "$md"
  if grep -qxF '## Local' "$md" || grep -qF 'CLAUDE.md: kept' "$T/merge.out"; then
    echo "test_install_updates: an empty kit identity was kept once a name was set" >&2; exit 1
  fi

  # A second header the user appended is theirs: its identity is kept.
  rm "$md"
  USER_NAME=Ann USER_EMAIL=a@x.test reinstall
  printf '\n# User-Level Instructions\n\nIdentity: Release Team <release@example.test>.\n\n## Git\n' >>"$md"
  USER_NAME=Ann USER_EMAIL=a@x.test reinstall
  [ "$(sed -n '/^## Local$/,$p' "$md")" = $'## Local\n\nIdentity: Release Team <release@example.test>.' ]
  grep -qF "): 'Identity: Release Team <release@example.test>.'" "$T/merge.out"

  # A CLAUDE.md the installer cannot read is left as it is, with no backup.
  if [ "$(id -u)" = 0 ]; then
    echo "test_install_updates: skipped the unreadable CLAUDE.md case: root reads any file"
  else
    cp "$md" "$T/unreadable"
    n_bak="$(find "$CLAUDE_HOME" -maxdepth 1 -name 'CLAUDE.md.bak-*' | wc -l)"
    chmod 000 "$md"
    if bash "$REPO_ROOT/scripts/install.sh" --no-serena --git-hooks >"$T/merge.out" 2>&1; then
      echo "test_install_updates: the install went on past a CLAUDE.md it cannot read" >&2; exit 1
    fi
    chmod 600 "$md"
    grep -qxF "[install][error] cannot read $md (Permission denied); it is untouched" "$T/merge.out"
    grep -qF "[install][error] the install stopped before writing CLAUDE.md; your CLAUDE.md is untouched." "$T/merge.out"
    cmp "$md" "$T/unreadable"
    [ "$(find "$CLAUDE_HOME" -maxdepth 1 -name 'CLAUDE.md.bak-*' | wc -l)" -eq "$n_bak" ]
  fi
)

# An install from a copy without git history cannot tell an older kit rule
# from a line of the user's: it keeps the line and says so.
(
  export HOME="$T/nogit" CLAUDE_HOME="$T/nogit/.claude" GIT_CONFIG_GLOBAL="$T/nogit/.gitconfig"
  mkdir -p "$T/nogit/kit" "$CLAUDE_HOME"
  cp -R "$REPO_ROOT"/{VERSION,claude,scripts} "$T/nogit/kit/"
  sed 's|${USER_NAME}|Test User|; s|${USER_EMAIL}|test@example.com|; s|${CLAUDE_HOME}|'"$CLAUDE_HOME"'|g' \
    "$REPO_ROOT/claude/CLAUDE.md.template" >"$CLAUDE_HOME/CLAUDE.md"
  printf -- '- A rule of an older kit release.\n' >>"$CLAUDE_HOME/CLAUDE.md"
  bash "$T/nogit/kit/scripts/install.sh" --no-serena --git-hooks >"$T/nogit.out" 2>&1 ||
    { cat "$T/nogit.out" >&2; exit 1; }
  grep -qE "\): '- A rule of an older kit release\.'\. Some may be rules of an older kit release: this checkout has no history to tell them apart\.$" "$T/nogit.out" ||
    { echo "test_install_updates: no word that the kept lines may be the kit's" >&2; grep -F CLAUDE.md "$T/nogit.out" >&2; exit 1; }
  # A CLAUDE.md with no kit header keeps every line; none is an older kit rule.
  printf '## Git\n\nJudge loop: off\n' >"$CLAUDE_HOME/CLAUDE.md"
  bash "$T/nogit/kit/scripts/install.sh" --no-serena --git-hooks >"$T/nogit2.out" 2>&1 ||
    { cat "$T/nogit2.out" >&2; exit 1; }
  if grep -qF "older kit release" "$T/nogit2.out"; then
    echo "test_install_updates: a file of the user's said to hold kit rules" >&2; exit 1
  fi
  [ "$(sed -n '/^## Local$/,$p' "$CLAUDE_HOME/CLAUDE.md" | grep -cxE '## Git|Judge loop: off')" -eq 2 ] ||
    { echo "test_install_updates: a user line was lost" >&2; cat "$CLAUDE_HOME/CLAUDE.md" >&2; exit 1; }
)

echo "test_install_updates: PASS"
