---
diataxis: reference
---

# Components

This page lists what pipelinekit v0.1.0 installs and what each part does.

> The hooks and skills are still being reviewed, so details may change in later releases. The hooks are guardrails that catch common mistakes. They are not a security boundary, and they do not replace review.

## Overview

The kit has six layers. Hover a chip for a one-line summary, or use the buttons to focus on one layer.

<div data-snippet="architecture-diagram">
<script type="application/json">
{"layers": [
  {"name": "Settings rules", "color": "#ef4444", "count": "settings.json",
   "chips": [{"label": "permissions.deny", "tip": "No reading or editing secrets, keys or credentials"},
             {"label": "permissions.ask", "tip": "Prompt before editing Claude config or destructive git"},
             {"label": "attribution off", "tip": "No co-author trailer or PR footer"}]},
  {"name": "Claude Code hooks", "color": "#f59e0b", "count": "4 scripts",
   "chips": [{"label": "bash-guard.py", "tip": "PreToolUse Bash: git, docker, fetch, SQL, gh and pull request merge rules"},
             {"label": "block-bare-repo-markers.py", "tip": "PreToolUse Edit/Write"},
             {"label": "post-edit-format.py", "tip": "PostToolUse Edit/Write: prettier"},
             {"label": "session-check.py", "tip": "Startup self-check and open-work count, resume side session note"}]},
  {"name": "Git hooks", "color": "#3b82f6", "count": "global core.hooksPath",
   "chips": [{"label": "commit-msg", "tip": "Conventional commits, no attribution or emoji"},
             {"label": "pre-commit", "tip": "never-stage paths, gitleaks on staged changes and local merge history, file size limit"},
             {"label": "pre-merge-commit", "tip": "Never-stage list, secret scan of changes and local history, and file size limit on clean merges"},
             {"label": "pre-push", "tip": "Checks outgoing commits for listed paths and secrets, protects main and master and checks open PRs"}]},
  {"name": "Skills", "color": "#10b981", "count": "10 skills",
   "chips": [{"label": "dotnet-conventions"}, {"label": "deploy"}, {"label": "exchange-api-keys"},
             {"label": "docs-writer"},
             {"label": "frontend-design", "tip": "Visual design guidance, from anthropics/skills (Apache-2.0)"},
             {"label": "mobile"},
             {"label": "kit", "tip": "Self-check, run as /kit"},
             {"label": "ship", "tip": "Test, fix and merge your own pull request"},
             {"label": "judge-loop", "tip": "Plan, build and judge a change until it reaches 10"},
             {"label": "garden", "tip": "Audit friction, checks, dead weight and guidance"}]},
  {"name": "Agents", "color": "#ec4899", "count": "5 agents",
   "chips": [{"label": "kit-planner", "tip": "Model: opus"},
             {"label": "kit-builder", "tip": "Model: opus"},
             {"label": "kit-judge", "tip": "Model: opus"},
             {"label": "kit-strong-judge", "tip": "Model: fable, only for T3"},
             {"label": "kit-sweeper", "tip": "Model: opus, read-only, before round 1"}]},
  {"name": "MCP", "color": "#8b5cf6",
   "chips": [{"label": "serena", "tip": "Installed by default at a pinned commit"},
             {"label": "context7", "tip": "Optional, per project"}]}]}
</script>
</div>

## Pages

| Page | What it covers |
|------|----------------|
| [Hooks and rule ids](hooks.html) | The permission rules, the guard hooks, the never-stage list, the git hooks, the file size limit, and the rule ids and event log |
| [Skills and agents](skills.html) | The skills, what they run without asking, the agents, the plan, build, judge loop, and gardening a project |
| [Self-check](self-check.html) | What `/kit` checks, the check when a session starts, and `/kit update` |
| [Shipping a pull request](shipping.html) | How Claude tests and merges its own pull requests, the gates of `ship.py merge`, and updating a stack |

`bash-guard.py` blocks `git send-pack` and `git http-push` under `git.push-remote` because both skip the `pre-push` hook. Use `git push origin <branch>` to run the hook.

`pre-push` checks each outgoing commit, including commits made by `git cherry-pick` or pushed after `git update-ref`. It refuses a path on the [never-stage list](hooks.html#the-never-stage-list) under `pre-push.never-stage` and a secret found by `gitleaks` under `pre-push.secret`. Deleting the file in a later commit still leaves the earlier commit in the push.

Every refusal and question of the hooks carries a rule id, such as `git.force-push` or `git.config-indirect`; [the rule id list](hooks.html#rule-ids-and-the-event-log) names them all.

## Limits of merge checks

The [Bash guard](hooks.html#what-bash-guard-py-checks) reads the command line.
It can follow literal input through a pipe, a here-document, a here-string or
a file the line writes and then runs. It checks PHP `-r`, Lua `-e`, `trap`,
and commands it can read inside `parallel`. It also recognizes
`gh pr --repo o/r -- merge 7`. The following cases can still escape the check.

- A script run by path can contain a merge. The guard does not open scripts.
  An interpreter can assemble a command at run time, and a program can write
  code the guard cannot reconstruct to a file and run it. The guard can read
  simple literal output such as `printf 'gh pr m%sge' er > f; . f`.
- A gh extension or another HTTP client can merge a pull request. A curl or
  wget URL supplied at run time can go undetected without a GitHub host, API
  path or token. The guard refuses curl `-K` and `--config` options it
  recognizes. It does not read config files or expand curl URL globbing.
- The guard normalizes URL dot segments and recognizes JSON `\u` escapes in
  literal GraphQL requests. It cannot decode every spelling of a request or
  YAML escapes and flow style in gh’s `config.yml`. It refuses possible aliases
  under a command-local `GH_CONFIG_DIR`, but cannot predict changes that a
  separate program makes to the configuration.
- Commands inside `tmux`, `screen`, `at`, `chronic` or `busybox` may go
  unchecked. Renamed binaries, `hash -p` and aliases from shell profiles can
  hide the program name.
- Pushing to the base branch of a stacked pull request can make GitHub mark
  it merged. The separate [pre-push check](hooks.html#git-hooks) depends on
  identifying the GitHub remote and reading the open pull requests.

## CLAUDE.md template

`claude/CLAUDE.md.template` is 102 lines of English with no imported rule files. The installer fills in `${USER_NAME}`, `${USER_EMAIL}` and `${CLAUDE_HOME}` and writes the result to `~/.claude/CLAUDE.md`. It covers:

- your identity;
- git rules: commit only when asked, conventional commits, no AI attribution, no workflow jargon in commit text, the never-stage list, `.git/info/exclude` for Claude-specific ignores, and no direct pushes to `main`;
- the `docs/` (local, never committed) and `documentation/` (committed) split; a base-branch detection snippet;
- serena for symbol navigation, Grep/Glob for text;
- the file size limit: at most 1,500 lines and 50,000 bytes for a hand-written file, and new code that would take a file past it goes in a new file;
- your decisions as interactive questions: two to four options, each with its upside and downside, the recommended one first;
- a new session from `docs/loops/handoff-<name>.md` after each loop, stack or phase;
- design: load `frontend-design` before building or reshaping anything a person looks at; the project's design system or brand wins, then the host's rules, then the skill; the `dataviz` skill, when the session has it, decides chart form; `docs-writer` pages keep the template's CSS variables; skip it for work with no visual output and small fixes inside an existing design;
- plan, build, judge: a change that is more than a small fix is planned, built and judged with the `judge-loop` skill, to 10 out of 10 in at most four rounds each, stopping early once no real catch is left; several issues built, judged and merged as stacks of pull requests; the switch lines; and how the agents it starts read files and answer (a JSON form alone, else at most 15 lines);
- GitHub habits with `gh`: issues with acceptance criteria before work, `<type>/<issue#>-<slug>` branches, draft PRs on a branch up to date with its base, finishing its own PRs with the `ship` skill, reading CI logs, releases when you ask;
- archiving finished [side sessions](sessions.html);
- gardening: friction met during a task gets a small pull request or an issue, not a workaround; a pattern an agent introduced is fixed at its cause; `/garden` reports first and changes only the findings you pick;
- the deploy CLIs.

## MCP servers

| Server | Installed by default | Notes |
|--------|----------------------|-------|
| serena | Yes, unless you pass `--no-serena` | Symbol-level code navigation. [serena 2](upgrading.html#serena-2) (upgrades a 1.x), installed with `uv` from a pinned commit and registered at user scope in `~/.claude.json` with `--agent-interface tools`. A project `.mcp.json` entry takes precedence |
| context7 | No | Library and framework docs. Copy its entry from `.mcp.json.template` into a project's `.mcp.json` |

## What is not included

Plan mode, the Workflow tool, `/code-review`, `/security-review`, `/simplify`, the Explore and Plan agents, auto-memory, worktree isolation, `/loop` and `/schedule` are all built into Claude Code. pipelinekit no longer provides its own versions. See [Upgrading from 0.0.1](upgrading.html#what-was-removed) for how the old components map to these built-ins.

The judge loop is not the old pipeline back. It is one helper, five agents, a rule and a merge gate, and the kit keeps it because Claude Code ships no fresh judge that scores a plan or a build, within a round budget, until it reaches 10.

