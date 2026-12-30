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
             {"label": "pre-push", "tip": "No pushes to main or master, none that close an open PR as merged"}]},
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

Every refusal and question of the hooks carries a rule id, such as `git.force-push` or `git.config-indirect`; [the rule id list](hooks.html#rule-ids-and-the-event-log) names them all.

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
- how the `judge-loop` skill plans, builds and judges a change, with four rounds by default and an early stop when no real catch remains. Agents return a JSON form alone or at most 15 lines.
- how to group related issues into [stacks](skills.html) by default. Each stack holds at most five pull requests and 2,500 changed lines. Build one draft per issue on the branch below it. After every pull request has had a self-review, judge the stack in one loop of at most five rounds, including the final full read. [Merge bottom-up](shipping.html#updating-a-stack), retargeting and updating the next pull request after each merge. A `Stacks: off` line in the project's `CLAUDE.md` on the base branch or in your user-level `CLAUDE.md` gives one loop per pull request.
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

