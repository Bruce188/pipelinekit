# Changelog

## Unreleased

### Added

- The Write and Edit hook refuses a judge loop's `stop-report.md` written
  before the loop passed `loop.py finish`, or one missing a follow-up issue
  number: rule `loop.report`. Work a plan leaves out (`## Left out`) and a
  builder's `- followup:` rows need an issue number before a loop ends done;
  `loop.py leftovers` only lists, and `--file` (with `--one`, one checklist
  issue) files.
- `bash-guard.py` warns, without blocking, on waiting loops (sleep and
  polling loops) and names the foreground alternative: rule
  `wait.poll-loop`, logged as a `warn` that `/kit` counts under Activity.
- A run of the kit's whole test suite takes a lock, so a second full run
  waits for the first (`PIPELINEKIT_TEST_LOCK`, `PIPELINEKIT_TEST_LOCK_WAIT`).
- The builder agent runs long commands in the foreground with a timeout of at
  most 10 minutes. In the judge loop one low-effort runner runs the full suite
  and watches CI per wave, and the session starts its agents in the
  foreground.

- Standard checks for every pull request the `ship` skill finishes, in this
  order: green base, then acceptance, then review. `ship.py green` and the
  `green` gate need a passed CI run on the base tip and the head, and the judge
  loop's last build round asks for it too. `ship.py record` stores the issue's
  checklist items a pass covered, and the `tested` gate names the ones still
  missing; a session's own test no longer counts. `ship.py combined` merges the
  open stack on a throwaway local branch and runs the project's checks, and the
  `combined` gate holds a release until it passed on the head. A project
  switches a check off with `Green base: off`, `Acceptance test: off` or
  `Combined test: off` on its base branch; `/kit` lists those lines.
- `/kit` warns when an installed kit script has lost its executable bit; the
  manifest records which files are executable.
- `ship_stack.py update [TOP] [--push]` updates a stack of pull requests
  bottom-up, in the order of the open pull requests' bases, and refuses the
  wrong direction. `pre-push` refuses a push that would make GitHub close an
  open pull request as merged (`pre-push.pr-merged-by-push`;
  `ALLOW_PR_MERGE_PUSH=1` overrides) and says so when it cannot check.
- The global `pre-merge-commit` hook also runs the gitleaks secret scan
  (`[pre-commit.secret]`) on a merge git makes without conflicts. A merge scan
  reads incoming commits that are on no remote too, with the gitleaks files of
  `HEAD` or an `origin` base. With Git 2.43 or later, `.gitattributes` hides no
  text from any scan.
  `PIPELINEKIT_ALLOW_SECRET=1` no longer skips the scan: it lets a finding or
  a failed scan through and is logged only then.
- `pre-commit` and `pre-merge-commit` refuse a commit that adds or changes a
  path on `config/never-stage.txt`, however it was staged
  (`[pre-commit.never-stage]`), with the matcher of `bash-guard.py`; a missing
  list warns (`[pre-commit.never-stage-failed]`). `/kit` probes both hooks
  with a staged `.env`.
- `bash-guard.py` refuses a pull request merge typed into the Bash tool
  (`gh.pr-merge`, `fetch.pr-merge`): `gh pr merge` in any form, the merge API
  through `gh api`, curl or wget, merging gh aliases, and the same fed to a
  shell or interpreter. A pull request merges only through `ship.py merge`,
  whose number must be that of the checked-out branch's pull request.
  The check is in `mergeguard.py`.
- `/kit protect` adds a GitHub ruleset to the default branch after asking;
  `/kit` warns when nothing refuses force pushes to it or its deletion.
- `bash-guard.py` asks before any force push, and refuses a git alias or
  `gh api` call that gets around its rules or the ruleset.

### Changed

- `bash-guard.py` has one entry in `settings.json`, without an `if`, for every
  Bash command; the installer puts it in place of the old entries.
- The round budget of a judge loop is four by default for a plan, a build or
  a stack, on a high-risk path too (it was three, or five with
  `start --high-risk`). `start` still takes `--high-risk` but says that it no
  longer changes the number of rounds; `Judge rounds: N` still does. A loop
  that is already open keeps the number it started with.
- A `Final round: full` line in a project's CLAUDE.md gives a full-panel judge
  loop a final round of the six roles, as `start --full-final` does;
  `Final round: combined` keeps the combined judges, even with
  `Judge rules off: all`. Any other final round runs the three combined judges;
  one whose 10 rests on less than a full read of this work reads every touched
  file whole, the others are skipped. `start` reads the line once: to keep
  the six-role final round for a loop already running, abandon it and start it
  again with the `Final round: full` line on its base branch. `start` prints
  the panel of each round on a `Panel by round:` line and the most judge runs
  a combined final round may add on its `Expected cost:` line, `brief` and
  `scorecard.md` mark the final round, `ship.py` names the combined judges that
  gave the last 10, and a reinstall keeps a `Final round:` line of the
  user-level `CLAUDE.md` under `## Local`.
- The judge loop's strongest judge raises only correctness, security,
  data-loss and money items; a round that only re-checks fixes runs it on Opus
  when no round since its last read shows a T3 case. `brief` prints each
  judge's model and why, and `loop.py status` prints which model judged each
  round and why (`judged by`).
- `ship.py merge` can now refuse a pull request it used to merge:
  - the checks run in a new order: green base, then acceptance, then review;
  - a test recorded with `--tester session` no longer counts for the merge;
  - `record --result pass` refuses a branch that names no issue, and an issue
    without an acceptance criteria checklist (a `chore/...` branch without an
    issue, say), unless the base branch has `Acceptance test: off`;
  - the base tip needs a passed CI run of its own, so a pull request into a
    branch that CI does not run on push (`release/**` here) waits until
    `gh workflow run ci.yml --ref <branch>` passed there;
  - a release waits for a passed `ship.py combined` on its head.
- The judge loop's last build round, ended by 10s or by the round budget, is
  refused while CI on the base or the head is not green.
- serena is pinned at 2.1.0, also in `.mcp.json` and `.mcp.json.template`,
  and registered with `--agent-interface tools`. The installer upgrades a
  serena on `PATH` whose `start-mcp-server --help` does not name that option
  (serena 1.x lacks it; one before 1.7.0 also stops on a
  `.serena/project.yml` that serena 2 wrote). serena 2
  rewrites those files for good; see `docs-source/upgrading.md`. The kit's
  `settings.json` denies serena 2's `serena_repl` tool, which runs Python
  outside `bash-guard.py` and the sandbox.
- `install.sh` keeps the files you added inside a kit skill folder: before it
  replaces the folder it copies them to `~/.claude/pipelinekit/backup/` and
  names them, also a file of your own at a path the kit's skill has, such as
  a `SKILL.md`. A file the last install listed, or one equal to a version the
  kit shipped (a `tests/` folder left by an older install), goes without one.
  All backups of one install share the local timestamp of
  `CLAUDE.md.bak-<stamp>`, the `frontend-design` folder's too.
- `install.sh` makes those backups, and moves an own `frontend-design` folder
  or agent with a kit name, before it copies any kit file: an install that
  stops because it cannot move one has copied nothing of the kit.
- `install.sh` refuses, at the start and before it changes anything, another
  `CLAUDE_HOME` that is not an absolute path of letters, digits and `._/@+-`
  (a relative one, or one with a space); it used to warn and leave the
  `judge-loop` skill as it was. `/kit` measures the size of the `judge-loop`
  and `ship` skills as the kit ships them.

- ship: a pull request with no check is not green where a workflow runs on
  pushes to its branch either; the `on:` block of each workflow decides, not
  a word in a comment.
- ship: `--allow-no-checks` no longer waits for a first check, a
  `--release yes` record stands until a new commit, `status` names a
  `Release files:` value that matches no file, and the release gate reads
  more version forms.
- ship: open work holds a merge: an unticked checklist item, and what a judge
  loop or a tester left open, needs an issue. A stopped test, `ship.py park`
  and a judge loop waiting for you label the pull request `needs-owner` and
  open an issue for you; while the label is on, or the issue is open,
  `status` and `merge` stop.
- kit, ship: the skills pre-approve only their installed helper, not any
  script whose path ends the same way; the skills page lists what each skill
  runs without asking.
- docs-writer pre-approves only its own helpers (`render.py`,
  `verify_toc.py`, `richness_check.py`, named by `"${CLAUDE_SKILL_DIR}"`), no
  longer every Bash command; any other command asks while the skill is active.
- The components page is split under the file size limit: the hooks and rule
  ids, the skills and agents, the self-check and shipping a pull request each
  have their own page.
- Every refusal of the kit's hooks and git hooks, `loop.report` and
  `pre-push.pr-merged-by-push` too, ends with a `Next:` line that names the
  step to take; a `/kit` run that finds a problem ends with
  `Next: run the Repair command above, then /kit again.`

### Fixed

- `install.sh` runs to its end without a `USER` variable or a global git
  identity, as in containers and cron jobs: `CLAUDE.md` names the login name.
- `install.sh` leaves the skills' `tests/` folders in the checkout and installs
  only the skills' scripts executable, so no `SKILL.md` is, also from a
  checkout on a Windows drive.
- A home folder with a space in its path: the installer and `/kit` read
  the hook commands whole instead of stopping at the space, so the install
  passes verify and a second install no longer wires every hook twice.
- Another `CLAUDE_HOME`: the `ask` rules that guard the kit's settings, hooks
  and config in `settings.json` now name that home (`~/...` below your home,
  `//...` elsewhere) instead of `~/.claude`. A reinstall replaces the
  `~/.claude` rules its manifest says an earlier install wrote there, and
  keeps and names any other, which may be your own. A home that is a link,
  the default `~/.claude` too, also gets those rules for the folder it
  resolves to.
- ship: a `CLAUDE.md` that cannot be read, such as a named pipe, is named
  and stops the merge instead of hanging `status` and `merge`; a linked one
  is read alike by the `policy` and `judged` gates.
- ship: `ship.py prepare` keeps the test reports out of `git status` before
  the first `record`.
- ship: on a draft whose checks were all skipped, `status`, `merge --dry-run`
  and `merge` say a check is still to come. The gate table and the waiting
  lines stay in order through a pipe.
- ship: when the head commit asks GitHub to skip the workflows (`[skip ci]`
  and the like), `status`, `wait` and `merge` say so and to push a commit
  without the tag, instead of waiting.
- kit: a `gh`, `claude` or `gitleaks` that fails on `--version` is a warning,
  not a pass.
- `bash-guard.py` reads git options and aliases as git does (`--no-ver`, an
  alias as its command) and refuses what it cannot see through
  (`[git.config-indirect]`), `HOME` or `GIT_CONFIG_*` set for git
  (`[git.config-environment]`), `git commit-tree` and `fast-import`
  (`[git.hookless-commit]`) and a NUL in a command. A command name, or an
  argument of `commit`, `push`, `merge` and the like, known only at run time is
  refused: write the branch name out. A command name the line itself shows
  passes ([Hooks](docs-source/hooks.md)). Shell reading is in
  `shellwords.py`, the wait check in `waitloop.py`.
- Event log: a log or state folder with a wider mode is made private, a `~`
  in `PIPELINEKIT_STATE_DIR` or `XDG_STATE_HOME` is expanded, and a log that
  cannot rotate takes events up to 4 MB. `/kit` Activity warns on an
  unreadable or unrotated log, counts skipped and future lines, and refuses
  `--days` and `--session` values such as `+7`.
- Event log: a URL loses a password with a `/`, path parameters and an
  encoded `?` or `#`; blank fillers are dropped; a session id or folder that
  is not a string is stored empty; the manifest's `origin` is cleaned alike.
  The hooks read and write UTF-8 whatever the locale, and `commit-msg.emoji`
  no longer names the emoji.
- `post-edit-format` is now `post-edit-format.py` and runs prettier on stock
  macOS, which has no `timeout`: a prettier that runs longer than 5 s is
  stopped. A reinstall removes the old `post-edit-format.sh` (kept if you
  edited it) and its `settings.json` entry.
- Stack updates preserve unrelated worktrees and stop before pushing on
  incomplete checks. Pre-push checks continue after individual lookup failures.
  Recovery commands use the installed kit, and docs checks catch broken
  cross-page links
  ([#512](https://github.com/Bruce188/pipelinekit/issues/512)).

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
  Cygwin).
- `.gitattributes` forces LF, so a Git for Windows checkout no longer breaks
  the hook shebangs.
- `verify.sh` runs each hook once instead of only checking that it exists.

### Self-check

- `/kit` reports what is not working in an install: missing or changed files,
  hooks that no longer block or allow what they should, kit entries missing
  from `settings.json`, a changed global `core.hooksPath`. The checks are in
  `claude/skills/kit/check.py` (`--quick`, `--verbose`, `--json`).
- The installer writes `~/.claude/pipelinekit/manifest.json` (version, commit,
  file hashes, the kit's settings entries); the check compares against it.
- `verify.sh` runs the same checker.
- Every refusal names its rule id (`[git.no-verify]`), and the hooks log each
  block, ask, override and error in `~/.local/state/pipelinekit/events.jsonl`:
  rule id, reason, session and working directory, never the command text. Only
  its owner can read the file, it rotates at 1 MB, and `PIPELINEKIT_LOG=0`
  switches it off.
- `/kit` has an Activity section: what the hooks blocked, asked about or
  failed on in the last 7 days, grouped by rule (`--days N`, `--session ID`).
  The live probe also checks that refusals reach the log.
- A SessionStart hook (`session-check.py`) runs the quick check and prints one
  line naming `/kit` when something is broken. It never blocks a session, and
  `PIPELINEKIT_SESSION_CHECK=0` switches it off.
- CI runs the checker on a fresh install and on one with a hook removed, also
  every Monday and on demand. A failed scheduled run opens or comments on the
  issue `Weekly self-check failed` (`scripts/ci-report.sh`).
- `/kit` has an Updates section: once a day it asks the checkout's remote for
  commits this install lacks and says `up to date`, `update available` or
  `not checked`. It never counts as a problem; `PIPELINEKIT_UPDATE_CHECK=0`
  switches it off.
- `/kit update` lists the new commits, asks, fast-forwards the checkout to the
  commit it listed, runs the installer with the options chosen at install time
  and runs the self-check (`claude/skills/kit/update.py`). It refuses on
  uncommitted changes, another branch, own commits or a remote that moved in
  the meantime.
- The Environment section says when the Bash sandbox keeps `gh` from reading
  its own login file, and which setting fixes that.
- The Environment section says whether `gh` is logged in (the output of `gh auth
  status` is never shown), whether Playwright for python3 can start chromium or
  has no browser downloaded, and which Playwright a Node project's
  `node_modules` hold. These lines are `[pass]` or `[info]`, and nothing of the
  project runs.
- The installer replaces a kit hook entry edited to start through an interpreter
  (`python3 .../session-check.py`) or with a second command after it
  (`...bash-guard.py; my-audit`, named among the removed entries) instead of
  adding a second one. `/kit` warns about a kit hook wired twice on one event
  when both entries match the same call.
- A hook of your own in `settings.json` whose file is gone is a `[warn]` worded
  as yours, and no longer a problem at session start.
- `/kit` gives `session-check.py` 6 seconds instead of about 23, and says when
  it timed out.
- `session-check.py` reads at most 1 MB of the check's report and waits at
  most a second for its input to end.
- A session-start check dropped at its time limit also ends a process that left
  its process group with `setsid` (Linux). The hook records
  `session-check.stopped` when it is ended from outside, and does nothing on a
  resume, `/clear` or a compaction, also when wired without a matcher.
- A new session also hears in one line what waits in its checkout: judge loops
  that stopped to ask, are blocked, stalled, spent or on hold, items waiting for
  the owner's answer (`owner:` rows, `Q:` lines in `questions.md` with no reply)
  and branches whose last ship round failed (`claude/hooks/openwork.py`). Counts
  only, nothing when nothing waits, and a count that runs out of time says what
  it found so far. `PIPELINEKIT_OPEN_WORK=0` switches it off.

### Shipping

- `ship` skill (`/ship`): Claude finishes the pull requests it opens. A fresh
  agent acceptance-tests the change against the issue's criteria, findings are
  fixed and tested again, and `ship.py` merges once every gate holds: own pull
  request, not a release, no required review, branch up to date, a passed test
  for exactly this commit, green CI.
- A `judged` gate, before `tested`: the branch's build loop ended in 10, a used
  budget or the user's accept on the head or an earlier commit, or a skip is
  recorded for the head. A loop waiting for the user stops the merge (exit 3),
  `Judge loop: off` on the base branch or in the user-level `CLAUDE.md` passes,
  and the gate names where the line stands. The ship skill and the `CLAUDE.md`
  template judge the build before the acceptance test; the docs state the limits
  of a local record.
- A `linked` gate, after `release`: a pull request into the default branch
  passes when GitHub lists every issue it names (the branch's issue number
  and each `Closes #N`) as one it closes, and fails with the reason
  for a missing, misspelt or shared keyword (`Closes #1, #2` closes only #1).
  Keywords in code and HTML comments do not count, and `Part of #N` marks a
  pull request that does only part of its branch's issue. A pull request into
  another branch fails on a misspelt keyword, and otherwise passes and names
  the release pull request that closes its issues. After a merge into the
  default branch `ship.py` names the issues still open after 15 seconds;
  after a merge into another branch it adds one `Closes #N` line per issue to
  the release pull request when the same account opened it, or else prints
  the lines. In a stack the next pull request up carries the `Closes`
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
- Upgrading: an open branch without a record fails `judged`; record work built
  before the update with
  `loop.py skip --reason "built before the judge loop" --user-ok`, after asking
  the user. A pull request that fails `linked` gets one `Closes #N` line per
  issue, and a branch that fails `up-to-date` is updated before `ship.py record`
  (which takes `--base BRANCH`) accepts a pass.
- Release pull requests, tags, publishing, other people's pull requests and
  anything behind branch protection stay with the user. `Merges: ask first` in a
  project's `CLAUDE.md` opts out.
- The release gate reads the branches, the title and the diff, and holds a
  version set anywhere but where other things keep theirs (lock files,
  dependency tables, tool pins, CI, tests, docs). `record --result pass` takes
  `--release yes` or `no`, a project names its own with `Release files:` and
  `Release branches:` lines in its `CLAUDE.md`, and a branch that pull requests
  were merged into counts as a stage.
- After marking a draft ready the helper watches the pull request before it
  merges (30 seconds, 90 where a check is still to come; `--settle`). Where
  workflows run on pull requests, one without any check is not green, and a
  check skipped on the draft does not count as a run (`--allow-no-checks` says
  otherwise).
- A judged stack merges bottom-up: a `stack` gate holds a pull request until the
  stack's last round is counted, nothing is open on it or below it while the
  loop runs, no unjudged commit came on its branch, and the pull request below
  it, also the top of a stack it is based on, merged. After a merge, your own
  pull requests based on the merged branch move to its base and get that base
  merged in; others are only named. A loop record the gate cannot read holds the
  pull request until it is repaired or moved away.
- `gh pr merge --admin` is on the `permissions.ask` list, `docs/uat/` (local
  test reports) is on the never-stage list, and `/kit` reports whether `gh`
  and Playwright are available.

### Design

- `frontend-design` skill, vendored unchanged from `anthropics/skills`
  (`skills/frontend-design` at commit
  `41bbe19d1a1a7eaab5e7bb9050a417e5c6cffc8f`) under the Apache License 2.0.
  `SOURCE.md` in its folder records them, the checksums and how to move to a
  newer commit.
- The `CLAUDE.md` template has a Design section: load `frontend-design` before
  building or reshaping anything a person looks at, after the project's own
  design system and the host's rules; `dataviz` decides chart form when the
  session has it; skip it for small fixes inside an existing design.
- `docs-writer` has a Design section: `frontend-design` guides new snippets,
  template changes and raw HTML, within the template's CSS variables and
  without remote assets.
- `/kit` adds an `[info]` line when a `frontend-design` plugin is enabled in
  the user settings next to the kit's copy, and says how to keep one.
- The installer moves your own `frontend-design` skill to
  `~/.claude/pipelinekit/backup/` once and prints where; a link of that name is
  removed, not its target.

### Agents

- Four agents, installed to `~/.claude/agents/`: `kit-planner` (model `opus`)
  writes a plan, `kit-builder` (`opus`) builds it failing test first and
  commits, `kit-judge` (`opus`, tools `Read, Grep, Glob`) scores a plan or a
  build with one JSON object, and `kit-strong-judge` (`fable`, the same tools
  and text) judges only when the judge loop calls T3.
- The installer moves an agent file of your own with one of those names to
  `~/.claude/pipelinekit/backup/` once and prints where; a link of that name is
  removed without touching its target. Other agents are left alone. Its last
  line says to start a new session to load the agents, also when the
  verification fails. An old copy of the kit's own agent, left by an install
  that stopped before its manifest, is replaced without a backup. Your own
  files are moved before any kit file is copied: when one cannot be backed up,
  the installer stops with one line, leaves the file as it was and has copied
  nothing of the kit.
- `/kit` fails when an agent file is missing, or when `kit-judge.md` or
  `kit-strong-judge.md` has a frontmatter key besides `name`, `description`,
  `model` and `tools` or other tools than `Read, Grep, Glob`. It lists an edited
  agent file under "Changes since install".

### Judge loop

- `judge-loop` skill (`/judge-loop`): a change beyond a small fix is planned by
  `kit-planner`, built by `kit-builder` and scored from 0 to 10 by fresh
  `kit-judge` agents, one `general` judge or, for a large or sensitive change,
  six, until each gives 10 within a round budget. `loop.py` keeps the state
  under `docs/loops/` (never staged) and says what comes next.
- A build judge reads `hunks.patch` first (the changed hunks with five lines of
  context, without lines that only moved), then `map.md`, its last result and
  `criteria.md`, and opens a source file only for a fact the hunks do not show.
  It answers `"read": "hunks"`, or stops at about 30 tool calls with `"read":
  "part"`; a 10 still needs every touched file read whole, without a cap.
- Tiered review: judges run on Opus and answer three questions with `win`
  (H/M/L) and `risk` (L/M/H; low means the exact diff can ship as it is, never
  green CI alone), both on the scorecard, and `loop.py round` calls the
  strongest model (`kit-strong-judge`, Fable) only on disagreement, medium or
  high risk, a path of the project's `High risk:` line (shown by `/kit`) or a
  release PR, and prints why, or that the loop ends without it. `Second family:
  codex` adds a Codex judge and stops the loop when Codex is missing; a new docs
  page has the swarm rules. To upgrade, run the installer again, start a new
  session (until then every loop is refused with `agents/kit-strong-judge.md is
  not installed`) and ask the judges of an open loop again.
- The `CLAUDE.md` template gains a "Plan, build, judge" section with the rules
  for every agent it starts: read a file whole once or search first, nothing
  twice, short output, a JSON form or at most 15 lines. The agent files and the
  ship skill's tester brief carry the same rules.
- A project sets its own terms in its `CLAUDE.md`: `Judge loop: off`,
  `Judge rounds: N`, `Judges: correctness, tests`. In the user-level `CLAUDE.md`
  they survive a reinstall, under `## Local`.
- Work of several issues is built and judged as stacks of pull requests:
  `loop.py stacks` groups issues that touch the same files into chains of at
  most five pull requests and about 2,500 changed lines, and
  `start build --stack` judges a chain in one loop once each pull request is
  built and self-reviewed, each item naming its pull request. `loop.py wait`
  marks a loop whose judges cannot run yet, and `Stacks: off` keeps one loop per
  pull request.
- A judge lists a hand-written file over 1,500 lines or 50,000 bytes that the
  work creates or makes longer as an item.
- Installed into another `CLAUDE_HOME`, the skill names `loop.py` by that path;
  for a home that is not an absolute path of letters, digits and `._/@+-` the
  installer warns and leaves the skill as it is.
- `round` heads the fix list `Items to fix:`; the fix prompts and the agent
  files give the order to fix in, blocking items first.
- A build loop is always named after its branch (`docs/loops/<branch>/build/`),
  and its state records the plan loop it came from as `plan_loop`, with the
  sha256 of the judged plan. With no loop open, `status` and `leftovers` show
  the checked-out branch's own build loop.
- A project agent file or folder that cannot be read stops `start` and `brief`
  with exit 3 and the path, as a link or an oversized file does; with `--agents
  fallback` it is passed over with a note.
- `status` and `brief` print a note for each area of a loop's `map.md` without a
  notes file `areas/<name>.md`, or whose name cannot be a file name;
  `status --json` lists the notes under `warnings`.
- `brief` refuses a round on unchanged work with one note per item that holds
  it: the `changes.md` row to write and the agent that writes it. A row marked
  with a round not counted yet does not count, and `save` gives a 10 with a
  blocking item its own reason and hint.
- `save` refuses an item whose evidence names no place (a `file:line`, or a
  section of the plan or a criterion by its heading, number or quoted name) and
  says which form it expects.
- `start` does not ask `gh pr view` for the base in a repository without a
  remote, and reads a remote that `gh` does not know as GitHub as no pull
  request.
- The installer leaves the `judge-loop` tests in the repo, and `/kit` no longer
  expects them in the installed skill.
- A command whose new `state.json` would be too big to save puts back the files
  it wrote or moved in the loop folder, and the earlier loop `start` moved
  aside. The refusal says how many files were put back, or which could not be;
  once the cause is fixed, the same command runs again.
- `start build` on the base branch also names the way to a plan loop
  (`loop.py start plan --name <issue>-<slug>`), which still starts there; with
  `--stack` it names the stack's top branch to switch to.
- Without a remote, `start build` and `skip` on the base branch also say to move
  it back to the commit the work began on. `skip` above the exempt size has its
  own question for the user, a question needs no skip record, `leftovers --dir`
  writes the repository and home folders as `<repo>` and `~` and names items in
  code, `settle` and `save` show a refused role or id cut, odd characters as
  `?`, and size limits are decimal.
- A full-panel loop runs the six roles in round 1 and three combined judges at
  high effort after it (`correctness+tests`, `security+operations`,
  `user-experience+scope`); `start --full-final` makes the final round a full
  one. The state, `status` and `scorecard.md` name the panel of each round, six
  roles a `Judges:` line chose keep their judges every round, and a judge after
  a combined round starts from the results for its roles.
- `loop.py start` reads a user-level `CLAUDE.md` that is a link, so its `Judge
  loop: off`, `Judge rounds` and `Judges` lines count; a link to a named pipe, a
  folder or nothing is named in one line instead of hanging. The loop's own
  files are still not read through a link.
- The judge list closes after a round with no blocking item open: judges then
  say which of their listed items are still open and add only blocking ones, and
  later items go to `followups.md`, which the hand-over names, without lowering
  the score. A judge whose list is empty keeps its 10, the loop ends `done` when
  every list is empty, and `loop.py close --from <round>` closes the list of a
  loop already running. `Judge to 10:` and `Judge to the cap:` lines in the
  project's `CLAUDE.md` say which work runs past the round budget; `start`
  prints the scope.

- Every loop has a token budget in weighted tokens (5 x output + fresh input +
  0.1 x cache read), 2.5M or a `Judge budget: N` line: `start` prints the
  estimated cost and cuts the round budget to fit, `status` shows the cost so
  far, and a loop whose next round would pass it stops as `spent` and asks the
  user (`resume --tokens N` adds to it). `start` on work already judged asks
  first (`--rejudge` with the decision a new result would change).

- Before round 1 the new read-only `kit-sweeper` agent, on the builder's model,
  lists contradictions, stale pointers, words used two ways, gaps against the
  criteria and bugs in `sweep.md`, and the builder answers each with a commit or
  a reason. A second sweep runs before the final round when the fixes since
  round 1 changed over 30% of the change. `start --no-sweep` skips it, `loop.py
  sweep save` and `sweep skip` drive it, and `status` shows it.

- Judges label every item `blocker`, `should` or `nit` and end with a verdict,
  `APPROVE` or `CHANGES`; a test request is a nit unless it names a realistic
  regression. A loop stops early after a round that leaves only nits, after two
  rounds in a row without a blocker or should, or when the fixes after a round
  changed only docs, comments or formatting or added more than 400 lines
  (`Judge growth: N`); a `Judge rules off:` line turns rules off. The round
  budget is 3, or 5 with `start --high-risk`, and rounds after round 1 run three
  combined judges. `round` and `status` show the open items per label and each
  round's cost (`rounds.jsonl`). The reviewer brief follows the `sol-loop` rules
  of t3dotgg/tstack (MIT).
- What a loop leaves open needs an issue number before it ends: `brief` exits 3
  while an `owner:` row or a question in `questions.md` has neither a decision
  nor an issue, and `abandon` while a follow-up has no issue. `settle` takes
  `--done` or `--issue N`, also for owner rows, settled and later items, and
  `leftovers --file` opens the missing issues with gh and records their numbers,
  labelled like the loop's issue, a question assigned to the owner. `finish`
  ends a loop only once every follow-up has an issue, checked with gh, and every
  branch is pushed with a pull request, then lists the issues for the closing
  report and the pull request; `start build --plan-loop` needs a plan loop that
  passed `finish`, and copies its `questions.md` and `settled.md`.
- An `Owner decides: <kinds>` line in a project's `CLAUDE.md` names the kinds of
  judge loop item that wait for the owner, such as `money`; the judges tag each
  item with one of them or `none`. An open item of a named kind keeps the pull
  request open: the stop report and `finish` name it, and the ship `judged` gate
  asks the user. Without one the open items become issues and it merges.
- Left-out work needs an issue too: a plan loop does not end done while an entry
  of the plan's `## Left out` section has no `(#N)`, nor a build loop while a `-
  followup:` row of its `changes.md` has none; `round` names each. The planner
  and builder prompts name both places, the scope judge scores `follow_ups` on
  filed work, and `status` lists a judged plan loop without a build loop as
  `plan <name>: judged, not built`.

### File size limit

- A hand-written file has at most 1,500 lines and 50,000 bytes, so one read
  returns it whole. The `CLAUDE.md` template states the limit: new code past it
  goes in a new file.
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

### Gardening

- `garden` skill (`/garden`): audits the current project and reports ranked
  findings, each with an id, its evidence, the change and a size, under Friction
  (median, longest and failed share of the last 20 finished CI runs on the
  default branch, read with `gh`; commands timed with `garden.py time`), Checks
  (lint, format, types, tests, CI, commit hooks and secret scan for Node,
  Python, .NET, Go and Rust, with the file that shows each), Pruning (Python
  tests that assert nothing, skipped tests, dead-code tools) and Guidance
  (`CLAUDE.md`, findings still open from the last run). The scan runs nothing
  from the project; the skill asks before it changes anything and fixes each
  picked finding as its own issue and pull request through `ship`, and `/garden
  report` stops after the report. `garden.py record` keeps the run in
  `docs/garden/` (in `.git/info/exclude` and on the never-stage list).
- `garden` reports a project folder that cannot be listed as "file list not
  available", and an unexpected error in `scan`, `record` or `time` as one
  line, `internal error (<class>, line <n>)` (`record` and `time` exit 70). The
  skill says what to do when one of them fails.
- `ship` gains a root cause step: a finding that comes from a pattern gets the
  rule, hook, check or test that would have stopped it.
- The session-start hook reminds of `/garden` in one line when a project's last
  run is over 30 days old, at most once in 7 days; `Garden reminder: off` in the
  project's `CLAUDE.md` or `PIPELINEKIT_GARDEN=0` turns it off.
- The `CLAUDE.md` template gains a "Gardening" section.

### Security

- Native permission rules: `deny` Read/Edit of `.env*` (except
  `.env.example/.sample/.template`), private keys, `~/.ssh`, `~/.aws`,
  `~/.kube/config`, `~/.config/gh/hosts.yml`, credentials files; `ask` before
  editing Claude settings/hooks/`~/.gitconfig` and before `reset --hard`,
  `clean -f`, force push, `branch -D`, `checkout/restore .`. Deny and ask hold
  in bypassPermissions mode.
- `env-scrub.py` removed without replacement; secrets stay out of reach through
  deny rules.
- Fixed: `block-stage-sensitive` turned a block into an allow after three
  denials (`denial_tracker.py`, removed) and sent its reason to stdout.
- Global git hooks in `~/.claude/git-hooks` (`core.hooksPath`): `commit-msg`
  (conventional commits incl. `revert`, `!`, scopes; rejects wip outside agent
  worktrees, AI attribution, emoji; passes Merge/Revert/fixup!), `pre-commit`
  (gitleaks on staged changes with the right syntax for 8.19+ and older; warns
  if gitleaks is missing), `pre-push` (refuses main/master from git's ref list).
  Each chains to the repo's own `.git/hooks/<name>` or `.githooks/<name>`.

### Added

- The `CLAUDE.md` template tells Claude to archive finished side sessions it
  started, and `session-check.py` reminds it to check for any left when you
  reopen the starting session. See [Sessions](documentation/sessions.html).
- `exchange-api-keys` skill.
- `mobile` skill, replacing `expo` and `ios`. It covers native Android builds
  from WSL2 (Gradle, adb through the Windows server or wireless debugging),
  iPhone home-screen web apps (service worker updates, LAN HTTPS with a private
  CA, debugging Safari without a Mac), Expo/EAS as a reference, and a release
  and security checklist.
- skill-creator `evals/` for `dotnet-conventions`, `deploy`,
  `exchange-api-keys`, `mobile` and `docs-writer`.
- `claude/config/settings.template.json`, merged into `settings.json` by the
  installer.
- docs-writer browser test (`tests/test_interactive.py`) that drives every
  widget in headless Chromium; prints SKIP without playwright.

### Changed

- One `bash-guard.py` replaces `block-dangerous-commands`, `block-push-main`,
  `block-stage-sensitive` and the Bash-side `validate-commit-msg`, parses once
  (shlex, git global options, wrappers, `sh -c`, `$()`) and runs only for
  git/docker/podman/curl/wget/DB-client commands via `if`, with `onFailure:
  block`. It closes bypasses (`git stage`, `git -C`, `commit -a`, `add -- .`,
  `add :/`, `remote set-url`, `+main`, `HEAD:main`, `--no-verify`, `-c
  core.hooksPath`, `curl | sh`, `bash <(curl)`) and false positives (`docker -v
  .:/app`, read-only global git config reads, `grep "drop table"`,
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
  agents. A router plus one reference file per platform, with corrected CLI
  commands, secrets kept out of argv and guidance on trading-bot deploy overlap.
- Rewrote `dotnet-conventions`: path-scoped, EF Core migration workflow,
  FluentAssertions 7.x pin, SQLite in-memory for tests, BackgroundService
  rules, .NET support dates.
- Merged `security-conventions` into
  `dotnet-conventions/references/security.md`, with corrected antiforgery
  guidance: a global `AutoValidateAntiforgeryTokenAttribute`;
  token-authenticated APIs are exempt. The `security-auditor` reference is gone.
- `CLAUDE.md.template` rewritten: ~55 lines, English, no imported rule files. It
  gained the "no workflow jargon in commit or PR text" rule, an Azure (`az`) row
  in the deploy platforms table, a GitHub section (issues, branches, PRs, CI
  logs, releases) and clearer serena vs Grep guidance.
- docs-writer scripts work from an installed skill dir, on the cwd or `--root`;
  SKILL.md uses `${CLAUDE_SKILL_DIR}`. Batch mode (`render.py` with no
  arguments) renders `docs-source/*.md` and inlines the search index, so search
  works from `file://`.
- docs-writer snippets are generic and take their content from a JSON child.
- `install.sh` rewritten (2,560 to ~300 lines): it overlays files in place
  instead of moving `~/.claude` aside, merges the settings template after a
  backup (the user's own hooks and rules stay) and removes only unmodified kit
  files of earlier builds. It offers to set the global `core.hooksPath`
  (`--git-hooks`/`--no-git-hooks`, `PIPELINEKIT_GIT_HOOKS`) and sets
  `attribution` to empty strings.
- `verify.sh` checks the kept hooks, git hooks and skills, that every
  `settings.json` hook command resolves, that attribution is off and the deny
  rules are present.
- CI runs the git-hook, installer, pytest hook and docs-writer tests.

### Fixed

- The installer names the backup of your own agent or `frontend-design` folder
  by an absolute path without a doubled slash, also for a relative `CLAUDE_HOME`
  or one that ends in `/`.
- docs-writer: the richness check counted inline script/style as prose words.
- docs-writer: before-after-slider dropped its placeholder children.
- docs-writer: widgets and template features (search from `file://`, the
  mobile ToC button, comparison tabs, terminal simulator) now work.
- `mobile` skill: an example path contained a personal home directory.
- CI runs `ruff check` and `ruff format --check` on the whole repo with a
  pinned ruff (0.17.7) instead of on some folders, and docs-writer passes both.
- The kit test for a warning after an update no longer needs gh on PATH.
- `/kit` Updates: the line shows without `--verbose`; `--no-remote` without a
  recent answer says `not checked`; a remote that did not answer is named
  with how long ago it was asked and `--refresh`, which asks again now. The
  remote is asked while the other checks run, so a silent one adds at most
  what is left of its 5 seconds once they are done.
  A missing checkout, a folder that is no git checkout and a branch name the
  kit does not take each get their own reason, in `/kit update` too, which
  also names a checkout without `scripts/install.sh`.
- `/kit` Bash sandbox warning: it sees broader `Read` deny rules such as
  `Read(~/.config/**)` and a login file moved by `GH_CONFIG_DIR`, stays on
  when only some `gh` commands are excluded, and is an `[info]` when
  `GH_TOKEN` or `GITHUB_TOKEN` gives gh its token (`GH_ENTERPRISE_TOKEN` or
  `GITHUB_ENTERPRISE_TOKEN` when `GH_HOST` names a GitHub Enterprise Server
  host).
- `/kit --json`: `update` carries a `reason` when the check did not run
  (`no-checkout`, `no-commit`, `no-branch`, `no-remote`, `unreachable`,
  `branch-gone`, `quick`, `switched-off`); under `--quick` it was empty.
- `/kit` repair command: it repeats the git-hooks choice the install manifest
  records, and a manifest without a `serena` field goes by whether serena is
  installed. `/kit update` runs the installer with the same options, so its `By
  hand:` line matches, and an install that lost `installer_options.py` gets the
  command with the options to give named.
- `/kit --quick` shows the Bash sandbox line too.
- `/kit` names `core.hooksPath` and the checkout once, as plain paths, lines the
  installer repairs point at the `Repair:` line, and `--json` no longer has
  `kit.checkout`. `/kit` and the installer read a hook command's file as a shell
  does and show it without quotes, so `bash-guard.py;echo x` is the kit hook to
  both.
- The session-start line says its count comes from the quick check.
- `/kit` warns when the SessionStart entry of `session-check.py` has another
  type or timeout than installed, or when `disableAllHooks` is set.
- `/kit update`: when the checkout moved but the install did not finish, `apply`
  prints a `By hand:` line and ends with a `Partly updated` line that names how
  the installer ended and what the self-check said; when only the self-check did
  not run, it says the installer finished and to run /kit. A `check.py`
  that does not load is named, with a `By hand:` line to switch back to the
  branch and update; without `installer_options.py` the last line names the
  installer options. An unusable `--to` value is refused in one line that names
  the format, and `plan` gives up on a silent remote after 15 seconds.
- A reinstall keeps the lines of the user-level `CLAUDE.md` that neither the new
  template nor the one it replaces has. It moves them under a `## Local` heading
  at the end of the new file, names up to five and counts the rest, and leaves
  what is already there. A kit line the user edited is kept there too, with the
  kit's wording back in its section. `/kit update` ends by naming every
  installer warning.

### Removed

- `commit-conventions` skill: `CLAUDE.md.template` and the `commit-msg` hook
  cover it.
- `security-conventions` skill (merged into `dotnet-conventions`).
- `ios` skill.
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
  gates and review panel. Now built-in plan mode, subagents, `/code-review`,
  `/security-review` and `/loop`.
- Persona agents and `persona`; `host-adapters`; `model-overlays`; `modes/`;
  `rules/`; `tresor-resources`; `snippets`; `commands`.
- `caveman-mode`, `caveman-compress`, `claude-md-enhancer` (now `/init`),
  `write-a-skill` (now `skill-creator`), `secret-scanner` and
  `dependency-auditor` (now `/security-review`), `research` (now `/loop`),
  `build-hook`/`test-hooks` (now `update-config`), `playwright`,
  `financial-data-analyst`, `synced`, `zoom-out`, `ascii-diagram`,
  `code-health`, `context-dump`, `document-release`, `incident`,
  `landing-report`, `learn`, `uat`, `codegraph-init`, `graphify-init`.
- Hooks: `subagent-first-nudge`, `context-budget-advisor`, `context-warning`,
  `post-compact-context`, `session-start-*` (now built in), `skill_budget`,
  `completion-gate`, `stop-completion-gate`, `tdd-red-phase-gate`,
  `tdd-order-check`, `test-logger`, `validate-task-spec`,
  `verify-worktree-commit`, `memory-journal` (now auto-memory),
  `strip-ai-attribution` (now the `attribution` setting), `claude-md-guard`,
  `notify-emit`, `cost_log`, `kill-rogue-mcp-daemon`, `mcp-rss-cap`,
  `agent-caveman-gate`.
- MCP setup for agentmemory, codegraph, graphify, local-rag and
  sequential-thinking (agentmemory: now auto-memory).
- `scripts/migrate_flatfile_memory_to_agentmemory.py`, sandbox and index
  scripts, `docs-source/`, the old kit's `documentation/` HTML, `examples/`.

## 0.0.1

Initial pre-release with the `/pipeline` orchestrator. See git history.
