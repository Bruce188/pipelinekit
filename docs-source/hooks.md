---
diataxis: reference
---

# Hooks and rule ids

This page lists the permission rules, guard hooks and git hooks that pipelinekit v0.1.0 installs, and the rule id of every refusal.

## Guard hooks and permissions

The installer merges `claude/config/settings.template.json` into `~/.claude/settings.json`. The hook scripts live in `~/.claude/hooks/`.

| Piece | Where | What it does |
|------|-------|--------------|
| `permissions.deny` | settings | Claude can't read or edit `.env*` (not `.env.example`), keys, `~/.ssh`, `~/.aws`, `~/.kube/config`, `~/.config/gh/hosts.yml`, credentials files, and serena's `serena_repl` tool, which runs Python outside `bash-guard.py` and the sandbox. Holds in bypass mode |
| `permissions.ask` | settings | Prompts before editing Claude settings/hooks (in the kit's `CLAUDE_HOME`) or `~/.gitconfig`, and before `reset --hard`, `clean -f`, force push, `branch -D`, `checkout/restore .`, `gh pr merge --admin`. Prompts in bypass mode too |
| `bash-guard.py` | PreToolUse `Bash`, one entry for every command | Blocks pushes to other remotes or main, remote changes, global git config writes, hook bypasses (`--no-verify` or a prefix git takes of it, `core.hooksPath`, a git alias, include or config value that hides one, `HOME` or `GIT_CONFIG_*` changed for git), commits made without `git commit`, staging `config/never-stage.txt` paths or bulk staging, sensitive docker mounts, `curl \| sh`, and `gh api` writes to branch refs, rulesets and branch protection (checked by `ghguard.py`, which `bash-guard.py` loads for a `gh` command), and a pull request merged other than through `ship.py merge`: `gh pr merge` in any form, or the merge API through `gh api`, curl or wget (checked by `mergeguard.py`). Asks before a force push to any branch, `docker --privileged` and DROP/TRUNCATE. Warns on waiting loops |
| `block-bare-repo-markers.py` | PreToolUse `Edit\|Write` | Blocks assembling a bare git repo (HEAD + config/objects/refs) in the working directory or one level down. Checks judge loop stop reports for missing follow-up issues |
| `post-edit-format.py` | PostToolUse `Edit\|Write` | Runs the project's own prettier on ts/js/json/yaml |
| `session-check.py` | SessionStart `startup`, `resume` | On startup, a quick self-check: silent when healthy, else a line naming `/kit`. Also the [`/garden` reminder](skills.html#gardening-a-project). When something waits in the checkout, one more line counts the judge loops that stopped for you, the loops on hold (kept waiting for their judges or a usage reset, `loop.py wait`), the items waiting for your answer (open `owner:` items, unanswered `Q:` lines in `questions.md`) and the branches whose last ship round failed (`openwork.py`); a count that runs out of time says what it found so far and that more may wait; `PIPELINEKIT_OPEN_WORK=0` turns that line off. On resume, a note to Claude on finished [side sessions](sessions.html). Never blocks. `PIPELINEKIT_SESSION_CHECK=0` switches it all off |

`bash-guard.py` has a single entry without an `if` pattern. Claude Code matches a pattern such as `Bash(git *)` only against the commands it can read itself, so it misses one inside `bash -c`, `sh -c`, `eval` or `find -exec`, or a program named by its path. The hook reads the whole command and runs every group of rules on it, so a command gets one answer and at most one line in the event log. A command that names nothing the rules are about, such as `ls`, passes before it is parsed. An installation from before this change had 15 entries; the next run of the installer replaces them with this one.

A command name known only at run time, such as `$X`, is refused, unless the line itself shows what it is: `$HOME/bin/tool`, or a variable the line sets once to a plain word (`PY=.venv/bin/python; $PY x.py`), when the line names no program the rules are about.

<details markdown="1">
<summary>How deny and ask behave in bypassPermissions mode</summary>

- `permissions.deny` blocks in every mode, bypass included. Rules are evaluated deny, then ask, then allow.
- Explicit `permissions.ask` rules still prompt in bypass mode. `allow` rules have no effect there.
- Bypass mode does not prompt for the built-in protected paths (`.git`, `.claude`, `.gitconfig`), so the template adds explicit `ask` rules for Claude's settings, hooks, git hooks and config, `~/.gitconfig` and `.git/hooks/**`.
- A hook that exits 2 blocks in every mode. Destructive git commands use native ask rules rather than hook asks.
- Read/Edit deny rules also stop `cat`, `head`, `sed`, `tee` and redirects in Bash, but not `python -c open(...)` or MCP tools. Only the sandbox closes that.
- `.env.example`, `.env.sample` and `.env.template` are carved out with `!` rules. Outside the current directory only an exact `.env` is denied.

</details>

### What bash-guard.py does not see

`bash-guard.py` stops mistakes. It is not a sandbox: someone who hides a command on purpose gets past it. The git hooks and branch protection on the server cover what it misses.

It reads the command line, not what the programs on it do. On that line it also checks:

- the text of `bash -c`, `rbash -c`, `eval` and `trap`, and the code the line writes to a shell's stdin (a here-document, a here-string, `echo` or `printf` piped into it)
- a shell alias (`alias` or `BASH_ALIASES[name]=`) and a git alias, including a chain where a trailing space or tab in a shell alias makes Bash expand the next word. The guard follows directory changes, `-C`, `--git-dir` and `GIT_DIR` to look up git aliases. When the repository is unknown, it accepts git commands, installed `git-<name>` programs and aliases it can resolve and check
- Bash 5.3 command substitutions such as `${ cmd; }`, and the config variables a function or alias passes to git
- what `xargs`, `find -exec`, `parallel`, `git bisect run`, `git submodule foreach`, `git rebase --exec` and `git difftool --extcmd` run
- the pager in `git grep -O`, filters in `git filter-branch`, and the commands given to `--upload-pack`, `push --receive-pack` or `push --exec`
- the commands git takes from its config (including `--config-env`) or from `GIT_EDITOR`, `GIT_SEQUENCE_EDITOR`, `EDITOR`, `VISUAL`, `GIT_PAGER`, `PAGER`, `GIT_EXTERNAL_DIFF`, `GIT_SSH_COMMAND`, `GIT_SSH` and `GIT_ASKPASS`
- a program of git's exec path, such as `/usr/lib/git-core/git-push`, as the git command it is

It does not see:

- the content of a script file (`bash deploy.sh`, `npm run release`)
- code for another interpreter (`python3 -c`, `node -e`), except a pull request merge in it
- a value made at run time, except as a command name, a git subcommand, a path of `git add` or `git update-index --add`, or an argument of a git command that runs hooks or pushes. Those are refused unless the value is a single word for an option such as `-m`. Even quoted, `"$@"` and `"${A[@]}"` can supply more words. The guard checks lists set on the line and refuses lists it cannot resolve. The guard still needs to see commands, remote destinations and pathspec files
- the contents of an unquoted `$M` after `-m` when the command line does not set `M`. For a value assigned on the line, including by a `for` list or `read` with a here-string, the guard checks the words that splitting on `IFS` and wildcard expansion can add. Quote `"$M"` to pass one message
- text that another program runs: `busybox sh -c`, `ssh HOST CMD`, `npx -c`, `tmux`, `at`, `make`
- the callbacks of `mapfile -C` and `complete -C`

### The never-stage list

`config/never-stage.txt` is the single list of paths that must not be committed. It is gitignore-style, with `!` negation, and covers env files, credentials, keys, and the local `docs/` workflow notes. A pattern ending in `/` matches a directory, including a nested repository staged as a gitlink. Two layers hold it:

- `bash-guard.py` refuses Claude's `git add` of a listed path (also with `-f`), a `git update-index --add` or `--cacheinfo` of one, and a `git commit -a` or `git commit <path>` that would stage one (`[git.never-stage]`).
- The global `pre-commit` git hook refuses any commit that adds or changes a listed path, however it was staged: from a terminal, by a tool that does not go through Claude Code, or earlier, so that it is already in the index (`[pre-commit.never-stage]`). The refusal names each path and the pattern it matches, and ends with a `Next: git reset -q -- <path>` line (`:/<path>` in a subfolder, as for a secret gitleaks finds); the files stay on disk. A commit that removes a tracked listed path goes through. When the hook cannot read the list it warns, records `[pre-commit.never-stage-failed]` and lets the commit through, as the file size check does; `/kit` reports the missing list. A `git merge` without conflicts runs `pre-merge-commit` instead, which refuses the same paths in what the merge brings in and leaves the merge unfinished, with a `Next: git merge --abort` line. Git runs neither hook for rebase, cherry-pick, revert, am or stash.

Both layers ignore case when `core.ignorecase` is true, so `.ENV` counts as `.env`. Git commonly enables this setting on Windows and macOS. The guard also honors `git -c core.ignorecase=true` for a single command.

Edit the copy in `~/.claude/config/` to change it for your machine. The installer overwrites that copy on the next run, so put changes you want to keep in the repo's `claude/config/never-stage.txt`.

## Git hooks

`claude/git-hooks/` is installed to `~/.claude/git-hooks` and, if you agree, set as the global `core.hooksPath`. Each hook runs the repository's own `.git/hooks/<name>` or `.githooks/<name>` afterwards. `pre-merge-commit` runs `.githooks/pre-merge-commit` only when it is the executable file the current commit has: the merge has already written the incoming files, so a merge never runs a hook it brings in. The hook or its folder may be a symbolic link within the repository. Each link and the executable it leads to must match the current commit.

| Hook | What it does |
|------|--------------|
| `commit-msg` | Conventional commits (`feat fix refactor docs test chore perf style build ci revert`, scopes, `!`). Rejects wip (outside `.claude/worktrees/`), AI attribution and emoji. Lets `Merge`, `Revert "`, `fixup!`/`squash!`/`amend!` through |
| `pre-commit` | Refuses a commit that adds or changes a path on the [never-stage list](#the-never-stage-list). Then a `gitleaks` scan of staged changes. Warns and allows if gitleaks is missing. `PIPELINEKIT_ALLOW_SECRET=1` lets one commit through a finding or a failed scan; the scan still runs. Then the [file size limit](#file-size-limit) |
| `pre-merge-commit` | Run by `git merge` before it records a merge it made without conflicts, which skips `pre-commit`: the same never-stage list (through `bash-guard.py pre-merge-commit`), the same `gitleaks` scan of what the merge brings in, with the same `PIPELINEKIT_ALLOW_SECRET=1` override for one merge, and the same [file size limit](#file-size-limit) on the merged files. A refused merge is left unfinished. `git merge --no-verify` skips it, as `git commit --no-verify` skips `pre-commit` |
| `pre-push` | Refuses pushes to `main`/`master`. `ALLOW_MAIN_PUSH=1` overrides (humans only; bash-guard refuses it for Claude). On a GitHub remote, also refuses a push whose new tip holds the head of an open pull request into the pushed branch, which GitHub would close as merged; skipped, and says so, when `gh` is missing or fails, or the remote is an ssh alias that does not resolve to GitHub. `ALLOW_PR_MERGE_PUSH=1` overrides (humans only; bash-guard refuses it for Claude) |

On a merge, including one finished with `git commit`, gitleaks checks both the staged changes and incoming commits on no remote-tracking branch. If Git cannot name the commits, the hook warns and checks the staged changes. Remove any secret from the branch's history before merging again.

Both hooks use `HEAD`'s `.gitleaks.toml` and `.gitleaksignore` for merges, except for files merged unchanged from an [origin base](file-size.html#how-merges-count-existing-files). An ordinary commit uses the working tree. A user-set `GITLEAKS_CONFIG` still takes precedence.

Both secret scans request a plain staged diff with standard prefixes and Git's default large-file threshold. Other command-line settings stay in effect. On Git 2.43 and later the scans use an empty tree for attributes, so a repository's `.gitattributes` cannot hide text by marking a file binary or selecting a text converter. Git still skips binary content and honors local attributes in `.git/info/attributes`.

A repo with its own local `core.hooksPath` (husky, the pre-commit framework, or a manual setting) bypasses these. Run `git config --show-origin core.hooksPath` inside it to check.

### File size limit

`pre-commit` and `pre-merge-commit` refuse a commit or a merge that adds a hand-written file over 1,500 lines or 50,000 bytes, or takes one past that. A merge treats a file as new if the current branch lacks it, including under its old name. An existing file over the limit in any parent only warns. Files merged unchanged from a [base branch](file-size.html#how-merges-count-existing-files) also only warn. The secret scan still runs. The size check leaves out generated, vendored, lock and data files, and the project and designer files an IDE writes. [File size limit](file-size.html) says what is counted, which files are exempt by default and how a project exempts more.

## Rule ids and the event log

Every refusal names the id of its rule in square brackets and ends with one `Next:` line that names the step to take:

```text
BLOCKED: git commit --no-verify skips the git hooks [git.no-verify]
Next: run the command without --no-verify or -n, and fix what the hook reports.
```

A `/kit` run that finds a problem ends the same way, after its `Repair:` line. A warning or a question (an ask) has no `Next:` line. The hooks also record each block, ask, override, warning and error in an event log, and `/kit` reads it back under Activity (see [Self-check](self-check.html)).

The log is `~/.local/state/pipelinekit/events.jsonl`. `$XDG_STATE_HOME` moves it, and `PIPELINEKIT_STATE_DIR` names the directory. One line per event holds the time, the hook, the kind, the rule id, the hook's reason and, when known, the session and the working directory. The command text is never written. A reason can name the path, the branch or the name of the remote it is about. A push to a URL is recorded without the URL, and what a URL in any other reason can carry as a secret is removed first: a user and a password, also a password that holds a `/`, a query string and a fragment, also written as `%3F` and `%23`, and path parameters such as `;tok=`. Control and direction characters go too, and so do letters that draw as nothing (the Hangul fillers, the Mongolian vowel separator, the blank Braille pattern). A session or working directory that is not a string is stored empty. The `commit-msg.emoji` reason does not name the emoji it found, so it is printed and logged the same under any locale. Only you can read the file (mode 600) and open its directory (mode 700); a log or a directory made before with a wider mode is narrowed to that, unless the directory is shared or holds other files. A leading `~` in either variable is expanded, and a relative path is not used, so the log never lands below the directory a hook runs in. At 1 MB the log moves to `events.jsonl.1`, so there are never more than two files. When it cannot be moved (a read-only directory, or something else at `events.jsonl.1`), it takes events until it holds 4 MB, and `/kit` warns about it. `PIPELINEKIT_LOG=0` switches the log off. A log that cannot be written never changes what a hook decides.

| Rule id | Hook | Kind | When |
|---------|------|------|------|
| `parse.unparsable` | `bash-guard` | block | The command could not be parsed, for example unbalanced quotes, or it holds a NUL character or an unpaired surrogate or nests more than 100 levels deep, or a command name, git subcommand, git setting or argument of a git command that runs hooks or pushes (except for option values the guard need not inspect, such as the message after `-m`) that is only known at run time, also one that `xargs`, `find -exec` or `parallel` adds, or a shell alias set in a way that does not show its text, or a `gh api` call the `gh` group cannot read in full (a flag before `api`, an endpoint, method or GraphQL query known only at run time, words `xargs` adds); for the merge rule, code fed to a shell that is made at run time (a printf format, `$(...)`, `base64 -d`, an unquoted heredoc with `$`), a gh command word with a glob or one `xargs` fills in, `gh alias import`, a write to gh's `config.yml` other than through `gh alias set`, and a curl or wget call to GitHub's API whose URL or body is known only at run time |
| `git.no-verify` | `bash-guard` | block | `--no-verify` or a prefix git takes of it (`--no-ver`), or `git commit -n`, also inside a git alias |
| `git.hookspath-option` | `bash-guard` | block | `git -c core.hooksPath=...` |
| `git.config-hookspath` | `bash-guard` | block | Changing `core.hooksPath`, also through a `GIT_CONFIG_*` variable or a git alias |
| `git.config-global` | `bash-guard` | block | A write with `git config --global` or `--system` |
| `git.config-environment` | `bash-guard` | block | `HOME`, `XDG_CONFIG_HOME` or a `GIT_CONFIG_*` variable set or changed in a command that runs git, or git run under `env -i`, `exec -c`, `sudo` or `su`: git would read another config |
| `git.config-indirect` | `bash-guard` | block | What git would run cannot be seen: an alias that runs a shell command (`!`) or is read from a variable, writing one that hides `core.hooksPath` in a `-c` or `--config-env` option or has an `--exec-path`, an `include` setting, `git config --edit` or `--rename-section`, aliases nested too deeply |
| `git.override-variable` | `bash-guard` | block | Setting a human-only override of the git hooks (`ALLOW_MAIN_PUSH`, `ALLOW_PR_MERGE_PUSH` or `PIPELINEKIT_ALLOW_SECRET`), also through a builtin, arithmetic or `${NAME:=...}`, naming one anywhere in a command that runs git (the message of a commit may), or setting a variable by a computed name on a line that runs git or contains an override name or prefix such as `ALLOW_MAIN_` |
| `git.remote-change` | `bash-guard` | block | `git remote add` or `git remote set-url` |
| `git.push-remote` | `bash-guard` | block | A push to a remote other than `origin`, or one that a `-c` or `--config-env` setting (`remote.origin.pushurl`, `url.<x>.insteadOf`, `remote.pushDefault`, ...) sends elsewhere; `git send-pack` and `git http-push`, which skip the `pre-push` hook |
| `git.push-protected` | `bash-guard` | block | A direct push to `main` or `master`, or one that deletes it (`:main`, `--delete main`) |
| `git.push-all` | `bash-guard` | block | `git push --all`, `--mirror` or `--branches`, or a refspec with a wildcard or a bare `:`, or, set with `-c` or written with `git config`, `push.default=matching`, a true `remote.<name>.mirror`, or a `remote.<name>.push` refspec with `+`, a wildcard, a bare `:` or main/master as its target |
| `git.force-push` | `bash-guard` | ask | A force push to any branch: `-f` in any option group (`-uf`), `--force`, `--force-with-lease`, `--force-if-includes` or a `+` refspec, also after `git -C` or through an alias |
| `git.hookless-commit` | `bash-guard` | block | `git commit-tree` or `git fast-import`, which make commits without the git hooks |
| `git.never-stage` | `bash-guard` | block | Staging a path on the never-stage list, also through `git commit -a`, `git commit <path>` or `git update-index` |
| `git.never-stage-missing` | `bash-guard` | block | The never-stage list is missing or is not a regular file (a named pipe, for example), so nothing is staged |
| `git.bulk-staging` | `bash-guard` | block | `git add -A`, `git add .`, `git commit -a` and other bulk staging |
| `git.add-expansion` | `bash-guard` | block | A path of `git add`, `git update-index --add` or `--cacheinfo` with `$` or a backtick in it |
| `git.pathspec-file` | `bash-guard` | block | `--pathspec-from-file` on `git add` or `git commit`, and `git update-index --stdin` or `--index-info` |
| `docker.mount-sensitive` | `bash-guard` | block | A mount of a sensitive host path such as `/etc` |
| `docker.mount-variable` | `bash-guard` | block | A mount source with an unresolved variable |
| `docker.privileged` | `bash-guard` | ask | `docker run --privileged` |
| `fetch.pipe-to-shell` | `bash-guard` | block | A download piped into a shell or interpreter |
| `fetch.substitution` | `bash-guard` | block | Downloaded code run through substitution, as in `bash -c "$(curl ...)"` |
| `fetch.process-substitution` | `bash-guard` | block | Downloaded code run through process substitution, as in `bash <(curl ...)` |
| `sql.destructive` | `bash-guard` | ask | `DROP` or `TRUNCATE` sent to a database client |
| `gh.refs-write` | `bash-guard` | block | `gh api` that creates, moves or deletes a git ref (`git/refs` also written `git%2Frefs` or `git//refs`, as for the paths of the three rows below, with `-X`/`--method` PATCH, PUT, POST or DELETE, or fields that make it a POST), or a GraphQL `createRef`, `updateRef(s)` or `deleteRef` mutation: a branch moved past the git hooks and the push rules |
| `gh.ruleset-write` | `bash-guard` | block | `gh api` that creates, changes or deletes a ruleset (`rulesets`, of a repository or an organization), or a GraphQL ruleset mutation |
| `gh.protection-write` | `bash-guard` | block | `gh api` that changes or removes classic branch protection (`branches/<branch>/protection` and below), or a GraphQL branch protection rule mutation |
| `gh.pr-merge` | `bash-guard` | block | `gh pr merge` in any form, `--auto` and `--admin` included; any `gh api` call to `pulls/<n>/merge`, including GET, or a write to `merges`; a GraphQL `mergePullRequest`, `enablePullRequestAutoMerge`, `enqueuePullRequest` or `mergeBranch` mutation; a gh alias that merges or leaves its subcommand open (`pr`, `api $1`), set now or read from gh's `config.yml`; any of these in code a shell or interpreter reads from stdin, `/dev/stdin`, `/dev/fd/N` or `<(...)` or is given with `-c` or `-e`, in text git runs (`-c` values, `git config`, `rebase --exec`, `bisect run`, `submodule foreach`, `GIT_EDITOR`), in a shell alias, in awk or sed code that runs commands, after a wrapper the guard does not know (`uv run gh ...`), or in a file the same command writes and then runs. `gh alias import` is refused as `parse.unparsable`. To check merge status, use `gh api repos/<o>/<r>/pulls/<n> --jq .merged`. A pull request merges only through `ship.py merge`, which runs the merge checks first; a push that would merge one is `pre-push.pr-merged-by-push` |
| `fetch.pr-merge` | `bash-guard` | block | curl or wget sent to the same merge endpoints, or with the same mutations |
| `wait.poll-loop` | `bash-guard` | warn | A waiting loop: a `while`/`until` loop that sleeps, spins idle on a command or breaks out of `while true`/`until false`, or a `for` loop that sleeps and breaks. The command runs |
| `bare-repo.marker` | `block-bare-repo-markers` | block | A file that would complete a bare git repository |
| `loop.report` | `block-bare-repo-markers` | block | A judge loop stop report written before the loop passes its checks or missing a follow-up issue number |
| `input.invalid` | `bash-guard`, `block-bare-repo-markers` | error | The hook got input it could not read |
| `internal.crash` | `bash-guard`, `block-bare-repo-markers` | error | The hook itself failed, so the command was not checked |
| `session-check.timeout` | `session-check` | error | The session-start check took longer than 4 seconds and was dropped |
| `session-check.failed` | `session-check` | error | The session-start check could not run: `check.py` is missing, gave no report or printed more than 1 MB; or the open-work count failed, or had no time left after the install check |
| `session-check.late` | `session-check` | warn | The open-work count was cut short (out of time, too much to read, or more loop folders or ship records than it reads); its line said what it found and that more may wait |
| `session-check.stopped` | `session-check` | error | The session-start hook was ended from outside with SIGTERM, SIGHUP or SIGINT before the check finished; it ended the check first |
| `commit-msg.format` | `commit-msg` | block | The subject is not a conventional commit |
| `commit-msg.subject-length` | `commit-msg` | block | The subject is longer than 100 characters |
| `commit-msg.wip` | `commit-msg` | block | A wip commit outside `.claude/worktrees/` |
| `commit-msg.ai-attribution` | `commit-msg` | block | An AI attribution line in the message |
| `commit-msg.emoji` | `commit-msg` | block | An emoji in the message |
| `commit-msg.check-failed` | `commit-msg` | error | The message could not be checked, because `python3` is missing or failed; the commit is refused. Nothing is logged without `python3` |
| `pre-commit.never-stage` | `pre-commit`, `pre-merge-commit` | block | The commit, or a merge without conflicts, adds or changes a path on the never-stage list, however it was staged |
| `pre-commit.never-stage-failed` | `pre-commit`, `pre-merge-commit` | error | The never-stage check failed, for example because the list is missing, so staged or merged paths were not checked |
| `pre-commit.missing` | `pre-merge-commit` | error | The kit's shared `pre-commit` hook is missing or unreadable, so the merge is refused |
| `pre-commit.secret` | `pre-commit`, `pre-merge-commit` | block | gitleaks found a secret in the staged changes or in what a merge brings in |
| `pre-commit.gitleaks-failed` | `pre-commit`, `pre-merge-commit` | error | gitleaks itself failed |
| `pre-commit.allow-secret` | `pre-commit`, `pre-merge-commit` | override | `PIPELINEKIT_ALLOW_SECRET=1` let a finding or a failed scan through. A clean scan logs nothing |
| `pre-commit.file-size` | `pre-commit`, `pre-merge-commit` | block | The commit or merge adds a file over the [file size limit](file-size.html) or takes one past it |
| `pre-commit.file-size-over` | `pre-commit`, `pre-merge-commit` | warning, not logged | An existing file was already over the limit in a parent, or a merge brings in a file unchanged from a base branch |
| `pre-commit.file-size-failed` | `pre-commit`, `pre-merge-commit` | error | The file size check failed, so file sizes were not checked |
| `pre-push.protected-branch` | `pre-push` | block | A push to `main` or `master` |
| `pre-push.allow-main` | `pre-push` | override | `ALLOW_MAIN_PUSH=1` let such a push through |
| `pre-push.pr-merged-by-push` | `pre-push` | block | The new tip of a pushed branch holds the head of an open pull request into it, so GitHub would close that pull request as merged |
| `pre-push.allow-pr-merge` | `pre-push` | override | `ALLOW_PR_MERGE_PUSH=1` let such a push through |
| `pre-push.pr-check-skipped` | `pre-push` | error | `gh` failed or did not answer, or a branch has more open pull requests into it than the check reads, or the check itself failed or could not run, so they were not all checked; the push goes on unless a branch checked before holds an open pull request's head |

With `ask`, Claude Code prompts you instead of refusing. `warning, not logged` means the hook prints a warning and lets the commit or merge go on. `override` means a human-only variable let something through. `error` means the hook could not do its job: a guard hook then refuses the command or commit, while the session-start check, the file size check and the open pull request check of `pre-push` step aside and let it through.

