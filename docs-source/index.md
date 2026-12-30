---
diataxis: explanation
---

# pipelinekit documentation

pipelinekit v0.1.0 is a small Claude Code config kit. It contains guard hooks, permission rules, global git hooks, ten skills, five agents, a short `CLAUDE.md` template, and an installer that copies them into `~/.claude`.

<div data-snippet="search-widget"></div>

## What it is now

Up to 0.0.1, pipelinekit was a multi-agent pipeline kit with its own orchestrator, review panel, persona agents and memory stack. Current Claude Code covers most of that natively with plan mode, the Workflow tool, `/code-review`, `/security-review`, `/simplify`, the Explore and Plan agents, auto-memory, worktree isolation, `/loop` and `/schedule`. v0.1.0 keeps only what Claude Code does not ship. The judge loop is not the old pipeline back. It is one helper, five agents, a rule and a merge gate, and the kit keeps it because Claude Code ships no fresh judge that scores a plan or a build, within a round budget, until it reaches 10.

> The hooks and skills are still being reviewed and may change in later releases. The hooks are guardrails that catch common mistakes. They are not a security boundary.

## Pages

| Page | Read it when |
|------|--------------|
| [Installation](installation.html) | You are setting up the kit on a new machine, devcontainer or VM |
| [Components](components.html) | You want an overview of what the kit installs, its `CLAUDE.md` template and its MCP servers |
| [Hooks and rule ids](hooks.html) | You want to know what each permission rule, hook and git hook does, or what a rule id in a refusal means |
| [Skills and agents](skills.html) | You want to know what each skill and agent does, and how the judge loop plans, builds and judges a change |
| [Self-check](self-check.html) | You want to know what `/kit` checks and how `/kit update` works |
| [Shipping a pull request](shipping.html) | You want to know how Claude tests and merges its own pull requests |
| [Review in the cloud](cloud.html) | You want a cloud session to judge, test and merge a change, or your computer only to merge it |
| [Move a repository to Claude Projects](projects.html) | You want the kit in cloud sessions by default, or its rules in a Claude project, and need to know what moves along and what loads there |
| [Sessions](sessions.html) | You use side sessions in Claude Code Desktop and want to know when the kit archives them |
| [File size limit](file-size.html) | A commit or merge was refused over a file's size, or you want to exempt files from the limit |
| [Upgrading from 0.0.1](upgrading.html) | You installed the old pipeline kit and want to move to 0.1.0 |
| [Swarm rules](swarm.html) | You want to run several agents at once on one goal and need to know how many, and on what |
| [Judge models](judge-models.html) | You want to know which model judged a round of the judge loop, and why |

The full list of changes is in [CHANGELOG.md](https://github.com/Bruce188/pipelinekit/blob/main/CHANGELOG.md).

## Rebuilding these pages

These HTML pages are generated from the markdown in `docs-source/`. To render every page and the search index:

```bash
python3 claude/skills/docs-writer/render.py
```
