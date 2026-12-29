---
diataxis: how-to
---

# Installation

Install pipelinekit into `~/.claude`, or another `CLAUDE_HOME`, by running one script.

## Requirements

- Linux, macOS or WSL 2. Native Windows shells are not supported; see [Claude Code Desktop](#claude-code-desktop)
- `bash`, `git` and Python 3.9 or newer as `python3`. The installer checks the version before writing files.
- `gitleaks`, optional, for the pre-commit secret scan
- `uv`, only if you want serena (`curl -LsSf https://astral.sh/uv/install.sh | sh`)

## Install

```bash
git clone https://github.com/Bruce188/pipelinekit.git
cd pipelinekit
bash scripts/install.sh            # add --no-serena to skip serena
```

You can safely run the installer again. To update, run `git pull` and then run the installer again, or type `/kit update` in a session: it lists the new commits, asks, and then does both.

Start a new session after the install: Claude Code loads agents when a session starts, and the installer's last line says so, also when its verification fails (the agents are copied by then). In Claude Code Desktop, ask the new session "which agents can you start?"; the answer names `kit-planner`, `kit-builder`, `kit-judge`, `kit-strong-judge` and `kit-sweeper`.

## What the installer does

1. Copies the hooks, the global git hooks, the ten skills, the five agents (`kit-planner`, `kit-builder`, `kit-judge`, `kit-strong-judge`, `kit-sweeper`) and `config/never-stage.txt` into `~/.claude`. It overwrites those files in place and never moves or deletes the directory. It leaves `projects/`, `sessions/`, `plugins/` and your credentials alone.
   The skills' tests stay in the checkout. Of the skill files only the scripts (`kit/check.py`, `kit/update.py`, `ship/ship.py`, `judge-loop/loop.py`, `garden/garden.py`) are installed executable, also from a checkout on a Windows drive, where every file is.
   The installer replaces each of the ten skill folders as a whole. A file of your own inside one (say `~/.claude/skills/docs-writer/my-notes.md`) is copied to `~/.claude/pipelinekit/backup/skills-<name>-<timestamp>/` first, at the same place below the skill, and the installer names it and the folder; a link is kept as a link. Files the kit put there go without a backup: a file the last install listed (your edit of it too), a file equal to the kit's or to a version the kit shipped (a `tests/` folder an older install left), caches. Any other file is kept, also one at a path the kit's skill has, such as a `SKILL.md` of your own in a folder named like a kit skill. If the copy fails, the installer stops before it copies any kit file and leaves your files where they are.
   The kit owns the folder `~/.claude/skills/frontend-design`: a copy of your own under that name is moved to `~/.claude/pipelinekit/backup/` once. The installer prints the folder it moved it to; a link of that name is removed, and the folder it points to is left alone. A folder of your own that you put back under that name after the first install is replaced like the kit's copy: the files the kit ships, such as `SKILL.md`, are overwritten without a backup, and only your other files are kept in a backup.
   In `~/.claude/agents/` the kit owns only its five files. A file of your own with one of those names that differs from the kit's, that the last install did not put there and that is no version the kit ever shipped, is moved to `~/.claude/pipelinekit/backup/` once, and the installer prints where, as an absolute path. If you edit an agent the kit installed, a reinstall replaces it without a backup and prints a warning naming the file. Save any edits you want to keep before reinstalling. A link of that name is removed, and the file it points to is left alone. Other agents in the folder are not touched.
   The installer makes all of these backups before it copies any kit file. If a backup fails, the installer stops and names the affected file or folder. The files it could not back up stay in place. The error output also lists each file or folder already moved and its full path in `~/.claude/pipelinekit/backup/`. Earlier backups stay there, and a removed `skills/frontend-design` link stays removed. Fix the cause and run the installer again.
2. Removes skills, hooks and the `docs-writer` agent that earlier 0.1.0 builds installed (`commit-conventions`, `security-conventions`, `expo`, `ios`, the old guard hooks), but only if each is still byte-identical to a committed kit version. Edited copies are kept, with a warning.
3. Renders `~/.claude/CLAUDE.md` from `claude/CLAUDE.md.template`. Your own lines, including switch lines such as `Judge rounds: 3`, are kept under a `## Local` heading at the end of the new file. The section stays even when empty. The installer saves a changed file as `CLAUDE.md.bak-<timestamp>` before updating it. If the file is a symlink, the installer writes through it. The warning names the backup and up to five lines it moved, then counts the rest.

   Plain rules such as `Merges: ask first` go into Local before moved front matter and your first heading. An unfinished fence or comment goes last. Your headings move with their contents. Independent sections may change order to keep a deeper heading from becoming a child of another section. Tables, fenced examples, front matter and `<pre>` blocks stay together. The installer uses the first line's line ending throughout the file.

   Moving a kit section or adding trailing spaces to a kit line leaves one copy in the kit. Your own lines keep their trailing spaces and may contain literal placeholders such as `${USER_NAME}`. Editing a kit rule keeps your version under Local and restores the kit version in its section. If you edit a fenced kit example, the whole edited block moves to Local. Delete whichever version you do not want. Deleting a kit rule restores it without warning. Without Git history, rules from older releases may also appear under Local.

   If the installer cannot verify the merge, it leaves your file alone and writes the new kit instructions to `CLAUDE.md.new` beside it. Compare the files, fix the conflict in the original and install again. The installer remembers the previous template and uses Git history to recognize restored backups. It backs up an edited or unrecognized proposal as `CLAUDE.md.new.bak-<timestamp>` before replacing it. A successful install removes only an unchanged proposal it recorded.
4. Backs up `settings.json` to `settings.json.bak-<timestamp>`, then merges in `claude/config/settings.template.json`:
   - the kit's hook entries replace its older ones, also one you edited to start the script through an interpreter (`python3 ~/.claude/hooks/session-check.py`), and hook entries whose script is no longer in `~/.claude/hooks/` are removed; your own hooks stay;
   - the kit's `permissions.deny` and `permissions.ask` rules are added after yours; `allow` and other permission keys are untouched;
   - `attribution` is set to empty strings, so commits and PRs get no co-author trailer or footer.
5. Asks whether to set the global git `core.hooksPath` to `~/.claude/git-hooks`. It never overwrites an existing value; it prints the command instead. Without a terminal, and without `--git-hooks`, it skips this step.
6. Installs serena 2 with `uv` at a pinned commit, or upgrades a serena 1.x it finds on your `PATH` (see [serena 2](upgrading.html#serena-2)), and registers it at user scope in `~/.claude.json` with `--agent-interface tools`. It backs that file up first.
7. Writes `~/.claude/pipelinekit/manifest.json` (version, commit, a hash of every installed file and which files are executable, the kit's `settings.json` entries), then runs `scripts/verify.sh`.

<details markdown="1">
<summary>Repos that set their own core.hooksPath</summary>

A local `core.hooksPath` overrides the global one, so the kit's git hooks never run in that repo. If its hooks directory holds only `*.sample` files, unset it in your own shell (Claude's `bash-guard.py` refuses to change `core.hooksPath`):

```bash
git -C ~/path/to/repo config --local --unset core.hooksPath
git -C ~/path/to/repo config --show-origin core.hooksPath   # expect ~/.gitconfig and ~/.claude/git-hooks
```

Repo-specific hooks go in `<repo>/.git/hooks/<name>` (local) or `<repo>/.githooks/<name>` (committed). The global hooks run them after their own checks.

</details>

## Options

| Variable / flag | Default | Purpose |
|-----------------|---------|---------|
| `--no-serena` / `CLAUDE_INSTALL_SKIP_SERENA=1` | off | Skip installing and registering serena |
| `--git-hooks` / `--no-git-hooks` / `PIPELINEKIT_GIT_HOOKS=1\|0` | ask | Set, or skip setting, the global `core.hooksPath` without a prompt |
| `CLAUDE_HOME` | `~/.claude` | Install target. `~/.claude` is taken as it is, also when your home folder's path holds a space. Another target must be an absolute path of letters, digits and `. _ / @ + -` only; the installer refuses any other before it changes anything. Another target is written into the `ask` rules in its `settings.json` that guard the kit's files (`~/...` for a folder below your home, `//...` for one elsewhere) and into the `judge-loop` and `ship` skills; see [The judge loop](#the-judge-loop). In another target, a `~/.claude` rule an earlier install wrote is replaced by the rule for this home; any other `~/.claude` rule is kept, and the installer names each. A target that is a link, the default `~/.claude` too, also gets the `ask` rules for the folder it resolves to |
| `USER_NAME`, `USER_EMAIL` | your global git identity; without one, your login name and no email | Identity written into `CLAUDE.md` |
| `SERENA_REF` | pinned SHA | serena commit the installer installs when it installs or upgrades serena. It keeps a serena on `PATH` that takes `--agent-interface`; move that one to another commit with `uv tool install --force git+https://github.com/oraios/serena@<sha>` |
| `SERENA_ALLOW_ROLLING=1` | off | Allow `SERENA_REF=main` (not recommended) |

If you install in another folder, **export `CLAUDE_HOME` before starting Claude Code** so the hooks inherit it. For example, run `export CLAUDE_HOME="$HOME/kit-home"` in the shell that starts the session, using your install path. Setting it only for the installer leaves `bash-guard.py` looking for `config/never-stage.txt` under `~/.claude`. If that list is missing, the hook refuses every `git add` with `git.never-stage-missing`. Export the correct path and start a new session.

## The judge loop

The `judge-loop` skill plans and builds a change on Opus and has fresh Opus judges score both, with a Fable judge only on disagreement, medium or high risk, a high-risk path or a release PR; see [Plan, build, judge](skills.html#plan-build-judge).

- **Models.** The loop needs both an Opus model (planner, builder, judges) and a Fable model (the T3 judge, except its fix-only re-checks; see [Judge models](judge-models.html)). An account without one gets a one-line stop when an agent cannot start; put `Judge loop: off` in the project's `CLAUDE.md` to turn the rule off there.
- **Switch lines.** `Judge loop: off`, `Judge rounds: N`, `Judges: ...`, `Second family: codex`, `High risk: ...`, `Stacks: off` and `Final round: full` belong in the project's `CLAUDE.md` (or `.claude/CLAUDE.md`) on its base branch. The same lines in `~/.claude/CLAUDE.md` count for every project; a reinstall keeps them under `## Local` at the end of that file.
- **Another `CLAUDE_HOME`.** The skill names `loop.py` by its path. With `CLAUDE_HOME` set to another folder, the installer writes that folder into the installed `SKILL.md`. The folder must be an absolute path that holds only letters, digits and `. _ / @ + -`; the installer refuses any other before it changes anything. Keep `CLAUDE_HOME` set in the environment the session runs in; the helper reads the user-level switch lines from `$CLAUDE_HOME/CLAUDE.md`, else from `~/.claude/CLAUDE.md`.
- **Permissions.** The session writes one answer file per judge with the Write tool. In the default permission mode each write may ask; "allow edits for this session" avoids one prompt per file.
- **The record.** A loop keeps its record in `docs/loops/` of the checkout or worktree it runs in. A build in another worktree needs the plan loop's folder (`docs/loops/<name>/plan/`) copied there first. `docs/loops/` is not committed, so work judged in one checkout and shipped from another must be judged again there, or recorded there with `loop.py skip --reason ...`. Nothing removes old loop folders: delete one once its work is merged.
- **The merge gate.** `ship.py` merges only once its `judged` gate holds (see [Shipping a pull request](shipping.html)). It reads the branch's build record and does not run the loop. Its limits:
  - The record says results were saved, not that a judge ran or judged well, and the session can write or remove it; `accept`, `settle`, `skip` and `--user-ok` rest on the session's word, like `ship.py record --tester session`.
  - A build needs no plan loop, and commits after the judged one are covered by the acceptance test; the panel and the size are taken once, at `start`, and the pass reason shows the size since the judged commit.
  - The user-level `Judge loop: off` is a local file the session can edit and no permission rule of the kit guards; the pass reason names where the line stands.
  - The agent files, the role files and `loop.py` are local files as well: a session can edit them without a prompt, and only `/kit` shows it, under "Changes since install".
  - After an update to this version, an open branch without a record shows `judged FAIL no judge record ...`; work built before the update is recorded with `loop.py skip --reason "built before the judge loop" --user-ok`, after asking the user.
- **Agents load at session start.** After an install, start a new session so `kit-planner`, `kit-builder`, `kit-judge`, `kit-strong-judge` and `kit-sweeper` show in the agent list. Where they do not show, the skill starts general-purpose agents with the same models and the installed agent text (`--agents fallback`), and `loop.py start` says so: "fallback: the judge and the sweeper are not limited to reading by their tools".

## Standard checks

Every pull request the `ship` skill finishes goes through three checks, in this order: green base, then acceptance, then review. A release also needs `ship.py combined` (see [Shipping a pull request](shipping.html)). They come with the install and stay on after a reinstall; there is no setting for them. A project switches one off with a line of its own in its `CLAUDE.md` (or `.claude/CLAUDE.md`) on the base branch:

- `Green base: off`
- `Acceptance test: off`
- `Combined test: off`

The same line on a feature branch, in the checkout or in `~/.claude/CLAUDE.md` does not count, so a branch cannot switch a check off for its own pull request. `/kit` lists the off lines of the repository it runs in under "Standard checks of this repository"; it reads them on the default branch and names that branch, while `ship.py` reads them on the base branch of each pull request, which can be another one. For `ship.py combined`, a `Checks:` line names the commands to run, each in backticks and nothing else after the colon: ``Checks: `npm test` `npm run lint` ``. A `Checks:` line with other words is refused. `combined` takes in your own drafts and leaves out forks and other people's pull requests unless `--include-others` is given. It can run longer than a foreground command may, so run it in the background; a killed run's branch and worktree are removed by the next run. When a check fails, it runs every check again on the release and after each pull request to name the one that broke it, so a failed run can take (pull requests + 2) times as long as one run (`--timeout` is per check, 1800 s by default).

## Issue links

GitHub closes an issue when a pull request that names it after a closing keyword merges into the default branch, and only then. A pull request into any other branch, a stacked one into `feat/12-base` for example, merges without closing its issue. `ship.py` has a `linked` gate for this (see [Shipping a pull request](shipping.html)) and follows up the issues after a merge.

- **Where the issue numbers come from.** The number in the branch name (`<type>/<issue#>-<slug>`, so `feat/260-issue-links` is #260) and every issue the pull request body names after `Close`, `Closes`, `Closed`, `Fix`, `Fixes`, `Fixed`, `Resolve`, `Resolves` or `Resolved`, or after a word that looks like a misspelt one (`Closing #4`, `Fixs #4`). Text inside HTML comments, inline code and fenced code blocks does not count, as GitHub ignores keywords there.
- **Part of an issue.** A pull request that does only part of its branch's issue says `Part of #N` or `Refs #N` instead of `Closes #N`. The gate passes and says that this merge does not close the issue, and the helper carries no `Closes` line for it to the release pull request.
- **One keyword per issue.** `Closes #1, #2` and `Fixes #1 and #2` close only #1. Write each issue on a line of its own: `Closes #1`, then `Closes #2`.
- **Into the default branch.** The gate passes when GitHub lists every issue named among the issues the pull request closes (`gh pr view --json closingIssuesReferences`), and otherwise fails with the reason for each issue: no keyword, a misspelt one, an issue listed after another, or an issue GitHub does not list. After the merge the helper reads each issue again for up to 15 seconds, as GitHub closes issues in a background job, and names those still open with the commands to check and close them.
- **Into another branch.** A misspelt keyword fails the gate here too, so that no `Closes` line goes to the release pull request for an issue the body did not close. Otherwise the gate passes and says that GitHub will not close the issues on this merge, and names the open release pull request from that branch into the default one, if there is one. After the merge the helper adds one `Closes #N` line per issue to that release pull request when your GitHub account opened it, keeping its text and skipping lines it already has. When someone else opened it, or none is open yet, the helper prints the lines to add. It never merges, approves or marks the release pull request ready. In a stack, where the base branch's own pull request goes into another feature or release branch, the helper uses that open pull request when none from the base branch into the default one is open, so the `Closes` lines move up one pull request at each merge.
- **Limits.** Only issues of the same repository are followed. An issue linked by hand in the sidebar is not asked for. A pull request that names no issue at all passes. When GitHub cannot answer, the gate fails with the reason and nothing merges; a failure after the merge is printed, and the merge stands.

## Up to date with the base

A branch is tested and judged as it will merge, so it first takes in what landed on its base. The base is the branch its pull request targets, which is not always `main`: a stacked pull request into `feat/12-base` is compared with `origin/feat/12-base`.

- **The rule.** Before a pull request is written up or updated, Claude fetches and brings the branch up to date with that base. A branch that is not shared is rebased onto it (`git rebase origin/<base>`). A shared branch (below) gets the base merged in (`git merge origin/<base>`), so commits that something depends on are never rewritten. Nothing is ever force pushed. Then the tests run again, before the pull request text is written. The `CLAUDE.md` template, the `ship` and `judge-loop` skills and the `kit-builder` agent state the rule in the same words.
- **What `ship.py` checks.** The `up-to-date` gate fetches the base from the remote, counts the commits the branch lacks and names the next command: `1 commit behind origin/main: the branch is not shared: git rebase origin/main, run the tests again, then git push -u origin <branch>`, or for a shared branch `the branch is shared (pushed to origin): git merge origin/main (no rebase, no force push)`, which names the reason it is shared (`pushed to origin`, `open pull request #N` or `judged at <commit>`). When a branch, base or remote name in the step is not plain (letters, digits and `. _ / + @ -` only, at most 80 characters), it prints no command: it says the step in words, such as `rebase onto the base`, and why. It also fails on a conflict GitHub reports. `ship.py` never rebases, merges or pushes to fix this itself.
- **Blocking.** While the gate fails, the `ship` skill does not start the acceptance test, `ship.py record --result pass` refuses to record a pass, and `ship.py merge` refuses to merge. When the base cannot be checked (a failed fetch or `gh` call), `record` refuses too, and runs again once it can, with no new test.
- **Before there is a pull request.** The base is `--base BRANCH` (`ship.py status --base feat/12-base`), else `branch.<name>.gh-merge-base`, which `gh pr create` reads too, else the repository's default branch. A pull request's own base always wins.
- **Shared or not.** A branch is shared once it is on the remote, has an open pull request, or has a judge result on one of its commits; an upstream on the base does not count. On the remote means a remote branch of the same name on any remote (fetched here or only on the remote), an upstream of the same name, or an upstream of another name, not the base, on a remote (not `.`) whose copy holds a commit of the branch that is not in the base (`git push -u origin feat:other`). A stacked branch that only tracks its parent's remote branch is not shared by that alone. A judge result counts because it cites the branch's commits: a rebase would void it and cost a new judge loop. `git switch -c feat origin/main` sets `origin/main` as the upstream of a branch that is not shared.
- **A stack.** Pull requests built on each other are updated together with `python3 ~/.claude/skills/ship/ship_stack.py update <top>`: it merges each pull request's base into its head, bottom-up, refuses a merge in the wrong direction, and with `--push` pushes without force. See [Updating a stack](shipping.html#updating-a-stack).
- **After the update.** A judge-loop result stays valid across a merge; a skip names one commit, so after a merge or a rebase record the skip again with `loop.py skip`.
- **Limits.** A conflict is the session's to resolve: it says so in the pull request, and stops and asks when the conflict cannot be resolved safely. A base that moves after the test makes the gate fail again.

## Optional: context7

context7 is not installed by default. To use it in a project, copy its entry from `.mcp.json.template` into that project's `.mcp.json`. The template also shows how to pin serena for a single project, and it includes optional iOS MCP servers.

## Devcontainer and cloud VMs

- The devcontainer in `.devcontainer/` runs the installer non-interactively when the container is created.
- `scripts/cloud/` has bootstrap scripts and cloud-init files for Oracle Cloud and Hetzner VMs.

## Claude Code Desktop

The desktop app runs the same Claude Code as the CLI. The kit is active when the session's process reads the `~/.claude` you installed into and can start POSIX scripts, and that depends on the environment you pick for the session.

| Environment | Kit active | What to do |
|-------------|------------|------------|
| Local, on macOS | yes | Nothing: it is the same `~/.claude` as the CLI |
| WSL, on Windows | yes | Install inside the distro, then pick it under **WSL** in the environment selector |
| Local, on Windows | no | Use the WSL environment instead |
| SSH | on the remote | Run the installer on the remote host; the session uses that host's `~/.claude` |
| Cloud | no | The VM starts without your `~/.claude` |

To check a session, type `/kit` in it. The check then runs with that session's PATH and home directory.

### Windows

Install the kit inside WSL 2 and start sessions in the **WSL** environment. The session is then a Linux process with the distro's `~/.claude`, PATH and git, so the hooks, the permission rules and the global git hooks behave as they do in the CLI. Clone the repo with git inside WSL as well.

A **Local** session is a Windows process, even when its folder is a `\\wsl.localhost\<distro>\...` path:

- It reads `%USERPROFILE%\.claude`, not the distro's `~/.claude`, so in most folders none of the kit is loaded. `~/...` permission rules refer to the Windows profile, which leaves `~/.ssh` and the other protected paths inside the distro uncovered.
- If the folder is your WSL home directory, the kit's `settings.json` is picked up as project settings. Windows cannot start the hook scripts, and the `PreToolUse` guard hooks use `onFailure: "block"` (the warn-only wait entries do not), so every `Edit`, `Write` and guarded `Bash` call is refused with `its program could not be started (ENOENT)`.
- Git for Windows has its own global config. Commits made by a Local session, GitHub Desktop or another Windows tool skip the kit's git hooks.

The installer refuses to run from Git Bash, MSYS or Cygwin for the same reason.

<details markdown="1">
<summary>Hooks fail with python3\r: No such file or directory</summary>

The hook files have CRLF line endings, usually because the repo was checked out with Git for Windows (`core.autocrlf=true`) before `.gitattributes` forced LF. The shebang no longer resolves, the hook cannot start, and the `PreToolUse` hooks block the call. Pull the current version and clone it again with git inside WSL, then run the installer again. `scripts/verify.sh` reports this as `hook does not start`.

</details>

## Check the install

Inside a Claude Code session, type `/kit`. From a shell:

```bash
bash scripts/verify.sh
```

Both run the same checker, `claude/skills/kit/check.py`. Run it after every install or update, and whenever a hook blocks something you did not expect. [Self-check](self-check.html) lists what it checks.

The script checks that the kit's hooks, git hooks, skills and agents are present, that `kit-judge.md`, `kit-strong-judge.md` and `kit-sweeper.md` may only read (the one tools line `Read, Grep, Glob`, and no frontmatter key but `name`, `description`, `model` and `tools`), that each hook starts when it is run the way Claude Code runs it, that every hook command in `settings.json` points to a file that exists, that attribution is off, and that the secret deny rules are in place. It reports whether the global `core.hooksPath` points at the kit and whether `gitleaks` is installed.

## Protect the default branch on GitHub

The kit's hooks see only what runs on this machine. A ruleset on GitHub also holds against a script, another machine or an agent the hooks do not see. In a repository on GitHub, type `/kit protect`. It shows what it would change and asks first. The ruleset it adds, named `Protect default branch`:

- targets the default branch (`~DEFAULT_BRANCH`), so it follows a rename;
- refuses the branch's deletion (`git push origin :main`) and every push that is not a fast-forward (`git push --force origin main`);
- wants every change through a pull request, with no approval needed, so merging a pull request with green CI still works, `/ship` included;
- lets nobody bypass it, administrators included.

Running `/kit protect` again changes nothing and says so; so does a repository that already has an active ruleset doing the same. It needs `gh` logged in with admin rights on the repository, and a plan with rulesets (private repositories on a free plan have none). Without it, `/kit` warns about a GitHub repository whose default branch takes a force push or deletion.

To take the ruleset off, open the repository on GitHub, go to Settings > Rules > Rulesets, open `Protect default branch`, and delete it or set its enforcement to Disabled. From your own terminal:

```bash
gh api repos/OWNER/REPO/rulesets --jq '.[] | "\(.id) \(.name)"'
gh api -X DELETE repos/OWNER/REPO/rulesets/ID
```

The kit's `bash-guard` refuses that second command inside Claude Code (rule `gh.ruleset-write`): only you change rulesets and branch protection.
