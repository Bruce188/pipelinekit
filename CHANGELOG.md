# Changelog

## 0.1.0 — 2026-11-03

Trimmed to a small config kit. Current Claude Code covers most of what the
kit used to ship, so those parts are gone.

### Kept

- Claude Code hooks: `bash-guard.py`, `block-bare-repo-markers.py`,
  `post-edit-format.sh` and `config/never-stage.txt`, with their tests.
- Global git hooks: `commit-msg`, `pre-commit`, `pre-push`.
- Skills: `dotnet-conventions`, `deploy`, `exchange-api-keys`, `docs-writer`
  (with its render lib), `mobile`.
- serena MCP registration (pinned commit); context7 stays optional.

### Platforms

- Claude Code Desktop: documented which session environments run the kit
  (WSL and SSH yes, Local on Windows and Cloud no).
- `install.sh` refuses to run in a native Windows shell (Git Bash, MSYS,
  Cygwin), where the hooks cannot start.
- `.gitattributes` forces LF, so a checkout made with Git for Windows no
  longer breaks the hook shebangs.
- `verify.sh` runs each hook once instead of only checking that it exists.

### Self-check

- `/kit` reports what is not working in an install: missing or changed files,
  hooks that no longer block or allow what they should, kit entries that went
  missing from `settings.json`, a global `core.hooksPath` that changed. The
  checks are in `claude/skills/kit/check.py` (`--quick`, `--verbose`, `--json`).
- The installer writes `~/.claude/pipelinekit/manifest.json` (version, commit,
  file hashes, the kit's settings entries); the check compares against it.
- `verify.sh` runs the same checker, so the installer, CI and `/kit` agree.
- Every refusal names its rule id in square brackets (`[git.no-verify]`), and
  the hooks record each block, ask, override and error in
  `~/.local/state/pipelinekit/events.jsonl`: rule id, reason, session and
  working directory, never the command text. Only its owner can read the
  file, it rotates at 1 MB, and `PIPELINEKIT_LOG=0` switches it off.
- `/kit` has an Activity section: what the hooks blocked, asked about or
  failed on in the last 7 days, grouped by rule (`--days N`, `--session ID`).
  The live probe also checks that refusals reach the log.
- A SessionStart hook (`session-check.py`) runs the quick check when a session
  starts: no output when the install is healthy, one line naming `/kit` when
  something is broken. It never blocks a session, and
  `PIPELINEKIT_SESSION_CHECK=0` switches it off.
- CI runs the checker on a fresh install and on one with a hook removed. The
  workflow also runs every Monday and on demand; a failed scheduled run opens
  the issue `Weekly self-check failed` or adds a comment to it
  (`scripts/ci-report.sh`).
- `/kit` has an Updates section: it asks the remote of the checkout once a day
  whether there are commits this install lacks and says `up to date`,
  `update available` or `not checked`. It never counts as a problem;
  `PIPELINEKIT_UPDATE_CHECK=0` switches it off.
- `/kit update` lists the new commits, asks, then fast-forwards the checkout
  to exactly the commit it listed, runs the installer with the options chosen
  at install time and runs the self-check (`claude/skills/kit/update.py`). It
  refuses on uncommitted changes, another branch, own commits or a remote that
  moved in the meantime.
- The Environment section says when the Bash sandbox keeps `gh` from reading
  its own login file, and which setting fixes that.

### Shipping

- `ship` skill (`/ship`): Claude finishes the pull requests it opens. A fresh
  agent acceptance-tests the change against the issue's criteria, findings are
  fixed and tested again, and `claude/skills/ship/ship.py` merges once every
  gate holds: own pull request, not a release, no required review, branch up
  to date, a passed test for exactly this commit, green CI.
- A `judged` gate, before `tested`: the branch's build loop must have ended
  in 10, a used budget or the user's accept on the head or an earlier commit
  of the branch, or a skip must be recorded for the head. A loop waiting for
  the user stops the merge (exit 3). `Judge loop: off` on the base branch or
  in the user-level `CLAUDE.md` passes and names where the line stands. The
  ship skill and the `CLAUDE.md` template judge the build before the
  acceptance test; the skill and the docs state the limits of a local record.
- A `linked` gate, after `release`: a pull request into the default branch
  passes when GitHub lists every issue it names (the branch's issue number
  and each `Closes #N`) among the issues it closes, and fails with the reason
  for a missing, misspelt or shared keyword (`Closes #1, #2` closes only #1).
  Keywords in code and HTML comments do not count, and `Part of #N` marks a
  pull request that does only part of its branch's issue. A pull request into
  another branch fails on a misspelt keyword, and otherwise passes and names
  the release pull request that will close its issues. After a merge into the
  default branch `ship.py` names the issues still open after 15 seconds;
  after a merge into another branch it adds one `Closes #N` line per issue to
  the release pull request when the same account opened it, and prints the
  lines otherwise. In a stack the next pull request up carries the `Closes`
  lines, one hop per merge, and `merge` prints `Merged ...; checking its
  issues...` before the follow-up, with the outcome still on the last line.
  The ship skill and the `CLAUDE.md` template state the rules.
- Up to date with the base: before a pull request is written up or updated,
  the branch takes in the base it targets (`origin/<base>`, not always
  `main`): a rebase while it is not shared, a merge once it is shared, never a
  force push, and then the tests run again. A branch is shared once it is on the
  remote, has an open pull request, or has a judge result on one of its commits;
  an upstream on the base does not count. The `up-to-date` gate names the
  base, the commits the branch lacks and that next command, with the reason a
  shared branch is shared (`pushed to origin`, `open pull request #N` or
  `judged at <commit>`); `ship.py status`
  shows it before there is a pull request too (`--base BRANCH`, else
  `branch.<name>.gh-merge-base`, else the default branch), and
  `ship.py record` refuses a pass while it fails (with no new test asked for
  when the base could not be checked). The `CLAUDE.md` template,
  the ship and judge-loop skills and the `kit-builder` agent state the rule
  in the same words.
- Upgrading: after the update an open branch without a record shows
  `judged FAIL no judge record ...`. Work built before the update is recorded
  with `loop.py skip --reason "built before the judge loop" --user-ok`, after
  asking the user. An open pull request that fails `linked` gets one
  `Closes #N` line per issue in its body. A branch behind its base fails
  `up-to-date`, and `ship.py record` (which takes `--base BRANCH` like
  `status`) refuses a pass until it is brought up to date: a rebase while it
  is not shared, a merge once it is.
- Release pull requests, tags, publishing, other people's pull requests and
  anything behind branch protection stay with the user. A project opts out
  with the line `Merges: ask first` in its `CLAUDE.md`.
- The release gate reads the branches, the title and the diff. A version is
  held wherever it is set, except in the places known to hold the versions of
  other things (lock files, dependency tables, files that pin tools, CI,
  tests, docs). `record --result pass` takes `--release yes` or `no`, a
  project names its own with `Release files:` and `Release branches:` lines
  in its `CLAUDE.md`, and a branch that pull requests were merged into counts
  as a stage.
- After marking a draft ready the helper watches the pull request for a
  settle time before it merges (30 seconds, 90 where a check is still to
  come; `--settle`), so a check or review that only starts then is not
  skipped. A pull request without any check is not green where workflows run
  on pull requests, and a check that was skipped on the draft does not count
  as a run (`--allow-no-checks` says otherwise).
- `gh pr merge --admin` is on the `permissions.ask` list, `docs/uat/` (local
  test reports) is on the never-stage list, and `/kit` reports whether `gh`
  and Playwright are available.

### Design

- `frontend-design` skill, vendored unchanged from `anthropics/skills`
  (`skills/frontend-design` at commit
  `41bbe19d1a1a7eaab5e7bb9050a417e5c6cffc8f`) under the Apache License 2.0.
  `SOURCE.md` in its folder records the commit, the checksums and how to move
  to a newer commit.
- The `CLAUDE.md` template has a Design section: load `frontend-design` before
  building or reshaping anything a person looks at; a project's own design
  system and the host's rules for the output come first; `dataviz` decides
  chart form when the session has it; skip it for small fixes inside an
  existing design.
- `docs-writer` has a Design section: `frontend-design` guides new snippets,
  template changes and raw HTML in a page, within the template's CSS
  variables and without remote assets.
- `/kit` adds an `[info]` line when a `frontend-design` plugin is enabled in
  the user settings next to the kit's copy, and says how to keep one.
- The installer moves a `frontend-design` skill of your own to
  `~/.claude/pipelinekit/backup/` once and prints where; a link of that name
  is removed without touching its target.

### Agents

- Three agents in `claude/agents/`, installed to `~/.claude/agents/`:
  `kit-planner` (model `opus`) writes a plan, `kit-builder` (model `opus`)
  builds it failing test first and commits on the work branch, `kit-judge`
  (model `fable`, tools `Read, Grep, Glob`) scores a plan or a build with one
  JSON object.
- The installer moves an agent file of your own with one of those names to
  `~/.claude/pipelinekit/backup/` once and prints where; a link of that name is
  removed without touching its target. Other agents are left alone. Its last
  line says to start a new session to load the agents. When your own file
  cannot be backed up, the installer stops with one line and leaves the file
  as it was.
- `/kit` fails when an agent file is missing or `kit-judge.md` allows more than
  reading, and lists an edited agent file under "Changes since install".

### Judge loop

- `judge-loop` skill (`/judge-loop`): a change that is more than a small fix
  is planned by `kit-planner`, built by `kit-builder` and scored from 0 to 10
  by fresh `kit-judge` agents, one `general` judge or, for a large or
  sensitive change, six (correctness, tests, security, scope, operations,
  user experience), until each gives 10 within a round budget.
  `claude/skills/judge-loop/loop.py` keeps the state under `docs/loops/` and
  says what comes next; `docs/loops/` is on the never-stage list.
- The `CLAUDE.md` template gains a "Plan, build, judge" section with the rules
  for every agent it starts: read a file whole once or search first, read
  nothing twice, keep output short, return a JSON form or at most 15 lines.
  The agent files and the ship skill's tester brief carry the same rules.
- A project sets its own terms in its `CLAUDE.md`: `Judge loop: off`,
  `Judge rounds: N`, `Judges: correctness, tests`. The installer warns when
  the user-level `CLAUDE.md` it replaces held one of these lines.
- A judge lists a hand-written file over 1,500 lines or 50,000 bytes that the
  work creates or makes longer as an item.
- Installed into another `CLAUDE_HOME` that is an absolute path of letters,
  digits and `._/@+-`, the skill names `loop.py` by that path, right after the
  copy; for any other home the installer warns and leaves the skill as it is.
- `round` heads the fix list `Items to fix:`; the order to fix in (blocking
  items first, then the printed order) is in the fix prompts and the agent
  files.
- A build loop is always named after its branch (`docs/loops/<branch>/build/`),
  also after `start build --plan-loop <name>`; its state records the plan loop
  it came from as `plan_loop`, with the sha256 of the judged plan. With no loop
  open, `status` and `leftovers` show the checked-out branch's own build loop.
- A project agent file or folder that cannot be read stops `start` and `brief`
  with exit 3 and the path, as a link or an oversized file does; with
  `--agents fallback` it is passed over with a note.
- `status` and `brief` print a note for each area of a loop's `map.md` that
  has no notes file `areas/<name>.md` yet, or a note to rename an area whose
  name cannot be a file name, and `status --json` lists the same notes under
  `warnings`.
- With the Codex CLI installed and signed in, plans, builds (at xhigh
  effort) and fixes run on GPT-6.3 Astra through Codex
  (`claude/skills/judge-loop/astra.py`), named with `-m`, with the role file
  of `kit-planner` or `kit-builder` in the prompt; judges stay on Claude. `AGENTS.md` is generated from `CLAUDE.md`
  on every run, `/kit` has a Codex section, and `astra.py built-by` prints
  the pull request's `Built by:` line, matching commits by SHA or patch id,
  so it survives a rebase, and a held patch the session commits by the
  content Codex wrote. See the new Model roles page.
- Codex runs in the task's worktree with no network and cannot write outside
  it or push. An outer `bwrap` makes the root and the git directory
  (also a linked worktree's `.git` file) read-only, keeps every file with
  uncommitted edits read-only to Codex, and hides the ordinary folders of the home directory (except the
  install folders of `PATH` entries), `/mnt`, home's dot files, `~/.claude`,
  the usual login folders (`~/.config/gh`, gcloud, docker, kube), a token in
  a git remote URL, the sockets under `/run` that start a process outside
  the sandbox (session bus, docker, WSL interop), and every never-stage
  pattern but the notes and caches at any depth in the worktree, the main checkout and home's dot
  folders, `node_modules` included. Codex gets an allowlisted environment
  without tokens, and the runner drops `PATH` entries Codex could write.
- The runner commits, from an index of its own, only the paths that changed
  during the run; what a stopped run left is named for review and never
  committed by a later run, and the user's edits and staged changes stay as
  they were. After a run it executes nothing
  the repository controls (its hooks, filters, diff drivers, fsmonitor,
  submodules). It leaves never-stage caches and notes out of the commit,
  holds Codex's changes to dot paths, `CLAUDE*.md` and `AGENTS.md` back in a
  patch under `.astra/` for review, names git-ignored files Codex changed
  and the repository's own commit hooks it did not run (`astra.py hooks
  --commit <sha>` runs them on that commit once read), and refuses a
  secret (`astra.never-stage`), an added `gitleaks:allow`
  (`astra.gitleaks-allow`), a changed git hook (`astra.git-hook`) or a
  change to Codex's own config (`astra.codex-config`, put back), also
  one a killed run left: `astra.py status --worktree` and the next run check
  it, and `/kit` warns while it is unchecked.
- Without Codex, signed out, out of the ChatGPT usage window, without a
  working `bwrap` (or one that cannot set up the run's mounts), or in a repository with submodules, a git config file in
  the worktree or a `.astra/` folder of its own, the work stays on Opus and
  the session says why in one line; a task that runs out of the window
  continues on Opus from its last commit.
- At the Codex usage limit the default is `Codex at limit: opus`: the plan,
  build or fix goes on with Opus and the runner says so. The line
  `Codex at limit: wait` in the project's `CLAUDE.md` (or
  `.claude/CLAUDE.md`) on the base branch makes the work wait for the Codex
  reset instead (`astra.py` exits 6 and shows the reset or retry time) and
  resume on Astra; remove the line for the default. An unknown value is
  reported and means `opus`. Without Codex, signed out, or in a project or
  on a machine that cannot run on Codex, the work goes to Opus with either
  setting. The base is the one given with `--base`, else the open loop's,
  else the default branch; `/kit` shows the setting in force, the last
  limit seen and any work waiting on Codex. No Claude usage limit stops the
  Opus fallback.

### File size limit

- A hand-written file has at most 1,500 lines and 50,000 bytes, so one read
  returns it whole. The `CLAUDE.md` template states the limit and says that
  new code that would take a file past it goes in a new file.
- The global `pre-commit` hook refuses a commit that adds a file over the
  limit or takes one past it (`[pre-commit.file-size]`, logged with the path
  and size, never the content). A file already over the limit only warns.
  A new global `pre-merge-commit` hook runs the same check before `git merge`
  records a merge it made without conflicts, which skips `pre-commit`.
  Binary and deleted files are not counted; generated, vendored, lock and
  data files, and the project and designer files an IDE writes, are exempt
  by default, and a project lists more in `.file-size-exempt`, gitignore
  style with `*`, `?`, `[...]` and `**` (a list staged as a link, a
  submodule or a folder, or that is not UTF-8 text, is not used, with a
  warning). Only the staged list and the staged `.gitattributes` exempt a
  file. `pre-merge-commit` runs a repository's own
  `.githooks/pre-merge-commit` only when the current commit has it. The
  upgrade page notes the new refusal.
- `/kit` warns about kit files over the limit, and its live probe checks that
  `pre-commit` and `pre-merge-commit` refuse a new file over it.
- `ship.py`, `check.py` and their tests are split into files under the limit,
  with unchanged behaviour and test names.

### Security

- Native permission rules: `deny` Read/Edit of `.env*` (except
  `.env.example/.sample/.template`), private keys, `~/.ssh`, `~/.aws`,
  `~/.kube/config`, `~/.config/gh/hosts.yml`, credentials files; `ask` before
  editing Claude settings/hooks/`~/.gitconfig` and before `reset --hard`,
  `clean -f`, force push, `branch -D`, `checkout/restore .`. Deny and ask hold
  in bypassPermissions mode.
- `env-scrub.py` removed without replacement. `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1`
  was tried, but it forces the default permission mode, which breaks
  bypassPermissions workflows. Secrets stay out of reach through deny rules.
- Fixed: `block-stage-sensitive` turned a block into an allow after three
  denials (`denial_tracker.py`, removed) and sent its reason to stdout.
- Global git hooks in `~/.claude/git-hooks` (`core.hooksPath`): `commit-msg`
  (conventional commits incl. `revert`, `!`, scopes; rejects wip outside agent
  worktrees, AI attribution, emoji; passes Merge/Revert/fixup!), `pre-commit`
  (gitleaks on staged changes with the right syntax for 8.19+ and older; warns
  if gitleaks is missing), `pre-push` (refuses main/master from git's ref
  list). Each chains to the repo's own `.git/hooks/<name>` or
  `.githooks/<name>`.
- `PIPELINEKIT_NO_REPO_HOOKS=1` makes the global `commit-msg` and
  `pre-commit` hooks skip the repository's own hooks and run only the kit's
  checks. `astra.py` sets it for the commit after a Codex run; `bash-guard.py`
  refuses the assignment for Claude. `pre-push` and `pre-merge-commit` have
  no such switch.
- Fixed: `commit-msg` runs its Python with `python3 -I`, so a module file in
  the repository (a planted `subprocess.py`, for one) is no longer imported
  in place of the standard library's.

### Added

- `exchange-api-keys` skill.
- `mobile` skill, replacing `expo` and `ios`. It covers native Android builds
  from WSL2 (Gradle, adb through the Windows server or wireless debugging),
  iPhone home-screen web apps (service worker updates, LAN HTTPS with a
  private CA, debugging Safari without a Mac), Expo/EAS as a reference, and a
  release and security checklist.
- skill-creator `evals/` for `dotnet-conventions`, `deploy`,
  `exchange-api-keys`, `mobile` and `docs-writer`.
- `claude/config/settings.template.json`, merged into `settings.json` by the
  installer.
- docs-writer browser test (`tests/test_interactive.py`) that drives every
  widget in headless Chromium; prints SKIP without playwright.

### Changed

- One `bash-guard.py` replaces `block-dangerous-commands`, `block-push-main`,
  `block-stage-sensitive` and the Bash-side `validate-commit-msg`. Parses once
  (shlex, git global options, wrappers, `sh -c`, `$()`), runs only for
  git/docker/podman/curl/wget/DB-client commands via `if`, `onFailure: block`.
  Closes the reviewed bypasses (`git stage`, `git -C`, `commit -a`,
  `add -- .`, `add :/`, `remote set-url`, `+main`, `HEAD:main`, `--no-verify`,
  `-c core.hooksPath`, `curl | sh`, `bash <(curl)`) and false positives
  (`docker -v .:/app`, read-only global git config reads, `grep "drop table"`,
  `src/credentials.ts`, `.env.example`, `src/bin/`, `docs/planning-notes.md`,
  heredoc commit messages).
- `never-stage.txt` is the single list, gitignore-style with `!` negation;
  pipeline-only entries removed.
- `block-bare-repo-markers` covers Edit and only blocks a HEAD plus
  config/objects/refs set at depth 0-1 (no more `src/config` false positive).
- `post-edit-format` runs prettier only (py and `dotnet format` branches
  removed: 250 ms to 5 s per edit).
- New `deploy` skill replaces `vercel-ops`, `railway-ops`, `render-ops`,
  `digitalocean-ops`, `azure-ops` and the per-provider deployment-engineer
  agents. It is a router plus
  `references/{vercel,railway,render,digitalocean,azure}.md`, with corrected
  CLI commands, a way to set secrets that keeps them out of argv, and
  guidance on trading-bot deploy overlap.
- Rewrote `dotnet-conventions`: path-scoped, EF Core migration workflow,
  FluentAssertions 7.x pin (8+ needs a commercial licence), SQLite in-memory
  for tests, BackgroundService rules, .NET support dates.
- Merged `security-conventions` into
  `dotnet-conventions/references/security.md`. Corrected the antiforgery
  guidance: it is a global `AutoValidateAntiforgeryTokenAttribute`, and
  token-authenticated APIs are exempt. Dropped the reference to the removed
  `security-auditor` agent.
- `CLAUDE.md.template` rewritten: ~55 lines, English, no imported rule files.
  It gained the "no workflow jargon in commit or PR text" rule (from
  `commit-conventions`), an Azure (`az`) row in the deploy platforms table, a
  GitHub section (issues, branches, PRs, CI logs and releases with `gh`) and
  clearer serena vs Grep guidance.
- docs-writer scripts work from an installed skill dir. The target is the cwd
  or `--root`, and SKILL.md uses `${CLAUDE_SKILL_DIR}`. Batch mode
  (`render.py` with no arguments) renders `docs-source/*.md` and inlines the
  search index, so search works from `file://`.
- docs-writer snippets are generic and take their content from a JSON child.
- `install.sh` rewritten (2,560 to ~300 lines). It overlays files in place
  instead of moving `~/.claude` aside, merges the settings template after a
  backup (the user's own hooks and rules stay), removes kit files from
  earlier builds only if they are unmodified, offers to set the global
  `core.hooksPath` (`--git-hooks`/`--no-git-hooks`, `PIPELINEKIT_GIT_HOOKS`),
  and sets `attribution` to empty strings (no co-author trailer or PR footer).
- `verify.sh` checks the kept hooks, git hooks and skills, that every
  `settings.json` hook command resolves, that attribution is off, and that the
  deny rules are present.
- CI runs the git-hook, installer, pytest hook and docs-writer tests.

### Fixed

- docs-writer: the richness check counted inline script/style as prose words.
- docs-writer: before-after-slider dropped its placeholder children.
- docs-writer: widgets and template features (search from `file://`, the
  mobile ToC button, comparison tabs, terminal simulator) now work.
- `mobile` skill: an example path contained a personal home directory.

### Removed

- `commit-conventions` skill: `CLAUDE.md.template` and the `commit-msg` git
  hook cover it.
- `security-conventions` skill (merged into `dotnet-conventions`).
- `ios` skill: it described an Xcode integration that needs a Mac, linked a
  missing reference, and contained an unverified Swift SDK API.
- `expo` skill: folded into `mobile`. Removed stale commands (`eas secret:*`,
  global `expo-cli`, `eas update --republish`).
- `docs-writer` agent (the skill covers it).
- Pipelinekit-specific docs-writer snippets (`skill-catalog-grid` and 8
  others), `build_catalog_data.py` and the topic-affinity check.
- Hooks `env-scrub.py`, `pre-edit-protect.sh`, `scan-tool-output.sh`,
  `_promptguard.py`, `_pathguard.py`, `_never_stage_match.py`,
  `denial_tracker.py`, `validate-commit-msg.sh`, `commit-msg-wrapper.sh`,
  `scan-secrets-staged.sh`, `block-push-main.sh`,
  `block-dangerous-commands.sh`, `block-stage-sensitive.sh`, and the per-repo
  git hook install.
- `/pipeline` and its skills, agents, `lib/pipeline`, `lib/ingest`, TDD/UAT
  gates and review panel. Superseded by built-in plan mode, subagents,
  `/code-review`, `/security-review` and `/loop`.
- Persona agents and `persona`; `host-adapters`; `model-overlays`; `modes/`;
  `rules/`; `tresor-resources`; `snippets`; `commands`.
- `caveman-mode`, `caveman-compress`, `claude-md-enhancer` (superseded by
  built-in `/init`), `write-a-skill` (superseded by built-in `skill-creator`),
  `secret-scanner` and `dependency-auditor` (superseded by built-in
  `/security-review`), `research` (superseded by built-in `/loop`),
  `build-hook`/`test-hooks` (superseded by built-in `update-config`),
  `playwright`, `financial-data-analyst`, `synced`, `zoom-out`,
  `ascii-diagram`, `code-health`, `context-dump`, `document-release`,
  `incident`, `landing-report`, `learn`, `uat`, `codegraph-init`,
  `graphify-init`.
- Hooks: `subagent-first-nudge`, `context-budget-advisor`, `context-warning`,
  `post-compact-context`, `session-start-*` (superseded by built-in
  auto-compact and context handling), `skill_budget`, `completion-gate`,
  `stop-completion-gate`, `tdd-red-phase-gate`, `tdd-order-check`,
  `test-logger`, `validate-task-spec`, `verify-worktree-commit`,
  `memory-journal` (superseded by built-in auto-memory),
  `strip-ai-attribution` (superseded by the built-in `attribution` setting),
  `claude-md-guard`, `notify-emit`, `cost_log`, `kill-rogue-mcp-daemon`,
  `mcp-rss-cap`, `agent-caveman-gate`.
- MCP setup for agentmemory, codegraph, graphify, local-rag and
  sequential-thinking (agentmemory superseded by built-in auto-memory).
- `scripts/migrate_flatfile_memory_to_agentmemory.py`, sandbox and index
  scripts, `docs-source/`, the old kit's `documentation/` HTML, `examples/`.

## 0.0.1

Initial pre-release with the `/pipeline` orchestrator. See git history.
