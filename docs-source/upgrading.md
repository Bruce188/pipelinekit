---
diataxis: how-to
---

# Upgrading from 0.0.1

How to move from the 0.0.1 pipeline kit to the 0.1.0 config kit: what was removed, what replaces it, and how to clean up an existing `~/.claude`. The [serena 2](#serena-2) section covers the move from serena 1.x.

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

The [CHANGELOG](https://github.com/Bruce188/pipelinekit/blob/main/CHANGELOG.md) lists every removed file.

## Upgrade steps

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

<details markdown="1">
<summary>Commands that delete the 0.0.1 directories, agents, skills and hooks</summary>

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

</details>

Old `skills/simplify` and `skills/review` folders can shadow the built-in
`/simplify` and `/review`, so make sure they are gone.

**3. Re-run the installer.** It rewrites `CLAUDE.md`, which no longer imports
`rules/` or `modes/`. It also prunes `settings.json` hook entries whose script
you just deleted, removes the old guard hooks and skills it replaced (only
unmodified copies), and asks whether to enable the global git hooks.

It installs the judge loop's five agents, `kit-planner`, `kit-builder`,
`kit-judge`, `kit-strong-judge` and `kit-sweeper`, into `~/.claude/agents/`; other files in that folder are left
alone. It renders `~/.claude/CLAUDE.md` from the kit's template again. A
`Judge loop:`, `Judge rounds:`, `Judges:`, `Second family:`, `High risk:`, `Stacks:` or `Final round:` line you kept there, like any
other line of yours, moves under `## Local` at the end of the file, unless
it is there already. Before replacing a changed file, the installer saves it
as `CLAUDE.md.bak-<timestamp>`. The warning names the backup and up to five
moved lines, then counts the rest. Plain rules go before your first heading,
including a heading underlined with dashes or equals signs. Your sections
may move as a group to keep their original nesting. A kit line you edited
appears in both versions, so delete the one you do not want. A line meant
for one project belongs in the project's `CLAUDE.md`.

Check `python3 --version` before upgrading. The installer requires Python 3.9
or newer and checks this before writing files. It follows a symlink to
`CLAUDE.md`. Reordered kit sections and trailing spaces on kit lines no longer
create extra copies. Your own hard breaks and literal placeholders survive.
A second fenced example moves to Local, as does a whole kit example you
edited. Plain rules precede moved front matter. Unfinished fences and
comments go last.

You may see an empty `## Local` after upgrading. You can put personal rules
there. The installer keeps CRLF files in CRLF and uses the first line's
ending for mixed files. If you see a warning about `CLAUDE.md.new`, your
original file is unchanged. Compare it with that file to review the new
kit instructions. Resolve any duplicate Local headings or heading conflicts
named in the warning before installing again. The installer remembers which
template the original used and checks Git history for a closer match if
you restore a backup. A successful retry removes the unchanged proposal.
If you edit it, the installer keeps it or saves it as
`CLAUDE.md.new.bak-<timestamp>` before writing another proposal.

The first `/kit update` into this version still runs the updater you had, so
its last line does not name that warning. Look for the
`[install][warn] CLAUDE.md: kept` line above it, or for a `## Local` section at
the end of `~/.claude/CLAUDE.md`; the old file is in `CLAUDE.md.bak-<timestamp>`.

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

## serena 2

The installer pins serena 2.1.0. It keeps the serena on your `PATH` when
`serena start-mcp-server --help` names `--agent-interface`, the option the kit
registers it with. Any other serena (a 1.x, or a 2.0 without that option) it
reinstalls over the old one with
`uv tool install` and says so. If it cannot find `uv` for the upgrade, the
installer warns once. Install `uv`, run the upgrade command it prints, then
run the installer again. A serena it
could not upgrade stays registered without `--agent-interface tools`. So does
a serena 1.x that `uv` did not install (with pip or pipx, say) in a folder that
comes before `uv`'s on your `PATH`: the installer names it and the folder where
`uv` put serena 2. Put that folder first on `PATH`, or remove the older serena,
and run the installer again.

serena 2.1.0 needs `uv` or `uvx` on the MCP server's `PATH` to start the
Python language server. If the installer finds neither, it still registers
a compatible serena and warns once. Claude Code may start the MCP server
without reading your shell profile. If you see `Could not find uvx or uv in PATH`,
add the folder containing `uv` or `uvx` to the `PATH` Claude Code inherits
and restart Claude Code.

`uv tool install` pins serena's commit, not the packages serena needs: it
resolves them afresh on every install and does not read serena's `uv.lock`.

serena 2 writes `language_servers:` in a project's `.serena/project.yml`, where
older 1.x releases expect `languages:`. On its first start it rewrites the file
of every project it knows, not only the one it opens. serena 1.7.0 reads such
a file; one before it, such as the 1.5.4.dev0 at the commit below, stops on it
with `KeyError: 'languages'` (Claude Code shows `Connection closed`). The
change goes one way. To use such a file with an older 1.x again, add a
`languages:` list to it:

```yaml
languages:
- python
```

To stay on serena 1.x, run the installer with `--no-serena`: it leaves your
serena and its registration as they are. To go back after the upgrade, run
`uv tool uninstall serena-agent`, then
`uv tool install git+https://github.com/oraios/serena@9b292a6c8b03c8306f117efeabb0ea7afdb0b3c0`,
remove `"--agent-interface"` and `"tools"` from `mcpServers.serena.args` in
`~/.claude.json`, and add the `languages:` list above to each project's file.
Install with `--no-serena` from then on, or the next install upgrades serena
again. The `~/.claude.json.bak-<stamp>` the installer made is a last resort
only: it is the whole file as it was at install time, so restoring it drops
every change Claude Code made to it since, such as project settings, MCP
servers you added and the folders you trusted.

A project `.mcp.json` that runs serena without a pinned commit
(`uvx --from git+https://github.com/oraios/serena ...`) fetches the newest
serena and starts that migration. Pin it as `.mcp.json.template` does.

The kit registers serena with `--agent-interface tools`: one MCP tool per
operation, as in 1.x. A new serena 2 config defaults to the `REPL` interface,
whose `serena_repl` tool runs Python inside the MCP server, where neither
`bash-guard.py` nor the sandbox sees it. The flag overrides serena's global
setting while that server runs and stores nothing: the
`~/.serena/serena_config.yml` that serena writes keeps
`agent_interface: REPL`. An `agent_interface:` line in a project's `.serena/project.yml`
comes first, so a repository you clone with `agent_interface: REPL` in that
file would get `serena_repl`. The kit's `settings.json` denies that tool
(`mcp__serena__serena_repl` in `permissions.deny`), and a deny rule holds in
bypass mode too.

### Use the REPL in one trusted project

The REPL runs Python with your account's permissions, outside the shell guard
and sandbox. Only enable it in a project you trust. Leave the deny rule in
place. If `.serena/project.yml` explicitly selects the tools interface,
temporarily remove its `agent_interface` line.

With serena 2.1.0 on your `PATH`, run this command from the project root.

```bash
claude --strict-mcp-config --mcp-config '{
  "mcpServers": {
    "trusted_serena": {
      "command": "serena",
      "args": ["start-mcp-server", "--context", "claude-code", "--project", ".", "--agent-interface", "repl"]
    }
  }
}'
```

For this session, `--strict-mcp-config` loads only the server above. Check
`/mcp` for `trusted_serena` and `serena_repl`. The tool's full name is
`mcp__trusted_serena__serena_repl`, so the deny rule for the usual `serena`
server stays in force. Keep this server out of shared project configuration.

To switch back, exit, restore any line you removed and start `claude` normally.

## File size limit

The global `pre-commit` hook now refuses a commit that adds a hand-written
file over 1,500 lines or 50,000 bytes, or that takes a file past that, in
every repository whose commits run the kit's global git hooks. A file that is
already over the limit only warns when it changes, so existing repositories
keep working. By default the check leaves out generated, vendored, lock and
data files, and the project and designer files an IDE writes. `git merge`
runs the same check through the new global `pre-merge-commit` hook before it
records a merge it made without conflicts. That hook also runs the `gitleaks`
secret scan of `pre-commit`, so a merge that brings in a secret is now refused
with `[pre-commit.secret]`. Git runs neither hook for
`git rebase`, `git cherry-pick`, `git revert`, `git am` or `git stash`, so
what those commands record is not checked.

To exempt more paths, commit a `.file-size-exempt` at the top of the repository,
one pattern per line. Only the staged list counts.

[File size limit](file-size.html) lists the default exemptions
and how the patterns match.

## Merges only through ship.py merge

`bash-guard.py` now refuses a pull request merge typed into the Bash tool:
`gh pr merge` in any form, the merge API through `gh api`, curl or wget, and gh
aliases that merge. Before you reinstall, check each project's instructions,
skills and scripts that Claude runs: one that merges with `gh pr merge` is
blocked afterwards. Switch it to
`python3 ~/.claude/skills/ship/ship.py merge <pr>`, which runs the merge checks
and then merges. Merges made in a terminal or by CI are not affected. `ALLOW_PR_MERGE_PUSH=1`, which lets
`pre-push` pass a push that merges a pull request, is now refused in a command
Claude runs, like `ALLOW_MAIN_PUSH`.

## New merge gates

`ship.py merge` checks more gates. A pull request that was open before
the update can fail them once:

- **`judged`**: the branch needs a judge loop record. Judge the build with
  `/judge-loop`, or, for work built before the update and after asking the
  user, record a skip:
  `loop.py skip --reason "built before the judge loop" --user-ok`.
  A finished loop also fails while an item it left open has no issue number:
  file the issue and write its number on the item's line in
  `leftovers/all.md` or `changes.md`.
- **`linked`**: GitHub must close every issue the pull request names. Add one
  line per issue, such as `Closes #12`, to the body of the open pull request
  (`gh pr edit <number> --body-file <file>`).
- **`criteria`**: every checklist item in the body of the issues the pull
  request closes must be ticked, or name the open issue that took it over
  (`- [ ] ... #14`). A pull request into the default branch that only says
  `Part of #N` needs an issue of its own for that part, which it closes.
- **`review`**: a pull request that carries the `needs-owner` label, or that
  an open owner issue names, waits for the owner. Once the owner has decided,
  they take the label off and close the owner issue. A repository that already
  uses a `needs-owner` label for something else sees its pull requests held:
  the reason says the label may come from someone else.
- **Test records**: `ship.py record --result pass` refuses a report that
  leaves a finding as a note or out of scope until its line says
  `F3: fixed` or `F3: filed as #N`.
- **`up-to-date`**: the branch must hold the tip of its base. Bring it up to
  date as the line says: `git rebase origin/<base>` while the branch is not
  shared, `git merge origin/<base>` once it is; never a force push.
  `ship.py record --result pass` refuses a pass while the branch is behind;
  without a pull request it compares with `--base BRANCH`, like `status`.

A `Release files:` value now reads the way `.gitignore` reads a pattern: `*`
no longer crosses `/`, so `deploy/*.yml` covers `deploy/app.yml` but not
`deploy/eu/app.yml`. Write `deploy/**/*.yml` for every level.

## Never-stage list in pre-commit

The global `pre-commit` hook now refuses a commit that adds or changes a path
on `config/never-stage.txt` (env files, credentials, keys, the local `docs/`
workflow notes), with `[pre-commit.never-stage]`. Before, only `bash-guard.py`
held the list, and only for commands Claude ran. A commit from a terminal, or
of a path that was already in the index, now gets the same refusal. If a
repository tracks a listed file on purpose, a commit that changes it is
refused as well; a commit that removes it goes through.

## Judge rounds

A new judge loop has a budget of four rounds, on a high-risk path too. The
default was three, or five with `loop.py start --high-risk`, so a loop can now
cost more; the flag still works but adds no rounds. For another number, put
`Judge rounds: N` (`3` or `5` for the old one) in the project's `CLAUDE.md` on
the base branch: it counts for loops started after that. A loop that is open
during the update keeps the number it started with.

`start` still cuts the rounds, and says so on a `Round cap:` line, when the
estimate for a large change does not fit the token budget (2.5M by default, or
a `Judge budget:` line).

## Rolling back

Your 0.0.1 setup is still in the backups from step 1. To go back, move the current directory aside rather than deleting it, so sessions and memory created since the upgrade are not lost:

```bash
mv ~/.claude ~/.claude.0.1.0
cp -a ~/.claude.bak-0.0.1 ~/.claude
cp -p ~/.claude.json.bak-0.0.1 ~/.claude.json
```
