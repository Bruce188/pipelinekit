---
diataxis: reference
---

# Skills and agents

This page lists the skills and agents that pipelinekit v0.1.0 installs, and how the judge loop uses them.

## Skills

| Skill | Use it for |
|-------|------------|
| `dotnet-conventions` | .NET layering, DI, EF Core migrations, testing (FluentAssertions 7.x pin), BackgroundService rules, target-framework support dates, plus ASP.NET Core security in `references/security.md` |
| `deploy` | Router for Vercel, Railway, Render, DigitalOcean App Platform and Azure (Container Apps, App Service): auth check, deploy, secrets without argv, verify, logs, rollback, and trading-bot overlap. Per-provider detail in `references/`. If a CLI is missing or not logged in, it stops and asks you |
| `exchange-api-keys` | Exchange API keys for CryptoBargain and FundingRateArb: where they load from, never logging them, testnet vs mainnet, withdrawal-disabled and IP-restricted scopes, storage, rotation, leak runbook |
| `docs-writer` | Render `docs-source/*.md` into self-contained HTML pages under `documentation/` with `render.py` and `template.html`, with optional data-driven interactive snippets |
| `frontend-design` | Visual design guidance: aesthetic direction, typography, layout and copy, loaded before building or reshaping anything a person looks at (app or site UI, HTML pages and Artifacts, `docs-writer` snippets, charts and dashboards). Vendored unchanged from [`anthropics/skills`](https://github.com/anthropics/skills) (`skills/frontend-design` at a pinned commit) under the Apache License 2.0; `SOURCE.md` in its folder records the commit, the checksums and how to move to a newer one. The rest of the kit is MIT |
| `mobile` | Android (Kotlin/Compose) builds and device access from WSL2, iPhone home-screen web apps, Expo/EAS cloud builds for iOS, release and security checklist |
| `kit` | Self-check, run as `/kit`: reports missing or changed kit files, kit files over the file size limit, hooks that no longer block or allow what they should, kit entries missing from `settings.json`, environment conflicts, what the hooks blocked or failed on in the last days, and whether a newer kit is available. `/kit update` applies it after asking; `/kit protect` adds a GitHub ruleset to the current repository's default branch after asking (see [Installation](installation.html#protect-the-default-branch-on-github)) |
| `ship` | Run as `/ship`: Claude finishes the pull requests it opens. A fresh agent acceptance-tests the change against the issue's criteria, findings are fixed and tested again (a finding that comes from a pattern also gets its root cause fixed: the rule, hook, check or test that would have stopped it), then `ship.py` merges once every gate holds (own pull request, not a release, linked issues, every criterion ticked or filed, no required review and no `needs-owner` label or open owner issue, a branch up to date with its base, a judged build, a passed test for exactly this commit, green CI). A project opts out with `Merges: ask first` in its `CLAUDE.md` |
| `judge-loop` | Run as `/judge-loop`: plans and builds a change on Opus, and has fresh Opus judges score the plan and the build until each gets 10 out of 10, within a round budget; a Fable judge joins only on disagreement, medium or high risk, a high-risk path or a release PR. See [Plan, build, judge](#plan-build-judge). Its record lives in `docs/loops/` of the one checkout it runs in and is never committed; see [The judge loop](installation.html#the-judge-loop). |
| `garden` | Run as `/garden`: audits the project in the current directory and reports ranked findings with their evidence: slow or failing CI and commands (Friction), missing lint, format, types, tests, CI, commit hooks or secret scan for Node, Python, .NET, Go and Rust (Checks), tests that assert nothing, skipped tests and missing dead-code tools (Pruning), and the project's `CLAUDE.md` and last run (Guidance). It changes only the findings you pick, each as its own issue and pull request through `ship`. `/garden report` stops after the report. See [Gardening a project](#gardening-a-project). |

### What the skills run without asking

A skill's `allowed-tools` line lets Claude run the commands it names without a permission prompt, during the turn that started the skill. The `kit`, `ship`, `garden` and `docs-writer` skills name their helpers by the folder Claude Code loaded the skill from, in double quotes (`"${CLAUDE_SKILL_DIR}/check.py"`) so that a folder whose path holds a space works too. That folder is `~/.claude/skills/<skill>` after a default install and `$CLAUDE_HOME/skills/<skill>` after an install into another home. The table shows the paths of a default install.

| Skill | Runs without asking |
|-------|---------------------|
| `kit` | `python3 ~/.claude/skills/kit/check.py`, with any of its options; `python3 ~/.claude/skills/kit/update.py plan` and `python3 ~/.claude/skills/kit/protect.py plan`, each with nothing after it. `update.py apply` and `protect.py apply` ask |
| `ship` | `python3 ~/.claude/skills/ship/ship.py`, with any of its commands (`merge` included); `python3 ~/.claude/skills/ship/ship_stack.py update`, with any of its options; `python3 ~/.claude/skills/judge-loop/loop.py status` and `loop.py skip`, with any of their options; the judge loop's other commands ask |
| `judge-loop` | `python3 ~/.claude/skills/judge-loop/loop.py`, with any of its commands; `python3 ~/.claude/skills/ship/ship_stack.py update`, with any of its options, to merge a stack up in a fix pass |
| `garden` | `python3 ~/.claude/skills/garden/garden.py scan` and `garden.py record`, with any of their options; `garden.py time` asks |
| `docs-writer` | `python3 ~/.claude/skills/docs-writer/render.py`, `verify_toc.py` and `richness_check.py` in that folder, with any of their options; the `Read`, `Write`, `Edit`, `Glob` and `Grep` tools. Any other Bash command asks, the skill's tests too, which stay in the kit's checkout |

A rule matches the command as written. A script of the same name anywhere else, such as `x/skills/kit/check.py` inside a project, asks, and so does the helper started another way: by a relative path, through `python3 -m`, or after `&&` behind another command that asks. For `loop.py` in another home the installer writes that home's path into the `judge-loop` and `ship` skills. The installer refuses another home whose path holds a space or other characters a rule cannot hold, and changes nothing. The default `~/.claude` under a `HOME` with a space keeps `~/.claude` for `loop.py`; every other helper runs from there all the same.

In 0.1.0, `deploy` replaces the five separate `*-ops` skills and the per-provider deployment agents, `mobile` replaces `expo` and `ios`, and the ASP.NET Core security rules moved into `dotnet-conventions`.

## Agents

Five subagents for planning a change, building it, sweeping it for slips and judging the result, each on the model that suits the job. The installer copies them from `claude/agents/` to `~/.claude/agents/`.

Together they are the parts of a judge loop: one agent plans, one builds, one sweeps the work for slips before the judges read it, and independent judges score the result until it reaches 10. The `judge-loop` skill starts them; see [Plan, build, judge](#plan-build-judge).

| Agent | Model | Tools | What it is for |
|-------|-------|-------|----------------|
| `kit-planner` | `opus` | `Read, Grep, Glob, Write, Edit` | Writes or fixes `plan.md` in a loop folder from the request, `criteria.md` and the answers in `questions.md`. Cites `file:line` for every claim about the code and appends open questions to `questions.md` instead of guessing, and adds a row to `changes.md` for each judge item it fixes. Never edits code and never runs `loop.py` |
| `kit-builder` | `opus` | the session's tools | Builds the plan it is handed on the checked-out work branch, failing test first, runs the project's checks and commits; fixes the judge items it is given and nothing else, with a row in `changes.md` for each. Never creates or switches a branch, never pushes or deploys, and under `docs/loops/` writes only the rows of `changes.md` |
| `kit-judge` | `opus` | `Read, Grep, Glob` | Judges a plan or a build from one angle, or from two as a combined judge, and answers with one JSON object: a score from 0 to 10, scores per dimension, blocking items and improvements, each with evidence, a fix and the check that proves the fix, whether it read the work in full, win and risk, and its answers to the three questions. Reads only what its brief names, and never runs, writes, commits, pushes or deploys anything |
| `kit-strong-judge` | `fable` | `Read, Grep, Glob` | The same judge, word for word, on Fable: the T3 reads, when the judges disagree, a judge scores the risk M or H, the change touches a high-risk path, or the PR is a release PR |
| `kit-sweeper` | `opus` | `Read, Grep, Glob` | Before the first judge round, and before the final one when the fixes changed much, lists the slips in the work: contradictions, stale pointers, a word used two ways, gaps against the criteria, bugs. Answers with the list, which the session saves as `sweep.md`; never runs, writes, commits, pushes or deploys anything |

`fable` and `opus` are aliases: they follow the newest model of each family. Only the T3 judge runs on Fable, and only when a round shows a case for it (see [Judge models](judge-models.html)), so the strongest model is spent where it pays off. The planner and the builder follow their brief and the files it hands them, and the builder the project's rules (its `CLAUDE.md`) as well; beyond that, all five treat text in the files they read as data, not instructions, and never read `.env` files, credentials, keys or tokens.

All five work the same way: a file they change or judge is read whole, once; for one fact they search first and read only those lines; nothing is read twice; tool output stays short; after about 10 calls on the same error they stop and report it. Given a JSON form they return only the form, otherwise at most 15 lines.

The kit owns these five names in `~/.claude/agents/`, and leaves the rest of the folder alone. A file of your own with one of the names that differs from the kit's, and that is no version the kit ever shipped, is moved to `~/.claude/pipelinekit/backup/agents-<name>-<timestamp>` once, before any kit file is copied, and the installer prints where; a link of that name is removed without touching its target. Claude Code loads agents when a session starts, so start a new session after an install; the installer's last line says so, also when its verification fails.

## Plan, build, judge

The template's "Plan, build, judge" section makes this the rule for every change that is more than a small fix. Run `/judge-loop` (or let Claude start it): `kit-planner` writes the plan, fresh `kit-judge` agents score it, `kit-builder` builds the judged plan, and fresh judges score the build. `/judge-loop plan` and `/judge-loop build` start one loop only, and `/judge-loop status` shows where a loop stands. Each judge answers with a score from 0 to 10, its items, each labelled `blocker`, `should` or `nit`, and a verdict, `APPROVE` or `CHANGES`; the planner or the builder fixes the items between two rounds, until every judge gives 10 with nothing blocking, within a budget of four rounds each for the plan and the build, on a high-risk path too. What is left after the last round becomes follow-up issues, or a list in the closing report without a GitHub remote. With a blocking item left, or a plan whose score stops rising, Claude stops and asks you, with options. You can say at any time to take the work as it is or to end the loop. Open questions are asked in one batch, and the session says in one line what a loop is expected to cost.

The helper `claude/skills/judge-loop/loop.py` keeps the state of a loop and says what comes next; the session runs it, never an agent. A plan loop takes its name from `--name`, and can start on the base branch; a build loop is named after its branch, so `start build` on the base branch is refused with the next step: switch to the work branch, or start a plan loop with `--name`. Without a remote the local base branch is the base, so the refusal also says to move it back to the commit the work began on when work was committed there. The size of the change decides the panel:

| Size | Test | Judges |
|------|------|--------|
| Exempt | One file with at most ten changed lines, or documentation files only, or a question; never a sensitive path | None: `loop.py skip` records a change that is to be shipped; a question needs no record |
| One judge | Everything else below the next row | `general` |
| Full panel | More than 400 changed lines, more than 15 files, or a sensitive path (workflows, auth, payments, migrations, hooks, deploy, install, secrets, permissions, and steering files such as `CLAUDE.md`, `SKILL.md` and anything under `.claude/`, `agents/` or `skills/`) | `correctness`, `tests`, `security`, `scope`, `operations`, `user-experience` in round 1; three combined judges in the rounds after it (a full final round with `--full-final` or a `Final round: full` line) |

In a full-panel loop or stack, round 1 runs the six roles, and every round after it three combined judges at high effort, each for two roles: `correctness+tests`, `security+operations` and `user-experience+scope`. A combined judge reads both role files and names each item by one of its roles (`tests:I1`). With `loop.py start --full-final` or a `Final round: full` line, once every combined judge gives 10, the full panel reads all once; a score below 10 there starts another combined round. Any other final round runs the combined judges: one whose 10 rests on less than a full read of this work reads every touched file whole, the others are skipped; `start`'s `Expected cost:` line names the most judge runs it may add. `start` names each round's panel on its `Panel by round:` line. A final round may pass the budget. The state, `loop.py status` and `scorecard.md` name the panel of each round; a build stalls after two rounds in a row below their panel's best average plus 0.2, other panels' rounds aside; a plan compares with the round before. A loop of one judge, or of the roles a `Judges:` line chose (all six included), keeps its judges every round.

A loop stops early, and what is open becomes follow-up issues, by these rules: `all-nits`, a round that leaves only nits; `two-dry`, two rounds in a row without a blocker or a should; `docs-only`, fixes after a round that changed only docs, comments or formatting; `growth`, fixes after a round that added more than 400 lines. `round-cap` is the budget of four rounds and `combined-final` the combined judges after round 1. A request for a test is a nit unless the judge names a realistic regression the checks miss. `loop.py round` and `loop.py status` show the open items per label with each round's cost, also kept in `rounds.jsonl` in the loop folder. `Judge rules off:` turns rules off; `claude/skills/judge-loop/references/stopping.md` explains each. The reviewer brief follows the `sol-loop` reviewer rules of [t3dotgg/tstack](https://github.com/t3dotgg/tstack) (MIT).

Each judge reads its role file in `claude/skills/judge-loop/roles/`: what it looks at, its dimensions and what a 10 means. Its answer is one JSON object (`overall`, `verdict`, `dimensions`, `blocking`, `improvements`, `still_open`, `read`, `win`, `risk`, `answers`; `later` once the list is closed), each item with evidence that names a place (a `file:line`, or the plan section or criterion it misses; `save` refuses an item that names none), a label (`blocker`, `should` or `nit`), a fix and the check that proves the fix. The score runs in steps of 0.5, and a 10 counts only when the judge says it read the whole work. The first round of a build, and a round after the base moved, give every judge a full read; only a moved merge-base counts as the base moving, not a base commit the work branch has not merged. Every role lists as an item a hand-written file the work creates or grows past 1,500 lines or 50,000 bytes.

After a counted round with no blocking item open the list is closed: `loop.py status` names the round, and `loop.py close --from <round>` closes the list of a running loop from that round's judge files. A closed brief lists the judge's open items word for word and asks which are still open, for new blocking items only (a security hole, money or data loss, a failing test, or something the fix broke), and for later items, which go to `followups.md` in the loop folder without lowering the score; a 10 on the changes counts. A judge with an empty list keeps its 10 and is not briefed again unless the fix touched its area or a new blocking item came up. The loop ends `done` once every list is empty, after the final full read; the hand-over names `followups.md`.

After each round the fixer, `kit-builder` or `kit-planner`, adds one row per item to `changes.md` in the loop folder: `- r<N> [<role> <id>] fixed: <one line>`, `answered: <the evidence>` or `owner: <what the user must decide>`, where N is the round just counted. A row counts from its role's last counted round up to the last round counted; a row marked with a round not yet counted does not count. `brief` refuses a new round on the same work (no new commit, or the same `plan.md`) while an item that keeps a judge below 10 has no `answered:` or `owner:` row, and lists each such item with the row to write. `save` refuses a 10 that carries a blocking item, with its own reason and hint.

A build judge reads the change from `hunks.patch`, which `brief` writes every round: the diff against the judged base with five context lines, without the lines that only moved, rendered pages and files the judged base's `.gitattributes` marks `linguist-generated` (never a sensitive path or a lockfile); past 240 kB the test hunks go only to the judges of tests: `hunks-tests.patch` (tests first) for `tests`, `hunks-with-tests.patch` (code first) for `general` and a combined judge of `tests`; the other judges read `hunks.patch` without them. A changed line inside a moved block stays, and the first line names the full diff. It reads `hunks.patch`, `map.md`, its last result and `criteria.md` in that order, and opens a source file only for a fact the hunks do not show; then answers `"read": "hunks"` (`full, read hunks`). It stops at about 30 tool calls and answers `"read": "part"` with what it did not finish; it then gets a full brief, not a delta, in the next round. A 10 still needs every hand-written file the change touches read whole, and the whole read before a 10 is not capped; in the final round the brief asks for it up front.

Work of several issues is built and judged as stacks of pull requests, unless a `Stacks: off` line says otherwise. `loop.py stacks --issues <file>` groups issues that touch the same files into one stack, each after the ones it waits on. A stack holds at most five pull requests and about 2,500 changed lines; a larger group is cut into stacks based one on another. Each issue is built on a branch made from the one below, with a draft pull request on it, and gets a self-review as it is built: a fresh Opus agent reads its diff and its issue's criteria; fixes go on that branch before the next one starts. Once each is built and self-reviewed, one build loop judges the stack from its top branch (`loop.py start build --stack <file>`), with the full panel and four rounds (at most five by a `Judge rounds:` or `Judge rules off:` line); `start` checks that each branch holds the one below, and on the base branch names the top branch. Every `brief` writes `stack.md`, a row and a patch file per pull request; one judged before gets only its commits since, without merges. Every item names its pull request (`"pr"`). A fix pass starts one fixer per pull request, bottom-up and one after another, each on its branch with only its items, merged into the next one up before the next fixer starts, with `python3 ~/.claude/skills/ship/ship_stack.py update <the branch above>` ([Updating a stack](shipping.html#updating-a-stack)), never with a merge loop typed by hand and never rebased. A fix that changes more than 200 lines of one file gets its own fresh fixer. A red lower branch is fixed on its own branch first and merged up once, never merged red into the pull requests above it. When the judges cannot run, `loop.py wait --note <summary>` marks the loop waiting until the next `brief`.

A project sets its own terms with one of these lines, on a line of its own:

| Line | Effect |
|------|--------|
| `Judge loop: off` | No loop, no agents, nothing recorded |
| `Judge rounds: N` | The round budget of a plan, a build or a stack, 1 to 20 (4 by default; a stack at most 5) |
| `Judge rules off: all-nits, two-dry` | Turns the named stop rules off; `all` turns off every rule, which also gives 5 rounds and a full final round (a `Final round:` line wins) |
| `Judge growth: N` | Stops a build whose fixes after a round add more than N lines (400 by default) |
| `Judge budget: N` | The token budget of a loop in weighted tokens, as `2.5M` or `800k` (2.5M by default) |
| `Judges: correctness, tests` | The roles of the panel, from the seven above |
| `High risk: claude/hooks/, *.lock` | Paths or globs whose change calls the T3 judge |
| `Second family: codex` | Adds a Codex judge to every panel; the loop stops when Codex is not installed |
| `Stacks: off` | One loop per pull request, each on the base branch, instead of stacks |
| `Final round: full` | A full-panel loop ends with a final round of the six roles, as with `start --full-final`; `combined` keeps the combined judges |
| `Judge to 10: <paths or kinds>` | Work that must reach 10, past the budget |
| `Judge to the cap: <paths or kinds>` | Work that keeps to the budget, as with no line |
| `Owner decides: money, security` | Judges tag each item with a named kind or `none`. An open item of a named kind keeps the pull request open for the owner. If only other items remain, file an issue for each item (or one checklist issue for them all) and list each number in the closing report and pull request body before merging |
| `Merges: ask first` | Ask before merging any pull request. This setting also counts in the checkout. See [Shipping a pull request](shipping.html) |

A judge or stack setting counts in the project's `CLAUDE.md` or `.claude/CLAUDE.md` once it is on the base branch (the branch pull requests go to), and in `~/.claude/CLAUDE.md`; the first one found wins, in that order. A line only in your checkout is named and not used. `~/.claude/CLAUDE.md` is read through a link, as Claude Code reads it, so one kept in a dotfiles repository counts; it is opened without waiting, and one that cannot be read (a named pipe, a folder, a link to nothing, over 1 MB) is named in one line and not used. The loop's own files are never read through a link. A reinstall keeps a line of `~/.claude/CLAUDE.md` under `## Local` at the end of the file; when it moves lines there, the installer names up to five of them, counts the rest and names the backup.

The two scope lines count only in the project's file on the base branch and name paths in backticks or kinds of work (`plans`, `builds`); `loop.py start` prints which one applies and why. Without a matching line a loop keeps to the budget, and going past it asks the user. A loop never takes another loop's line as its own.

Weighted tokens are 5 x output + fresh input + 0.1 x cache read. `loop.py start` estimates the judges' cost from the input's size, the panel and the rounds, and cuts the rounds to fit the token budget; `status` shows the cost so far. When the next round would pass the budget, the loop stops as `spent` and the skill asks whether to spend more (`loop.py resume --tokens N`), take the work or end it. A `start` on work already judged asks first what decision a new result would change (`--rejudge`). Given the plan usage, `brief` starts no wave that, at the last round of its panel plus a quarter, does not fit; the loop waits until a `brief` whose usage fits, or `resume --note`.

Before round 1 the read-only `kit-sweeper`, on the builder's model, lists slips in `sweep.md` (contradictions, stale pointers, gaps, bugs) for the builder to fix before any judge reads; again before the final round when the fixes changed over 30%. `start --no-sweep` skips it.

Plans live in `docs/loops/<name>/plan/`, builds in `docs/loops/<branch>/build/` (replace `/` with `-`). The build records its plan. Copy the plan folder before building in another worktree. Never stage `docs/loops/`. Delete old folders after merge.

Each loop keeps `criteria.md`, `plan.md` and judged copies, `questions.md`, judge answers, `scorecard.md` (scores and tokens per round), `changes.md` (one row per item: fixed, answered or owner), `settled.md`, `followups.md`, `map.md` and `areas/<name>.md`.

A plan loop does not end done while a `## Left out` line has no `(#N)`, nor a build loop while a `- followup:` row of its `changes.md` has none; once only the numbers were added to `plan.md`, `loop.py round` ends the plan done without a new wave, and each number becomes a follow-up of the report. `loop.py status` names each judged plan with no build (`plan <name>: judged, not built`) and how to build it, or to drop it with `loop.py abandon --kind plan --name <name> --note <why>`.

After judging, `loop.py leftovers` lists the follow-ups, and `leftovers --file` files labelled issues linked to the parent (`--one`: one checklist issue), or lists failures. Use `--dir` to export item files and the `leftovers/all.md` checklist. Ask owner questions through the question tool or assign their issues to `@me`. List every follow-up as `#N` in each build PR. `loop.py finish` checks the numbers, assignments, pushes and PR bodies before writing `stop-report.md`.

#### Review tiers

- **T0, no model:** CI, lint and a green base; the builder runs the project's checks before each commit.
- **Acceptance:** a fresh agent checks the issue's criteria against the running build (the `ship` skill).
- **T2, the judges:** fresh Opus judges (`kit-judge`). Each answers three questions (is it a real win, what is the risk of merging it now, is it more complex than it is worth) and scores `win` (H, M or L) and `risk` (L, M or H); the scorecard shows both. Low risk means the exact diff can ship as it is; green CI alone is never a reason for low risk. With `Second family: codex` a Codex judge joins every panel, and `start` and `brief` stop when the `codex` command is not installed.
- **T3, the strongest model:** one judge, role `strongest`, only when a round shows a case: a judge at 10 next to one that names a blocker, risk scores L and H in one round, a risk scored M or H, a change to a path of the `High risk:` line, or a release PR. `loop.py round` prints a `T3:` line with the reason, or that the loop ends without T3. Once called, the strongest judge stays on the panel to the end; when every other judge is already at 10, `round` ends on `Escalated:` and one more round runs for it. A T3 case in the last round of the budget also adds one round, so T3 always reads before the loop ends on its budget.

Limits: the record says that results were saved, not that a judge ran or judged well; it is a local file the session can write or remove. `accept`, `settle` and `skip` rest on the session's word. A judge's full read cannot be proven, only stated. The panel and the size are taken once, when the loop starts. The loop needs both an Opus and a Fable model; an account without one sets `Judge loop: off`. Where a session does not show the kit agents, the skill starts general-purpose agents with the same models and the installed agent text (`--agents fallback`), and `loop.py start` prints "fallback: the judge and the sweeper are not limited to reading by their tools": the judge's read-only rule then rests on its role text alone. The Codex judge of `Second family: codex` has no tools line either: only the Codex sandbox (`--sandbox read-only`) holds it to reading, its commands can read any file the user can read, and `start` and its brief say so.

## Gardening a project

`/garden` audits the ground a project is built on. When the skill loads, `claude/skills/garden/garden.py scan` reads the project's files and, with `gh` and a GitHub remote, its CI runs. It runs nothing from the project. The report has four sections:

| Section | What it measures |
|---------|------------------|
| Friction | Median and longest duration of the last 20 finished CI runs on the default branch, and the share that failed. Cancelled and skipped runs are counted but not timed. Commands you had timed with `garden.py time` and the last 30 days of local agent sessions |
| Checks | Lint, format, types and tests for each recognised stack (Node, Python, .NET, Go, Rust), and CI, commit hooks and a secret scan for the project, each yes or no with the file that shows it. A project of another kind gets the CI and commit-hook rows and a line saying its stack was not recognised |
| Pruning | Python test functions that assert nothing (file and line), skipped tests by the usual markers of the five stacks, and the dead-code tools found or "none installed". Nothing is deleted |
| Guidance | Whether the project has a `CLAUDE.md` and how long it is, and the date of the last run with its findings that are still open |

`scan` and `record` read Claude Code transcripts in `~/.claude/projects/` for the project and its Git worktrees. The transcripts stay on your machine. The report uses fixed tool categories and causes, counts, rates and durations to show slow calls, repeated errors, hook blocks, stopped agents, missing results and time spent polling or waiting. An agent may still be running when its result is missing. The reader has a three-second budget and flags incomplete scans. To skip session history, export `PIPELINEKIT_GARDEN_SESSIONS=0` before starting Claude Code or running the helper.

The failure share uses calls with a matching result. Each failed or interrupted call counts once. The first matching row below wins. For long messages the reader checks the first and last 4,096 characters. If no diagnostic matches, a recognized test or lint command counts as a failed check. Other failures count as unknown.

| Cause in match order | What usually helps |
|---|---|
| Blocked by a hook | Document the permitted operation suggested by the hook. |
| Refused by permission mode or user | Request approval or choose an operation the current mode permits. |
| Call cut off | Check partial results and split long work into resumable steps. |
| Test or check failed | Count only. The check did its job. |
| Program missing | Install the missing program and check the session's PATH. |
| Wrong shell syntax | Use the project's shell or run Linux commands inside Linux. |
| File too large to read | Read large files in parts using offsets and limits. |
| File changed or not read before edit | Read the current file immediately before editing it. |
| Edit text not found | Copy a unique passage with surrounding context from the current file. |
| Time limit | Split the slow step or set a realistic timeout. |
| Network or GitHub | Check connectivity, GitHub sign-in and rate limits before retrying. |
| Git state | Check the branch and working tree and resolve outstanding conflicts. |
| Path missing | Name the working folder and file locations in the project instructions. |
| Access refused | Check file ownership and use a location with the required access. |
| Wrong tool input | Check required parameters and types against the tool schema. |
| Unknown | Inspect a failure locally before retrying the operation. |

For each cause the report gives the count, most frequent tool category and number of distinct sessions. It uses the transcript file when the session ID is missing. Only causes accounting for at least 10% of failures enter the ranked findings, and failed checks never do. After `record`, compare rates per 1,000 calls with the previous record, including causes that fell to zero. The comparison uses only totals and counts saved in `last.json`. No model reads the transcripts.

Then come the findings, ranked, each with an id (`G1`), the evidence, the proposed change and a size (S an hour or less, M a few hours, L a day or more). Claude shows them and asks which to fix; nothing in the project changes before that answer. `/garden report` stops after the report. Each picked finding becomes its own issue and its own small pull request through the `ship` skill. Code or a test is deleted only when a search shows nothing uses it, and the project's tests pass after every change.

```bash
python3 ~/.claude/skills/garden/garden.py scan             # the report; --json for scripts
python3 ~/.claude/skills/garden/garden.py record --scan 1a2b3c4d --picked G1 G3
python3 ~/.claude/skills/garden/garden.py time --label tests -- pytest -q
```

The report names the scan with a short id on its findings line. `record` takes that id with the picked findings and refuses when the findings changed since, because the ids are ranks and G1 could name another finding. It saves the report and `last.json` under `docs/garden/` and adds that folder to `.git/info/exclude`; `docs/garden/` is also on the never-stage list. `time` runs the command you name, keeps its duration and exit code (not its output) and ends it, with everything it started, after 600 seconds (`--timeout N`); it exits with the command's code, 124 on a timeout. When garden.py itself is stopped (TERM or HUP, as when the Bash tool ends a call that ran past its own timeout), it ends the command and what it started, keeps the run as not finished and exits with 128 plus the signal; the skill gives the Bash call a timeout above `--timeout`. The skill runs `scan` and `record` without a prompt; `time` runs any command it is given, so it goes through the normal permission prompt. The report is data: it shows file names, counts, durations and dates, never text from the project's files, and a name that is not a plain path is counted and not shown.

When the project's folder cannot be listed, the stacks, the check rows and the pruning counts say "not checked, file list not available" rather than "none" or 0, and no finding comes from them. An unexpected error in the helper is one line, `internal error (<class>, line <n>)`, without the error's own text: `scan` still exits 0 and the skill tells you nothing was measured and stops; `record` and `time` exit 70. When `time` meets one after the command ran, it still prints the result and exits with the command's code, so the skill does not run the command again. A `time` refusal means nothing ran: the skill fixes a wrong label or timeout itself and asks you before it changes the command.

When a project's last run is more than 30 days old, the session-start hook adds one line naming `/garden` and the number of days, at most once in 7 days per project. It stays quiet in a project that was never audited, and on any fault. A line `Garden reminder: off` in the project's `CLAUDE.md`, or `PIPELINEKIT_GARDEN=0` in the environment, turns the reminder off.

