# pipelinekit

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![CI](https://github.com/Bruce188/pipelinekit/actions/workflows/ci.yml/badge.svg)](https://github.com/Bruce188/pipelinekit/actions/workflows/ci.yml)

A small Claude Code config kit. It contains guard hooks, permission rules,
global git hooks, a few skills, five agents, a short `CLAUDE.md` template, and
an installer that copies them into `~/.claude` while leaving everything else in that
directory alone.

Up to 0.0.1, pipelinekit was a full multi-agent pipeline kit with its own
orchestrator, review panel, persona agents and memory stack. Current Claude
Code covers most of that natively, so v0.1.0 drops those parts and keeps only
what Claude Code does not ship. See [What was removed](#what-was-removed) and
the [CHANGELOG](CHANGELOG.md).

One thing it adds is the judge loop: a change that is more than a small fix is
planned and built on Opus (`kit-planner`, `kit-builder`) and scored by
fresh Opus judges (`kit-judge`) until it reaches 10 out of 10. The strongest
model, Fable (`kit-strong-judge`), judges only when the judges disagree, the
risk is medium or high, the change touches a high-risk path, or it is a
release PR. The
`judge-loop` skill runs it, and the "Plan, build, judge" section of the
`CLAUDE.md` template makes it the rule. See [Plan, build, judge](#plan-build-judge).

> **Status:** the hooks and skills are still being reviewed, so details may
> change in later releases. The hooks are guardrails that catch common
> mistakes. They are not a security boundary.

## What you get

### Guard hooks and permissions

The installer merges `claude/config/settings.template.json` into `~/.claude/settings.json`.

| Piece | Where | What it does |
|------|-------|--------------|
| `permissions.deny` | settings | Claude can't read or edit `.env*` (not `.env.example`), keys, `~/.ssh`, `~/.aws`, `~/.kube/config`, `~/.config/gh/hosts.yml`, credentials files. serena's `serena_repl` tool (`mcp__serena__serena_repl`), which runs arbitrary Python, is denied too. Holds in bypass mode |
| `permissions.ask` | settings | Prompts before editing Claude settings/hooks or `~/.gitconfig`, and before `reset --hard`, `clean -f`, force push, `branch -D`, `checkout/restore .`, `gh pr merge --admin`. Prompts in bypass mode too |
| `bash-guard.py` | PreToolUse `Bash` (`if`: git, docker, podman, curl, wget, psql, mysql, mariadb, sqlite3, sleep, while, until, for) | Blocks pushes to other remotes or main, remote changes, global git config writes, hook bypasses (`--no-verify`, `core.hooksPath`), staging `config/never-stage.txt` paths or bulk staging, sensitive docker mounts, and `curl \| sh`. Asks before `docker --privileged` and DROP/TRUNCATE. Warns on waiting loops (sleep and polling loops) |
| `block-bare-repo-markers.py` | PreToolUse `Edit`/`Write` | Blocks assembling a bare git repo (HEAD + config/objects/refs) in the working directory or one level down |
| `post-edit-format.sh` | PostToolUse `Edit`/`Write` | Runs the project's own prettier on ts/js/json/yaml |
| `fresh-session.py` | Stop | When a turn ends with the context over 100k tokens and nothing running in the background (a background command or agent): one line with the tokens each call re-sends, where a fresh session from a hand-off note would start and what that saves over the next 100 calls (with the share of the weekly limit when `PIPELINEKIT_WEEKLY_TOKENS` gives it). The first time in a session, and after a compaction, Claude asks whether to move; only on a yes does it write the note in `docs/loops/` and start the new session: a session tool when there is one, else a task chip, else the note's path and a command. At most once per prompt, and again only after the context changed by 25k tokens; always on. When a session restarts from a compaction above 75% of the size it compacted at, or compacts twice within 30 minutes, one line gives both sizes and says that a fresh session would have more room, also while background work runs; Claude then asks once in that session, and neither rule asks again after it. |
| `session-check.py` | SessionStart `startup`, `resume` | On startup, runs the quick self-check. A healthy install stays silent. Problems get one line naming `/kit`. In a project whose last `/garden` run is more than 30 days old, a one-line reminder, at most once in 7 days (`Garden reminder: off` in the project's `CLAUDE.md` or `PIPELINEKIT_GARDEN=0` turns it off). When something waits in the checkout, one more line counts it: judge loops that stopped for you, loops on hold (waiting for their judges or a usage reset), items waiting for your answer and branches whose last ship round failed (`openwork.py`); a count that runs out of time says what it found so far; `PIPELINEKIT_OPEN_WORK=0` turns that line off. On resume, sends Claude a reminder about finished [side sessions](documentation/sessions.html). Never blocks. `PIPELINEKIT_SESSION_CHECK=0` switches it all off |

### Git hooks

`claude/git-hooks/` is installed to `~/.claude/git-hooks` and, if you agree, set as the global `core.hooksPath`. Each hook runs the repository's own `.git/hooks/<name>` or `.githooks/<name>` afterwards.

| Hook | What it does |
|------|--------------|
| `commit-msg` | Conventional commits (`feat fix refactor docs test chore perf style build ci revert`, scopes, `!`). Rejects wip (outside `.claude/worktrees/`), AI attribution and emoji. Lets `Merge`, `Revert "`, `fixup!`/`squash!`/`amend!` through |
| `pre-commit` | `gitleaks` scan of staged changes. Warns and allows if gitleaks is missing. `PIPELINEKIT_ALLOW_SECRET=1` skips one commit. Refuses a commit that adds a hand-written file over 1,500 lines or 50,000 bytes or takes one past that; a file already over only warns. A project exempts paths in `.file-size-exempt`; see [File size limit](documentation/file-size.html) |
| `pre-merge-commit` | Run by `git merge` before it records a merge it made without conflicts: the same file size limit as `pre-commit` |
| `pre-push` | Refuses pushes to `main`/`master`. `ALLOW_MAIN_PUSH=1` overrides (humans only; bash-guard refuses it for Claude). On a GitHub remote, also refuses a push whose new tip holds the head of an open pull request into the pushed branch, which GitHub would close as merged; skipped, and says so, when `gh` is missing or fails, or the remote is an ssh alias that does not resolve to GitHub. `ALLOW_PR_MERGE_PUSH=1` overrides (humans only; bash-guard refuses it for Claude) |

A repo with its own local `core.hooksPath` (husky, pre-commit framework, or a manual setting) bypasses these. Run `git config --show-origin core.hooksPath` inside it to check.

Every refusal names its rule in square brackets, for example `[git.no-verify]`,
and is recorded without the command text in
`~/.local/state/pipelinekit/events.jsonl`. `/kit` lists what the hooks blocked,
asked about or failed on in the last days. `PIPELINEKIT_LOG=0` switches the log
off. Every rule id is in
[Hooks and rule ids](documentation/hooks.html#rule-ids-and-the-event-log).

### Skills

| Skill | Use it for |
|-------|------------|
| `dotnet-conventions` | .NET layering, DI, EF Core migrations, testing (FluentAssertions 7.x pin), BackgroundService rules, target-framework support dates, plus ASP.NET Core security in `references/security.md` |
| `deploy` | Router for Vercel, Railway, Render, DigitalOcean App Platform and Azure (Container Apps, App Service): auth check, deploy, secrets without argv, verify, logs, rollback, and trading-bot overlap. Per-provider detail in `references/` |
| `exchange-api-keys` | Exchange API keys for CryptoBargain and FundingRateArb: where they load from, never logging them, testnet vs mainnet, withdrawal-disabled and IP-restricted scopes, storage, rotation, leak runbook |
| `docs-writer` | Render `docs-source/*.md` into self-contained HTML pages under `documentation/`, with optional data-driven interactive snippets |
| `frontend-design` | Visual design guidance, loaded before building or reshaping anything a person looks at: app or site UI, HTML pages and Artifacts, `docs-writer` snippets, charts and dashboards. From [`anthropics/skills`](https://github.com/anthropics/skills), unchanged, under Apache-2.0 (see its `SOURCE.md`) |
| `mobile` | Android (Kotlin/Compose) builds and device access from WSL2, iPhone home-screen web apps, Expo/EAS cloud builds for iOS, release and security checklist |
| `kit` | Self-check, run as `/kit`: reports missing or changed kit files, kit files over the file size limit, hooks that no longer block or allow what they should, kit entries missing from `settings.json`, environment conflicts, what the hooks blocked or failed on in the last days, and whether a newer kit is available. `/kit update` applies it after asking |
| `ship` | Run as `/ship`: Claude finishes the pull requests it opens. A fresh agent acceptance-tests the change against the issue's criteria, findings are fixed and tested again (a finding that comes from a pattern also gets its root cause fixed: the rule, hook, check or test that would have stopped it), then `ship.py` merges once every gate holds (own pull request, not a release, linked issues, no required review, a branch up to date with its base, a judged build, a passed test for exactly this commit, green CI). A project opts out with `Merges: ask first` in its `CLAUDE.md` |
| `judge-loop` | Run as `/judge-loop`: plans and builds a change on Opus, and has fresh Opus judges score the plan and the build until each gets 10 out of 10, within a round budget; a Fable judge joins only on disagreement, medium or high risk, a high-risk path or a release PR. `loop.py` keeps the state under `docs/loops/` (local, on the never-stage list) and says what comes next |
| `garden` | Run as `/garden`: audits the project in the current directory and reports ranked findings with their evidence: slow or failing CI and commands (Friction), missing lint, format, types, tests, CI, commit hooks or secret scan for Node, Python, .NET, Go and Rust (Checks), tests that assert nothing, skipped tests and missing dead-code tools (Pruning), and the project's `CLAUDE.md` and last run (Guidance). It changes only the findings you pick, each as its own issue and pull request through `ship`. `/garden report` stops after the report. `garden.py` keeps its record in `docs/garden/` (local, on the never-stage list) |

### CLAUDE.md template

`claude/CLAUDE.md.template` is 108 lines long. It covers your identity,
git rules (conventional commits, no AI attribution, never-stage list, no
direct pushes to `main`), the `docs/` and `documentation/` split, base-branch
detection, serena vs Grep, the file size limit, a new session from a handoff
file per job (`docs/loops/handoff-<name>.md`) after each loop, stack or phase,
what a compaction summary keeps,
a design rule (load `frontend-design` before visual work; a project's own
design system and the host's rules for the output come first; skip it for
small fixes inside an existing design), the plan, build,
judge rule and how the agents it starts read files and answer, GitHub issue/PR
habits with `gh` (a branch up to date with its base before the PR; Claude tests and merges the pull requests it opens; releases
stay yours), archiving finished side sessions, gardening (friction gets a fix,
a pattern is fixed at its cause, `/garden` reports first), and the deploy CLIs.
The installer renders it to `~/.claude/CLAUDE.md`.

### Plan, build, judge

The template's "Plan, build, judge" section makes the judge loop the rule for
every change that is more than a small fix (no sensitive path, and one file
with at most ten changed lines, documentation only, or a question). A project
sets its own terms with one of these lines, on a line of its own, in its `CLAUDE.md`:

| Line | Effect |
|------|--------|
| `Judge loop: off` | No loop for this project |
| `Judge rounds: N` | The round budget of a plan, a build or a stack (4 by default; a stack at most 5) |
| `Judge rules off: all-nits, two-dry` | Turns stop rules off; `all` turns off every rule, which also gives 5 rounds and a full final round (a `Final round:` line wins) |
| `Judge growth: N` | Stops a build whose fixes after a round add more than N lines (400 by default) |
| `Judge budget: N` | The token budget of a loop in weighted tokens (2.5M by default) |
| `Judges: correctness, tests` | The judges of the panel |
| `High risk: claude/hooks/, *.lock` | Paths or globs whose change calls the Fable judge |
| `Second family: codex` | Adds a Codex judge to every panel; the loop stops when Codex is not installed |
| `Stacks: off` | One loop per pull request instead of stacks of pull requests |
| `Final round: full` | A full-panel loop ends with a final round of the six roles, as with `start --full-final`; `combined` keeps the combined judges |
| `Judge to 10: <paths or kinds>` | Work that must reach 10, past the round budget |
| `Judge to the cap: <paths or kinds>` | Work that follows the round budget (the default) |
| `Owner decides: money` | An open money item keeps the pull request open for the owner. If only other items remain, list their follow-up issues in the closing report and pull request body before merging |
| `Merges: ask first` | Ask before merging any pull request. This setting also counts in the checkout |

Judge and stack settings count on the branch pull requests go to. The same
lines in `~/.claude/CLAUDE.md` count too, for every project; a reinstall keeps
them under `## Local` at the end of that file. The loop needs both an Opus and
a Fable model; an account without one sets `Judge loop: off`. See
[Skills and agents](documentation/skills.html#plan-build-judge).

Judges label each item `blocker`, `should` or `nit` and end with a verdict,
`APPROVE` or `CHANGES`. A loop stops early once a round leaves only nits, after
two rounds in a row without a blocker or a should, when the fixes after a round
changed only docs, comments or formatting, or when they added more than 400
lines; what is open becomes follow-up issues. The rules, and how to turn each
off, are in `claude/skills/judge-loop/references/stopping.md`. The reviewer
brief follows the `sol-loop` reviewer rules of
[t3dotgg/tstack](https://github.com/t3dotgg/tstack) (MIT).

`ship.py` merges a pull request only once its `judged` gate holds: the
branch's build loop ended in 10, a used budget or your accept, or
`loop.py skip --reason` recorded that there was nothing to judge. After an
update to this version, an open branch without a record shows
`judged FAIL no judge record ...`; Claude asks you, then records work built
before the update with
`loop.py skip --reason "built before the judge loop" --user-ok`.

### Agents

The installer puts five agents into `~/.claude/agents/`, and the `judge-loop`
skill starts them:

| Agent | Model | What it does |
|-------|-------|--------------|
| `kit-planner` | Opus | Writes the plan of a change and fixes the judges' items in it; it reads and writes files and runs nothing |
| `kit-builder` | Opus | Builds the judged plan on the work branch, failing test first, runs the checks, commits, and fixes the judges' items |
| `kit-judge` | Opus | Scores a plan or a build from one angle, with win and risk; its tools are `Read`, `Grep` and `Glob` only |
| `kit-strong-judge` | Fable | The same judge on the strongest model, started only on disagreement, medium or high risk, a high-risk path or a release PR |
| `kit-sweeper` | Opus | Lists the slips in the work for the builder to fix before the first judge round; its tools are `Read`, `Grep` and `Glob` only |

### MCP servers

- **serena** (symbol-level code navigation) is installed with `uv` at a pinned
  serena 2 commit and registered at user scope in `~/.claude.json` with
  `--agent-interface tools`. A serena 1.x on your `PATH` is upgraded; serena 2
  rewrites the projects' `.serena/project.yml` so that 1.x cannot read them
  (see [serena 2](documentation/upgrading.html#serena-2)). Skip it with
  `--no-serena`.
- **context7** (library docs) is optional. Copy its entry from
  `.mcp.json.template` into a project's `.mcp.json` if you want it.

## Install

Requirements: `bash`, `git` and `python3` on Linux, macOS or WSL 2. `uv` is
needed only for serena. On Windows, install inside WSL and start Claude Code
Desktop sessions in the WSL environment; a Local Windows session cannot run
the hooks. See [Claude Code Desktop](documentation/installation.html#claude-code-desktop).

```bash
git clone https://github.com/Bruce188/pipelinekit.git
cd pipelinekit
bash scripts/install.sh            # add --no-serena to skip serena, --git-hooks / --no-git-hooks to answer the git prompt
```

You can safely run the installer again to update. It:

1. copies the hooks, git hooks, skills (their tests stay in the checkout), the
   agents `kit-planner` (Opus), `kit-builder` (Opus), `kit-judge` (Opus,
   read-only), `kit-strong-judge` (Fable, read-only), `kit-sweeper` (Opus,
   read-only) and `config/never-stage.txt` into `~/.claude`, overwriting them in
   place without moving the directory. Each skill folder is replaced as a whole:
   files of your own inside one are first copied to
   `~/.claude/pipelinekit/backup/skills-<skill>-<timestamp>/`, and the installer
   names them. A copy of your own under
   `~/.claude/skills/frontend-design`, or an agent file of your own with one of
   the five names, that differs from the kit's is moved to
   `~/.claude/pipelinekit/backup/` once; other files in `~/.claude/agents/` are
   left alone;
2. removes skills, hooks and the agent that earlier 0.1.0 builds installed
   (`commit-conventions`, `security-conventions`, `expo`, `ios`, the old guard
   hooks, `agents/docs-writer.md`), but only if they are unmodified kit copies;
   edited ones are kept with a warning;
3. renders `~/.claude/CLAUDE.md` from the template, first backing up an existing
   one to `CLAUDE.md.bak-<timestamp>`. Lines of your own that neither this
   template nor the one it replaces has (`Merges: ask first`, say) are kept
   under a `## Local` heading at the end of the new file, and the installer
   names up to five of the lines it moved there and counts the rest; what you
   write under `## Local` stays as it is. A kit line you edited counts as
   yours: the kit's wording is back in its section and yours is under
   `## Local`, so delete the one you do not want;
4. backs up `settings.json` to `settings.json.bak-<timestamp>`, then merges in
   `claude/config/settings.template.json`: the kit's hook wiring replaces its
   old entries, hook entries whose script no longer exists are removed, the
   deny/ask rules are added after yours, and
   commit/PR attribution is turned off. Other settings stay as they are;
5. asks whether to set the global `core.hooksPath` to `~/.claude/git-hooks`
   (never changes an existing value);
6. installs serena 2 (or upgrades a serena 1.x) and registers it in
   `~/.claude.json`, backing that file up first;
7. records what it installed in `~/.claude/pipelinekit/manifest.json` and runs
   `scripts/verify.sh`. Later, `/kit` in a session repeats that check, and `/kit update`
   brings in a newer kit after asking.

Start a new session after the install: Claude Code loads agents when a session
starts.

After pulling a kit with the tiered judge review, run the installer again and
start a new session: until then `loop.py` refuses every loop with
`agents/kit-strong-judge.md is not installed`. A judge loop left open across
the upgrade needs its judges asked again: an answer written from an old brief
has no `win`, `risk` or `answers` and is no score.

| Variable | Default | Purpose |
|----------|---------|---------|
| `CLAUDE_HOME` | `~/.claude` | Install target. Another target is written into the `judge-loop` and `ship` skills so that they find `loop.py`; use an absolute path of letters, digits and `._/@+-` |
| `USER_NAME` / `USER_EMAIL` | git config | Identity written into `CLAUDE.md` |
| `SERENA_REF` | pinned SHA | serena commit the installer installs when it installs or upgrades serena. It keeps a serena on `PATH` that takes `--agent-interface`; move that one to another commit with `uv tool install --force git+https://github.com/oraios/serena@<sha>` |
| `CLAUDE_INSTALL_SKIP_SERENA=1` | unset | Same as `--no-serena` |
| `PIPELINEKIT_GIT_HOOKS=1` / `0` | ask (no if not a terminal) | Same as `--git-hooks` / `--no-git-hooks` |

The devcontainer runs the installer when the container is created. Bootstrap
scripts for Oracle and Hetzner VMs are in `scripts/cloud/`.

## What was removed

Each of these was dropped because a built-in Claude Code feature covers it.

| Removed in 0.1.0 | Use instead |
|------------------|-------------|
| `/pipeline` orchestrator, planner and goal-setter agents, TDD gates | Plan mode, the Workflow tool, built-in Plan agent; for a change judged to 10, the kit's `judge-loop` |
| Review panel (code-reviewer, security-auditor and similar agents), `simplify` skill | `/code-review`, `/security-review`, `/simplify`; the judges of `judge-loop` |
| Persona agents and `persona` | Built-in Explore and Plan agents |
| agentmemory, `memory-journal` hook, memory migration script | Native auto-memory |
| codegraph, graphify, local-rag, sequential-thinking | Explore agent, plus serena for symbol navigation |
| Worktree agent rules and `verify-worktree-commit` hook | Built-in worktree isolation |
| `research` skill, overnight/loop machinery | `/loop`, `/schedule` |
| Context and compaction hooks (`context-warning`, `post-compact-context`, `session-start-*`, ...) | Built-in auto-compact |
| `strip-ai-attribution` hook | The `attribution` setting (the installer turns it off) |
| `claude-md-enhancer`, `write-a-skill`, `build-hook`/`test-hooks` | `/init`, `skill-creator`, `update-config` |
| `vercel-ops`, `railway-ops`, `render-ops`, `digitalocean-ops`, `azure-ops` and the per-provider deployment agents | The `deploy` skill |
| caveman, model overlays, `modes/`, `rules/`, host adapters | Dropped with no replacement |

The judge loop is not the old pipeline back. It is one helper, five agents, a rule and a merge gate, and the kit keeps it because Claude Code ships no fresh judge that scores a plan or a build, within a round budget, until it reaches 10.

The [CHANGELOG](CHANGELOG.md) lists every removed file.

## Upgrading from 0.0.1

The 0.0.1 installer copied the whole kit into `~/.claude`. The new installer
only adds and overwrites files. It does not delete the old ones, and it does
not touch MCP servers other than serena. To upgrade cleanly:

**1. Back up.**

```bash
cp -a ~/.claude ~/.claude.bak-0.0.1
cp -p ~/.claude.json ~/.claude.json.bak-0.0.1
```

**2. Remove the old kit files.** If you edited `rules/` or `modes/`, or stored
anything in `memory/`, check those directories first and keep what you need.

```bash
cd ~/.claude
rm -rf commands host-adapters lib memory model-overlays modes rules snippets tresor-resources
rm -rf agents/personas agents/tests
rm -f agents/{CLAUDE,INDEX,NOTICE,README}.md \
  agents/{azure,digitalocean,railway,render,vercel}-deployment-engineer.md \
  agents/{claude-md-guardian,code-reviewer,debugger,deployment-engineer,incident-responder}.md \
  agents/{mobile-dev,performance-tuner,production-probe,refactor-expert,security-auditor}.md \
  agents/{spec-tracer,symbol-verifier,tdd-implementer,tdd-test-writer,test-engineer,uat-runner}.md
rm -f skills/{CLAUDE,INDEX}.md
rm -rf skills/{analyze,ascii-diagram,azure-ops,build-hook,caveman-mode,claude-md-enhancer,code-health} \
  skills/{codegraph-init,context-dump,create-plan,dependency-auditor,digest-memories,digitalocean-ops} \
  skills/{document-release,financial-data-analyst,fix-issue,graphify-init,handoff-create,implement-plan} \
  skills/{incident,landing-report,learn,new-branch,pipeline,playwright,post-merge,ppr,railway-ops} \
  skills/{render-ops,research,review,secret-scanner,simplify,tdd,test-hooks,uat,vercel-ops} \
  skills/{write-a-skill,zoom-out}
rm -f hooks/{CLAUDE.md,agent-caveman-gate.sh,claude-md-guard.py,context-budget-advisor.py} \
  hooks/{context-warning.py,cost_log.py,kill-rogue-mcp-daemon.sh,mcp-rss-cap.sh,memory-journal.sh} \
  hooks/{notify-emit.sh,post-compact-context.sh,session-start-caveman.sh,session-start-context.sh} \
  hooks/{skill_budget.py,stop-completion-gate.sh,strip-ai-attribution.sh,subagent-first-nudge.sh} \
  hooks/{tdd-order-check.sh,tdd-red-phase-gate.sh,test-logger.sh,validate-task-spec.py} \
  hooks/verify-worktree-commit.sh
```

Old `skills/simplify` and `skills/review` folders can shadow the built-in
`/simplify` and `/review`, so make sure they are gone.

**3. Re-run the installer.** It rewrites `CLAUDE.md`, which no longer imports
`rules/` or `modes/`. It also prunes `settings.json` hook entries whose script
you just deleted, removes the old guard hooks and skills it replaced (only
unmodified copies), and asks whether to enable the global git hooks.

```bash
cd pipelinekit && git pull && bash scripts/install.sh
```

**4. Clean up `settings.json`.** The installer replaces its own hook entries
and prunes the ones that point to scripts missing from `~/.claude/hooks/`. Open
`~/.claude/settings.json` and remove anything else you no longer want from the
old kit. For example, 0.0.1 set `env.CLAUDE_CODE_DISABLE_1M_CONTEXT` to `"1"`
by default. A backup from step 3 is at `settings.json.bak-<timestamp>`.

**5. Remove the old MCP servers.** At user scope:

```bash
for s in agentmemory codegraph graphify local-rag sequential-thinking; do
  claude mcp remove "$s" -s user 2>/dev/null
done
```

Also delete those entries from any project `.mcp.json` the old installer
wrote. Then run `claude mcp list` to confirm that only the servers you want
are left.

**6. Verify.**

```bash
bash scripts/verify.sh
```

In a Claude Code session, `/kit` gives the same report.

## Documentation

The HTML docs are in [`documentation/`](documentation/index.html) and are
rendered from the markdown in `docs-source/`:

```bash
python3 claude/skills/docs-writer/render.py   # renders every docs-source/*.md; or: --root /path/to/repo
```

## Tests

```bash
for t in claude/hooks/tests/test_*.sh; do bash "$t"; done   # git hooks
python3 -m pytest claude/hooks/tests claude/skills/kit/tests claude/skills/ship/tests \
  claude/skills/judge-loop/tests claude/skills/garden/tests
bash tests/test_install.sh
bash tests/test_install_serena.sh
bash tests/test_install_edges.sh
bash claude/skills/docs-writer/tests/test_render.sh
bash claude/skills/docs-writer/tests/test_richness_threshold.sh
```

A run of the whole suite (all five folders above, or the repo root) takes a lock in `/tmp`, so a second full run waits for the first, naming the run that holds it, and gives up after `PIPELINEKIT_TEST_LOCK_WAIT` seconds (480 by default). Runs of single files or folders, `-k`/`-m` selections and `--collect-only` take no lock. `PIPELINEKIT_TEST_LOCK` names another lock file.

## License

MIT, see [LICENSE](LICENSE).

### Third-party

The files under `claude/skills/frontend-design/` other than `SOURCE.md` are Anthropic's, unchanged, under the Apache License 2.0 (`LICENSE.txt` in that folder). The MIT licence covers the rest.
