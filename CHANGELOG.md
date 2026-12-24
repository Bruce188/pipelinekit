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
  `wait.poll-loop`, four new `if` entries (`sleep`, `while`, `until`, `for`)
  in `settings.json`, logged as a `warn` that `/kit` counts under Activity.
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

### Changed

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

- ship: a pull request without any check is not green where a workflow runs
  on pushes to its branch either. The `on:` block of each workflow decides,
  with its branch filters: those of a pull request trigger are read against
  the base of the pull request, those of a push trigger against its branch; a
  word in a comment does not count, and where no workflow runs for the pull
  request nothing waits for a first check. Path filters are not read.
- ship: `wait` and `merge` with `--allow-no-checks` no longer wait for a
  first check; a `--release yes` record stands until a new commit; the
  opt-out line counts in quotation marks; `Release files:` values are read
  the way `.gitignore` reads them, and `status` names one that matches no
  file; the release gate reads more version forms (a tuple, plugin and
  userscript headers, Sphinx, Ant, `debian/changelog`, `.nix`, Vite).
- kit, ship: the skills pre-approve their installed helper only
  (`"${CLAUDE_SKILL_DIR}/check.py"`, `update.py plan`, `ship.py`, in quotes so
  that a home with a space works), no longer any script whose path ends the
  same way; the components page lists what each skill runs without asking.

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
- ship: a `CLAUDE.md` that cannot be read, such as a named pipe at
  `~/.claude/CLAUDE.md`, is named and stops the merge instead of hanging
  `ship.py status` and `merge`.
- ship: `ship.py prepare` adds `docs/uat/` to `.git/info/exclude` before the
  acceptance test and prints where the report and screenshots go, so
  `git status` does not list the reports before the first `record`.
  `ship.py status` and `merge --dry-run` still change nothing.
- ship: `ship.py status` and `merge --dry-run` show the `ci` gate of a draft
  whose checks were all skipped as pending where a workflow runs on pull
  requests: a check is still to come, as `merge` finds after marking it
  ready. The gate table and the waiting lines come out in order through a
  pipe, and the docs say how `--grace` sets the settle time and which runs
  do not end with an outcome line.
- ship: `ship.py status`, `wait` and `merge` name the cause when the message
  of the head commit asks GitHub to skip the workflows (`[skip ci]`,
  `[ci skip]`, `[no ci]`, `[skip actions]`, `[actions skip]`, a
  `skip-checks: true` trailer) and no check is on it, and say to push a
  commit without the tag, instead of waiting for a check that never comes.
- kit: a `gh`, `claude` or `gitleaks` that fails on `--version` is a warning,
  not a pass.
- ship: the `judged` gate reads a user-level `CLAUDE.md` that is a link,
  through the same reader as the `policy` gate; a link to a named pipe, a
  folder or nothing is named in one line by both gates.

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
- The Environment section says whether `gh` is logged in (from the exit code
  of `gh auth status`; its output is never shown), whether Playwright for
  python3 can start chromium or has no browser downloaded, and in a Node
  project the Playwright its `node_modules` hold, read from the package's
  own files (nothing of the project runs). These lines are `[pass]` or
  `[info]`.
- A kit hook entry edited to start through an interpreter
  (`python3 ~/.claude/hooks/session-check.py`) is replaced by the installer
  instead of getting a second entry next to it, and `/kit` warns about a kit
  hook wired twice on one event when both entries match the same call. One
  with a second command after it (`...bash-guard.py; my-audit`) is replaced
  too, and named among the removed entries.
- A hook of your own in `settings.json` whose file is gone is a `[warn]` worded
  as yours, so the session-start check no longer counts it as a problem.
- `/kit` gives `session-check.py` 6 seconds and says that it timed out, instead
  of waiting about 23 seconds and saying that it does not start.
- `session-check.py` reads at most 1 MB of the check's report and waits at
  most a second for its input to end.
- A session-start check dropped at its time limit also ends a process that
  left its process group with `setsid` (Linux). The hook records
  `session-check.stopped` when it is ended from outside, and does nothing
  on a resume, `/clear` or a compaction, also when wired without a matcher.
- A new session also hears what waits in its checkout, in one line: judge
  loops that stopped to ask, are blocked, stalled or spent, or are kept
  waiting, items waiting for the owner's answer (`owner:` rows, `Q:` lines in
  `questions.md` with no reply) and branches whose last ship round failed
  (`claude/hooks/openwork.py`). Counts only; nothing new is printed when
  nothing waits.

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
- A pull request of a judged stack merges bottom-up: a `stack` gate holds it
  until the stack's last round is counted, nothing is open on it or below
  it while the loop runs, no unjudged commit came on its branch, and the
  pull request below it, also the top of a stack it is based on, merged. After a merge, your own
  pull requests based on the merged branch move to its base and get that
  base merged in; others are named, not moved. A loop record the gate cannot
  read holds the pull request until it is repaired or moved away.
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

- Four agents in `claude/agents/`, installed to `~/.claude/agents/`:
  `kit-planner` (model `opus`) writes a plan, `kit-builder` (model `opus`)
  builds it failing test first and commits on the work branch, `kit-judge`
  (model `opus`, tools `Read, Grep, Glob`) scores a plan or a build with one
  JSON object, and `kit-strong-judge` (model `fable`, the same tools and text)
  judges only when the judge loop calls T3.
- The installer moves an agent file of your own with one of those names to
  `~/.claude/pipelinekit/backup/` once and prints where; a link of that name is
  removed without touching its target. Other agents are left alone. Its last
  line says to start a new session to load the agents, also when the
  verification fails. An old copy of the kit's own agent, left by an install
  that stopped before its manifest, is replaced without a backup. Your own
  files are moved before any kit file is copied: when one cannot be backed up,
  the installer stops with one line, leaves the file as it was and has copied
  nothing of the kit.
- `/kit` fails when an agent file is missing, when `kit-judge.md` or
  `kit-strong-judge.md` has a frontmatter key other than `name`,
  `description`, `model` and `tools`, or when it does not have the kit's tools
  line `Read, Grep, Glob`; it lists an edited agent file under "Changes since
  install".

### Judge loop

- `judge-loop` skill (`/judge-loop`): a change that is more than a small fix
  is planned by `kit-planner`, built by `kit-builder` and scored from 0 to 10
  by fresh `kit-judge` agents, one `general` judge or, for a large or
  sensitive change, six (correctness, tests, security, scope, operations,
  user experience), until each gives 10 within a round budget.
  `claude/skills/judge-loop/loop.py` keeps the state under `docs/loops/` and
  says what comes next; `docs/loops/` is on the never-stage list.
- A build judge reads `hunks.patch` first: the changed hunks with five lines
  of context, without the lines that only moved. Then `map.md`, its last
  result and `criteria.md`; it opens a source file only for a fact the hunks
  do not show and answers `"read": "hunks"`, or stops at about 30 tool calls
  with `"read": "part"`. A 10
  still needs every file the change touches read whole, and that read is not
  capped.
- Tiered review: judges run on Opus and answer three questions with `win`
  (H/M/L) and `risk` (L/M/H), both on the scorecard; low risk means the exact
  diff can ship as it is, never green CI alone. `loop.py round` calls the
  strongest model (`kit-strong-judge`, Fable) only on disagreement, medium or
  high risk, a path of the project's `High risk:` line or a release PR, and
  prints why, or that the loop ends without it. `Second family: codex` adds a
  Codex judge and stops the loop when Codex is not installed. `/kit` shows the
  project's `High risk:` line. A new docs page states the swarm rules.
  Upgrade: run the installer again and start a new session (until then every
  loop is refused with `agents/kit-strong-judge.md is not installed`); a loop
  left open across the upgrade needs its judges asked again, since an answer
  from an old brief has no `win`, `risk` or `answers` and is no score.
- The `CLAUDE.md` template gains a "Plan, build, judge" section with the rules
  for every agent it starts: read a file whole once or search first, read
  nothing twice, keep output short, return a JSON form or at most 15 lines.
  The agent files and the ship skill's tester brief carry the same rules.
- A project sets its own terms in its `CLAUDE.md`: `Judge loop: off`,
  `Judge rounds: N`, `Judges: correctness, tests`. In the user-level
  `CLAUDE.md` such a line stays across a reinstall, under `## Local`.
- Work of several issues is built and judged as stacks of pull requests:
  `loop.py stacks` groups issues that touch the same files into ordered
  chains of at most five pull requests and about 2,500 changed lines, and
  `start build --stack` judges a chain in one loop once each of its pull
  requests is built and self-reviewed, each item naming its pull request.
  `loop.py wait` marks a loop whose judges cannot run yet.
  `Stacks: off` keeps one loop per pull request.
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
- `brief` refuses a round on unchanged work with one note per item that holds
  it, giving the `changes.md` row to write and the agent that writes it; a row
  marked with a round not counted yet does not count. `save` gives a 10 with
  a blocking item its own reason and hint.
- `save` refuses an item whose evidence names no place, neither a `file:line`
  nor a section of the plan or a criterion by its heading, number or quoted
  name (the bare words "this section" or "any criteria" name none), and says
  which form it expects.
- `start` does not ask `gh pr view` for the base in a repository without a
  remote, and a remote that `gh` does not know as GitHub reads as no pull
  request, without a note.
- The installer leaves the `judge-loop` tests in the repo, and `/kit` no
  longer expects them in `~/.claude/skills/judge-loop/`.
- A command whose new `state.json` would be too big to save puts back what it
  changed in the loop folder: the files it wrote or moved (such as a brief's
  judge files) and, for `start`, the earlier loop it moved aside. The refusal
  says how many files were put back, or which could not be; once the cause
  is fixed, the same command runs as if the first try had not happened.
- `start build` on the base branch also names the way to a plan loop
  (`loop.py start plan --name <issue>-<slug>`), which still starts there; with
  `--stack` it names the stack's top branch to switch to.
- Without a remote, `start build` and `skip` on the base branch also say to
  move the base branch back to the commit the work began on. `skip` above the
  exempt size has its own question for the user; a question needs no skip
  record. `leftovers --dir` writes the repository and home folders as `<repo>`
  and `~`, and its checklist names each item in code. A refused role or id of
  `settle` and `save` is shown cut, odd characters as `?`. Size limits are
  decimal, as their messages say (200 kB is 200,000 bytes).
- A full-panel loop runs the six roles in round 1 and three combined judges
  at high effort in the rounds after it (a full final round only with
  `start --full-final`, see below) (`correctness+tests`, `security+operations`, `user-experience+scope`). The
  state, `status` and `scorecard.md` name the panel of each round. Six roles a
  `Judges:` line chose keep their judges every round. A judge after a combined
  round starts from the results of the judges who judged its roles in that
  round.
- `loop.py start` reads a user-level `CLAUDE.md` that is a link, as the ship
  gates do, so its `Judge loop: off`, `Judge rounds` and `Judges` lines count;
  a link to a named pipe, a folder or nothing is named in one line and nothing
  hangs. The loop's own files are still not read through a link.
- The judge list closes after a round with no blocking item open. In a
  closed round a judge's brief lists its open items word for word and asks
  which are still open, for new blocking items only, and for later items,
  which go to `followups.md` in the loop folder without lowering the score. A
  judge whose list is empty keeps its 10; the loop ends `done` when every list
  is empty, and its hand-over names `followups.md`. `loop.py close --from
  <round>` closes the list of a loop already running. `Judge to 10:` and
  `Judge to the cap:` lines in the project's `CLAUDE.md` say which work runs
  past the round budget; `start` prints the scope.

- Every loop has a token budget in weighted tokens (5 x output + fresh
  input + 0.1 x cache read), 2.5M by default or set by a `Judge budget: N`
  line. `start` prints the estimated cost and cuts the round budget so the
  estimate fits; `status` shows the cost so far. A loop whose next round
  would pass the budget stops as `spent` and asks the user; `resume --tokens
  N` adds to it. `start` on work that already has a judge result asks first,
  and goes on with `--rejudge` and the decision a new result would change.

- Before round 1 the judge loop sweeps the work for slips: the new
  `kit-sweeper` agent, read-only and on the builder's model, lists contradictions, stale pointers, a word
  used two ways, gaps against the criteria and bugs in `sweep.md`, and the
  builder fixes the list (a commit or a reason per item) before any judge
  is briefed. A second sweep runs before the final round when the fixes
  since round 1 changed over 30% of the change. `start --no-sweep` skips
  it, `loop.py sweep save` and `sweep skip` drive it, and `status` shows it.

- Judges label every item `blocker`, `should` or `nit` and end with a
  verdict, `APPROVE` or `CHANGES`; a test request is a nit unless it names a
  realistic regression. A loop stops early after a round that leaves only
  nits, after two rounds in a row without a blocker or a should, when the
  fixes after a round changed only docs, comments or formatting, or when they
  added more than 400 lines (`Judge growth: N`). The round budget is 3, or 5
  with `start --high-risk`; rounds after round 1 run three combined judges
  (`start --full-final` brings back the full final round). `round` and
  `status` show the open items per label with each round's cost, also kept in
  `rounds.jsonl`. A `Judge rules off:` line turns rules off. The reviewer
  brief follows the `sol-loop` rules of t3dotgg/tstack (MIT).
- What a loop leaves open needs an issue number before it ends. `brief`
  exits 3 while an `owner:` row or a question in `questions.md` has neither a
  decision nor an issue; `settle` takes `--done` or `--issue N` and also
  records an owner row, a settled item or a later item; `leftovers --file`
  opens an issue with gh for each follow-up without one (labelled like the
  loop's issue, a question assigned to the owner) and records its number;
  `abandon` exits 3 while a follow-up has no issue; and the new `finish` ends a
  finished loop only once every follow-up has an issue and every branch of the
  loop is pushed with a pull request, then lists the issues for the closing
  report and the pull request. `finish` also checks each recorded issue number
  with gh. `start build --plan-loop` needs a plan loop `finish` has passed, and
  copies its `questions.md` and `settled.md`.
- An `Owner decides: <kinds>` line in a project's `CLAUDE.md` names the kinds
  of judge loop item that wait for the owner, such as `money`. The judges tag
  each item with one of them or `none`. A loop that ends with an open item of a
  named kind keeps its pull request open: the stop report and
  `finish` name the item and its kind, and the ship `judged` gate asks the
  user. Without such an item the open items become issues and it merges.
- Left-out work needs an issue too. A plan loop does not end done while an
  entry of the plan's `## Left out` section has no `(#N)`, nor a build loop
  while a `- followup:` row of its `changes.md` has none; `round` names each.
  The planner and builder prompts name both places, the scope judge scores
  `follow_ups` on filed work, and `status` lists a plan loop that was judged
  but has no build loop as `plan <name>: judged, not built`.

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

### Gardening

- `garden` skill (`/garden`): audits the project in the current directory and
  reports ranked findings, each with an id, its evidence, the change and a
  size, in four sections: Friction (median, longest and failed share of the
  last 20 finished CI runs on the default branch, read with `gh`; commands
  timed with `garden.py time`), Checks (lint, format, types, tests, CI, commit
  hooks and secret scan for Node, Python, .NET, Go and Rust, with the file that
  shows each), Pruning (Python tests that assert nothing, skipped tests, the
  dead-code tools found) and Guidance (`CLAUDE.md` and the findings of the last
  run that are still open). It asks before it changes anything and fixes each
  picked finding as its own issue and pull request through `ship`;
  `/garden report` stops after the report. The scan runs nothing from the
  project. `garden.py record` keeps the run in `docs/garden/`, which goes into
  `.git/info/exclude` and onto the never-stage list.
- `garden`: a project folder that cannot be listed is reported as "file list
  not available" instead of an empty project; an unexpected error is one line,
  `internal error (<class>, line <n>)`, for `scan`, `record` and `time` alike
  (`record` and `time` exit 70);
  the skill says what to do when the scan, `time` or `record` fails.
- `ship` gains a root cause step: a finding that comes from a pattern gets the
  rule, hook, check or test that would have stopped it.
- The session-start hook gives a one-line `/garden` reminder in a project whose
  last run is more than 30 days old, at most once in 7 days; `Garden reminder:
  off` in the project's `CLAUDE.md` or `PIPELINEKIT_GARDEN=0` turns it off.
- The `CLAUDE.md` template gains a "Gardening" section.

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

### Added

- The `CLAUDE.md` template tells Claude to archive finished side sessions it
  started. When you reopen the starting session, `session-check.py` reminds
  Claude to check for any left in the sidebar. See [Sessions](documentation/sessions.html).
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

- The installer names the backup of your own agent or `frontend-design` folder
  by an absolute path without a doubled slash, also for a relative
  `CLAUDE_HOME` or one that ends in `/`.
- docs-writer: the richness check counted inline script/style as prose words.
- docs-writer: before-after-slider dropped its placeholder children.
- docs-writer: widgets and template features (search from `file://`, the
  mobile ToC button, comparison tabs, terminal simulator) now work.
- `mobile` skill: an example path contained a personal home directory.
- CI's ruff step checked only some folders, so docs-writer's scripts failed
  lint unnoticed. It now runs `ruff check` and `ruff format --check` on the
  whole repo with a pinned ruff (0.17.7, as `CONTRIBUTING.md` says for local
  runs), and docs-writer passes both.
- The kit test for a warning after an update counted on gh being on PATH, so
  it failed in sessions without it (a sandboxed one, say). It now puts a gh
  stub on PATH itself.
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
  records (`--git-hooks` or `--no-git-hooks`), and a manifest without a
  `serena` field goes by whether serena is installed. `/kit update` runs the
  installer with the same options, so its `By hand:` line matches. An
  install that lost `installer_options.py` gets the command with the options
  named, to give as at install time.
- `/kit --quick` shows the Bash sandbox line too.
- `/kit` names `core.hooksPath` and the checkout once, as plain paths:
  lines the installer repairs point at the `Repair:` line, which is shown
  for them too, and `--json` no longer has `kit.checkout`. A hook command's
  file is read as a shell reads it and shown without quotes; the installer
  and the check for a kit hook wired twice read it the same way, so
  `bash-guard.py;echo x` is the kit hook to all three.
- The session-start line says its count comes from the quick check.
- `/kit` warns when the SessionStart entry of `session-check.py` has
  another type or timeout than the installer wrote, or when
  `disableAllHooks` is set.
- `/kit update`: whenever the checkout moved but the install did not
  finish, `apply` ends with a `Partly updated` line that names how the
  installer ended and what the self-check said, always below a `By hand:`
  line; when only the self-check did not run, the line says the installer
  finished and to run /kit. A `check.py` that does not load no longer leaves `plan` and `apply`
  silent: they name the error and give a `By hand:` line that pulls the
  branch and runs the installer, after switching a checkout that is on
  another branch back to it. Without `installer_options.py` the last line
  names the installer options to give. A `--to` value the kit cannot use is
  refused in one line that names the format, and `plan` gives up on a
  remote that does not answer within 15 seconds and says so.
- A reinstall keeps the lines of the user-level `CLAUDE.md` that neither
  the new template nor the one it replaces has (`Merges: ask first`, say)
  under a `## Local` heading at the end of the new file and names up to five
  of the lines it moved there, counting the rest; what is
  under `## Local` stays as it is. A kit line the user edited is kept the
  same way, next to the kit's wording back in its section. `/kit update` ends with a line that names
  every warning the installer printed.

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
