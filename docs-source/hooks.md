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
| `permissions.ask` | settings | Prompts before editing Claude settings/hooks (in the kit's `CLAUDE_HOME`) or `~/.gitconfig`, and before `reset --hard`, `clean -f`, force push, `branch -D`, `checkout/restore .`. Prompts in bypass mode too. `gh pr merge --admin` is on the list as well, but `bash-guard.py` refuses it first |
| `bash-guard.py` | PreToolUse `Bash`, one entry for every command | Blocks pushes to other remotes or main, remote changes, global git config writes, hook bypasses (`--no-verify` or a prefix git takes of it, `core.hooksPath`, a git alias, include or config value that hides one, `HOME` or `GIT_CONFIG_*` changed for git), commits made without `git commit`, staging `config/never-stage.txt` paths or bulk staging, sensitive docker mounts, `curl \| sh`, and `gh api` writes to branch refs, rulesets and branch protection (checked by `ghguard.py`, which `mergeguard.py` loads as well), and a pull request merged other than through `ship.py merge`: `gh pr merge` in any form, or the merge API through `gh api`, curl or wget (checked by `mergeguard.py`). Asks before a force push to any branch, `docker --privileged` and DROP/TRUNCATE. Warns on waiting loops |
| `block-bare-repo-markers.py` | PreToolUse `Edit\|Write` | Blocks assembling a bare git repo (HEAD + config/objects/refs) in the working directory or one level down. Checks judge loop stop reports for missing follow-up issues |
| `post-edit-format.py` | PostToolUse `Edit\|Write` | Runs the project's own prettier on ts/tsx/js/jsx/json/yaml/yml: `node_modules/.bin/prettier` beside the nearest `package.json` upward. Files under `node_modules`, `.git`, `dist` and `build` are left alone. Without a local prettier, or after 5 s, the file stays as written and nothing is printed; the 5 s limit is in the event log (`format.timeout`). Prettier is not run when another user owns it, the project folder, `node_modules` or `.bin`, or when one of those folders can be written by anyone; that is in the event log too ([`format.untrusted`](#when-prettier-is-not-trusted)) |
| `session-check.py` | SessionStart `startup`, `resume` | On startup, a quick self-check: silent when healthy, else a line naming `/kit`. Also the [`/garden` reminder](skills.html#gardening-a-project). When something waits in the checkout, one more line counts the judge loops that stopped for you, the loops on hold (kept waiting for their judges or a usage reset, `loop.py wait`), the items waiting for your answer (open `owner:` items, unanswered `Q:` lines in `questions.md`) and the branches whose last ship round failed (`openwork.py`); a count that runs out of time says what it found so far and that more may wait; `PIPELINEKIT_OPEN_WORK=0` turns that line off. On resume, a note to Claude on finished [side sessions](sessions.html). Never blocks. `PIPELINEKIT_SESSION_CHECK=0` switches it all off |

`bash-guard.py` has a single entry without an `if` pattern. Claude Code matches a pattern such as `Bash(git *)` only against the commands it can read itself, so it misses one inside `bash -c`, `sh -c`, `eval` or `find -exec`, or a program named by its path. The hook reads the whole command and runs every group of rules on it, so a command gets one answer and at most one line in the event log. A command that names nothing the rules are about, such as `ls`, passes before it is parsed. An installation from before this change had 13 entries, all with an `if`; the next run of the installer replaces them with this one.

The hook adds its own time to every Bash command. Measured on a busy 20-core Linux machine, where starting Python alone took 0.04 seconds: about 0.1 seconds for a command that passes before it is parsed (`ls`), and 0.2 to 0.25 for one that is read in full (`ls | wc -l`, `git status`, `gh pr view 5`). Up to 0.07 of that goes into compiling the guard's files, as it keeps no compiled copy: such a copy would be a file that changes what the guard does and that no check looks at. A test holds the median under 2 seconds.

A command name known only at run time, such as `$X`, is refused, unless the line itself shows what it is: `$HOME/bin/tool`, or a variable the line sets once to a plain word (`PY=.venv/bin/python; $PY x.py`), when the line names no program the rules are about. A quoted path such as `"$VENV/bin/python"` also works beside `git status`. A wildcard that could name git is refused even when it matches a single file today.

<details markdown="1">
<summary>How deny and ask behave in bypassPermissions mode</summary>

- `permissions.deny` blocks in every mode, bypass included. Rules are evaluated deny, then ask, then allow.
- Explicit `permissions.ask` rules still prompt in bypass mode. `allow` rules have no effect there.
- Bypass mode does not prompt for the built-in protected paths (`.git`, `.claude`, `.gitconfig`), so the template adds explicit `ask` rules for Claude's settings, hooks, git hooks and config, `~/.gitconfig` and `.git/hooks/**`.
- A hook that exits 2 blocks in every mode. Destructive git commands use native ask rules rather than hook asks; a force push is asked about by `bash-guard.py` as well (`git.force-push`).
- Read/Edit deny rules also stop `cat`, `head`, `sed`, `tee` and redirects in Bash, but not `python -c open(...)` or MCP tools. Only the sandbox closes that.
- `.env.example`, `.env.sample` and `.env.template` are carved out with `!` rules. Outside the current directory only an exact `.env` is denied.

</details>

### When prettier is not trusted

`post-edit-format.py` runs prettier only when you or root own `node_modules/.bin/prettier`, `.bin`, `node_modules` and the project folder, and not everyone can write to those folders. Otherwise someone else could have put the program there. The `format.untrusted` event names the path that failed and why. Two ordinary set-ups run into it:

- A container that runs as root over a checkout owned by another user, such as uid 1000: run the container as that user (`docker run --user 1000`, or `remoteUser` in a dev container).
- A checkout on a Windows drive under WSL, where every folder shows mode 0777: keep the checkout in the Linux file system, or put `options = "metadata,umask=022"` under `[automount]` in `/etc/wsl.conf` and run `wsl --shutdown`.

For a checkout that several accounts share, take the write permission for everyone off the folder the event names, or install the packages from your own account.

### What bash-guard.py checks

The entry script lets simple commands through before loading `guardcore.py`.
If the full checks are needed and cannot load, the guard refuses the command.

`bash-guard.py` reads the command line, not what the programs on it do. A command it cannot parse is refused: unbalanced quotes, a NUL character, an unpaired surrogate, or more than 100 levels of nesting. On the line it also checks:

- the text of `bash -c`, `rbash -c`, `eval` and `trap`, and the code the line writes to a shell's stdin (a here-document, a here-string, `echo` or `printf` piped into it)
- a shell alias (`alias` or `BASH_ALIASES[name]=`) and a git alias, including a chain where a trailing space or tab in a shell alias makes Bash expand the next word. The guard follows directory changes, `-C`, `--git-dir` and `GIT_DIR` to look up git aliases. When the repository is unknown, it accepts git commands, installed `git-<name>` programs and aliases it can resolve and check
- Bash 5.3 command substitutions such as `${ cmd; }`, and the config variables a function or alias passes to git
- commands passed to `mapfile -C`, `complete -C`, `compgen -C`, `ssh`, common tmux commands and runners such as `busybox sh`, `firejail` and `uv run`, plus code on the line supplied to `at` and recipes supplied to `make -f -`
- what `xargs`, `find -exec`, `parallel`, `git bisect run`, `git submodule foreach`, `git rebase --exec` and `git difftool --extcmd` run
- the pager in `git grep -O`, filters in `git filter-branch`, and the commands given to `--upload-pack`, `push --receive-pack` or `push --exec`
- the commands git takes from its config (including `--config-env`) or from `GIT_EDITOR`, `GIT_SEQUENCE_EDITOR`, `EDITOR`, `VISUAL`, `GIT_PAGER`, `PAGER`, `GIT_EXTERNAL_DIFF`, `GIT_SSH_COMMAND`, `GIT_SSH` and `GIT_ASKPASS`
- a program of git's exec path, such as `/usr/lib/git-core/git-push`, as the git command it is

A `git push` that names no remote goes where git's config says: `branch.<name>.pushRemote`, `remote.pushDefault`, `branch.<name>.remote`, else the only remote there is, else `origin`. The guard looks that up, with what `-c` on the same command changes, and refuses every remote but `origin`. A branch that tracks a local branch (`.`) pushes within the repository, which is accepted. With `push.default` set to `upstream`, the branch a push reaches is the one the local branch tracks, and `main` and `master` stay refused. For a plain push the guard also checks saved mirror settings, every configured push refspec and the matching mode of `push.default`. If it cannot read the configuration it refuses the plain push.

A part of a command that decides what git does must be written out. A command name, a git subcommand, the name of a git setting, the text of a shell alias, a path to stage and an argument of a git command that runs hooks or pushes are refused when only the shell, `xargs`, `find -exec` or `parallel` fills them in at run time:

| Refused | Accepted |
|---------|----------|
| `git push origin $(git branch --show-current)` | `git push origin feat/x` |
| `git commit $X` | `git commit -m "$M"` |
| `git commit -m "$@"` | `git commit -m "$1"` |
| `git ls-files -o \| xargs git add` | `git add src/app.ts` |
| `$GIT status` | `git status` |

A command substitution without quotes can add options. Use `git commit -m "$(cat message)"`. The literal word after `git commit -m` counts as a message even when it reads `--no-verify`. A path supplied after `--` still has to pass the never-stage check.

The value of an option such as `-m` may come from a variable, when it is one word: put it in quotes. That does not go for a value that names a command, a remote or a pathspec file. `"$@"` and `"${A[@]}"` can be more words, so the guard checks a list set on the same line and refuses any other.

### Merges and GitHub writes

A pull request merges only through `ship.py merge`, which runs the [merge checks](shipping.html) first. The guard refuses every other way typed into the Bash tool (`gh.pr-merge`, and `fetch.pr-merge` for curl and wget):

- `gh pr merge` in any form, `--auto` and `--admin` included. Only `gh pr merge --help` and `gh pr merge -h` pass
- a `gh api` call to `pulls/<n>/merge`, also a GET, or a write to `merges`
- the GraphQL mutations `mergePullRequest`, `enablePullRequestAutoMerge`, `enqueuePullRequest` and `mergeBranch`
- a gh alias that merges or leaves its subcommand open (`pr`, `api $1`), whether the command sets it or gh's `config.yml` holds it
- any of these in code a shell or interpreter gets from stdin, `<(...)`, `-c`, `-e` (including Lua) or PHP’s `-r`, in a command git runs, in a shell alias, in awk or sed code that runs commands, after a wrapper, or in a file the same command writes and then runs

An unreadable gh alias file or one over 1 MiB, and curl config options
(`-K`, `--config`), can trigger `parse.unparsable`. See the
[limits of merge checks](components.html#limits-of-merge-checks).

A standalone Python `print` of a literal string in `-c` or a here-document can mention `gh pr merge`. Direct redirects and `tee` writes to gh’s `config.yml` are refused because they can install an alias.

To see whether a pull request is merged:

```bash
gh api repos/OWNER/REPO/pulls/NUMBER --jq .merged
```

Some calls to GitHub are refused as `parse.unparsable`, because the part that decides whether they write is known only at run time:

- an unquoted variable as an argument of `gh api` (`gh api $E`), as it can expand to options. Even quoted, `$@` and `${ARGS[@]}` can supply multiple options and are refused. A quoted scalar endpoint of a read passes (`gh api "$E"`)
- a write whose endpoint or method is a variable, and a GraphQL query from a file or a variable. A query written out may take its variables from the command line (`-F number="$N"`)
- a curl or wget call to GitHub's API with options from a variable (`curl $OPTS ...`), or a write to a URL from one. A read with a variable in the path passes
- a gh command word with a wildcard, or one that `xargs` fills in
- code fed to a shell that is made at run time, such as `base64 -d` piped into `bash`
- `gh alias import`, and a gh command the guard does not know after `GH_CONFIG_DIR` or `XDG_CONFIG_HOME` changed on the line, as either can bring in an alias

Writes past the git hooks are refused too: `gh.refs-write`, `gh.ruleset-write` and `gh.protection-write` in the [list of rules](#rule-ids-and-the-event-log).

A merge through a tool that is not Bash, such as one of a GitHub MCP server, is not checked ([#591](https://github.com/bruce188-labs/pipelinekit/issues/591)).

### What it does not see

`bash-guard.py` stops mistakes. It is not a sandbox: someone who hides a command on purpose gets past it. The git hooks and branch protection on the server cover what it misses. It does not see:

- indirect changes to gh’s `config.yml` by a program it runs. The guard reads saved aliases before the line runs and refuses direct writes to the settings file
- the content of a script file (`bash deploy.sh`, `npm run release`)
- code for another interpreter (`python3 -c`, `node -e`), except a pull request merge in it
- where `curl -X PUT "$URL"` sends a write when the line gives no sign of GitHub. Such curl and wget calls pass. The guard checks for a GitHub host, token, `gh auth token`, an API path such as `/graphql` or `/repos/o/r/pulls/5/merge`, and addresses assigned on the line
- which branch a GraphQL `createCommitOnBranch` mutation changes when the guard cannot read the branch name
- a value made at run time anywhere else, such as `git log "$B"`
- the contents of an unquoted `$M` after `-m` when the command line does not set `M`. For a value assigned on the line, including by `printf -v`, a `for` list or `read` with a here-string, the guard checks the words that splitting on `IFS` and wildcard expansion can add. Quote `"$M"` to pass one message
- what an earlier command on the same line changes in the repository: `gh pr checkout 5 && git push` is checked with the branch and the config from before the line
- text that an unrecognized runner such as `npx -c` runs, or recipes in a makefile on disk

### Attribution in pull requests and issues

The `gh` group of `bash-guard.py` checks `gh pr create`, `gh pr edit` and `gh issue create`. It reads `--title` (`-t`), `--body` (`-b`) and the contents of `--body-file` (`-F`). It blocks `Built by`, `Co-Authored-By`, `Generated with` and model signatures such as `Author: Claude Opus`. You can still discuss a model in the description. Keep the builder's name in the loop records.

Write the text literally or save the body in a regular UTF-8 file of at most 1 MiB before running `gh`. The guard also reads a literal body passed with `$(cat <<'EOF' …)`. It refuses unreadable files, standard input (`--body-file -`) and text it can only see at run time, such as `--body "$BODY"`, with `[parse.unparsable]`.

To find earlier pull requests for review, run `python3 scripts/list-pr-attribution.py OWNER/REPO` from the kit checkout with `gh` signed in. It prints one URL per matching body across open, closed and merged pull requests. It makes no edits.

### The never-stage list

`config/never-stage.txt` is the single list of paths that must not be committed. It is gitignore-style, with `!` negation, and covers env files, credentials, keys, and the local `docs/` workflow notes. A pattern ending in `/` matches a directory, including a nested repository staged as a gitlink. Three checks enforce it:

- `bash-guard.py` refuses Claude's `git add` of a listed path (also with `-f`), a `git update-index --add` or `--cacheinfo` of one, and a `git commit -a` or `git commit <path>` that would stage one (`[git.never-stage]`).
- The global `pre-commit` git hook refuses any commit that adds or changes a listed path, however it was staged: from a terminal, by a tool that does not go through Claude Code, or earlier, so that it is already in the index (`[pre-commit.never-stage]`). The refusal names each path and the pattern it matches, and ends with a `Next: git reset -q -- <path>` line (`:/<path>` in a subfolder, as for a secret gitleaks finds); the files stay on disk. A commit that removes a tracked listed path goes through. When the hook cannot read the list it warns, records `[pre-commit.never-stage-failed]` and lets the commit through, as the file size check does; `/kit` reports the missing list. A `git merge` without conflicts runs `pre-merge-commit` instead, which refuses the same paths in what the merge brings in and leaves the merge unfinished, with a `Next: git merge --abort` line. In a merge, also one finished with `git commit`, a listed path that is exactly as on an [origin base](file-size.html#how-merges-count-existing-files) this merge brings in only warns (`[pre-commit.never-stage-base]`); the same file on a branch without that base is refused. Git runs neither hook for rebase, cherry-pick, revert, am or stash.
- `pre-push` refuses a push if any outgoing commit adds or changes a listed path (`[pre-push.never-stage]`). Remove the path from the commit that introduced it. Deleting the file in a later commit leaves the earlier copy in the history you would send.

All three checks ignore case when `core.ignorecase` is true, so `.ENV` counts as `.env`. Git commonly enables this setting on Windows and macOS. The guard also honors `git -c core.ignorecase=true` for a single command.

Edit the copy in `~/.claude/config/` to change it for your machine. The installer overwrites that copy on the next run, so put changes you want to keep in the repo's `claude/config/never-stage.txt`. For a listed file that a repository tracks on purpose, add `!/<path>` at the end of both. The list counts for every repository on the machine: `!/.npmrc` allows that file at the top of each of them, and `!.npmrc` would allow it at any depth.

## Git hooks

`claude/git-hooks/` is installed to `~/.claude/git-hooks` and, if you agree, set as the global `core.hooksPath`. Each hook runs the repository's own `.git/hooks/<name>` or `.githooks/<name>` afterwards. While a merge is recorded, `.githooks/pre-merge-commit`, `.githooks/commit-msg` and, when `git commit` finishes the merge, `.githooks/pre-commit` run only when they are the executable file the current commit has: the merge has already written the incoming files, so a merge never runs a hook it brings in. The hook or its folder may be a symbolic link within the repository. Each link and the executable it leads to must match the current commit.

| Hook | What it does |
|------|--------------|
| `commit-msg` | Conventional commits (`feat fix refactor docs test chore perf style build ci revert`, scopes, `!`). Rejects wip (outside `.claude/worktrees/`), AI attribution and emoji. Lets `Merge`, `Revert "`, `fixup!`/`squash!`/`amend!` through |
| `pre-commit` | Refuses a commit that adds or changes a path on the [never-stage list](#the-never-stage-list). Then a `gitleaks` scan of staged changes. Warns and allows if gitleaks is missing. `PIPELINEKIT_ALLOW_SECRET=1` lets one commit through a finding or a failed scan; the scan still runs. Then the [file size limit](#file-size-limit) |
| `pre-merge-commit` | Run by `git merge` before it records a merge it made without conflicts, which skips `pre-commit`: the same never-stage list (through `bash-guard.py pre-merge-commit`), the same `gitleaks` scan of what the merge brings in, with the same `PIPELINEKIT_ALLOW_SECRET=1` override for one merge, and the same [file size limit](#file-size-limit) on the merged files. A refused merge is left unfinished. `git merge --no-verify` skips it, as `git commit --no-verify` skips `pre-commit` |
| `pre-push` | Checks [outgoing commits](#outgoing-commits) against the never-stage list and scans them for secrets. Refuses pushes to `main`/`master`. `ALLOW_MAIN_PUSH=1` overrides (humans only; bash-guard refuses it for Claude). On a GitHub remote, also refuses a push whose new tip holds the head of an open pull request into the pushed branch, which GitHub would close as merged; skipped, and says so, when `gh` is missing or fails, or the remote is an ssh alias that does not resolve to GitHub. `ALLOW_PR_MERGE_PUSH=1` overrides (humans only; bash-guard refuses it for Claude) |

On a merge, including one finished with `git commit`, gitleaks checks both the staged changes and incoming commits on no remote-tracking branch. If Git cannot name the commits, the hook warns and checks the staged changes. For an incoming merge commit it checks what its conflict resolution changed (Git 2.36 or later; a finding there names the file with `b/` in front). With an older Git, or a merge of three or more parents, the hook warns that this part is not scanned. Remove any secret from the branch's history before merging again. One that is only in the staged changes can be taken out of the file before `git commit` concludes the merge.

Both hooks use `HEAD`'s `.gitleaks.toml` and `.gitleaksignore` for merges, except for files merged unchanged from an [origin base](file-size.html#how-merges-count-existing-files). An ordinary commit uses the working tree. A user-set `GITLEAKS_CONFIG` still takes precedence. A file these rules extend by a relative path (`[extend] path = "config/base.toml"`) comes from the same place. The merge is refused, with `[pre-commit.scan-not-prepared]`, when `HEAD` does not have that file or the path holds `..`.

A line with a `gitleaks:allow` comment is not reported, also when a merge brings that line in. Look for that comment when you review a branch you did not write.

Both secret scans request a plain staged diff with standard prefixes and Git's default large-file threshold. Other command-line settings stay in effect. On Git 2.43 and later the scans use an empty tree for attributes, so a repository's `.gitattributes` cannot hide text by marking a file binary or selecting a text converter. With an older Git, the hook warns and names the text files that attributes hide from the scan, both the staged ones and, on a merge, those in the incoming commits. Git still skips binary content and honors local attributes in `.git/info/attributes`.

A repo with its own local `core.hooksPath` (husky, the pre-commit framework, or a manual setting) bypasses these. Run `git config --show-origin core.hooksPath` inside it to check.

### Outgoing commits

For each updated ref, `pre-push` checks the commits reachable from the new tip that the old remote tip did not contain. For a new branch it leaves out history already known through that remote’s tracking branches. Without those branches it checks back to the root. Deleting a ref sends no commits.

The hook checks file names against the never-stage list and runs `gitleaks` on the changes in those commits. It refuses the push if it cannot check the paths, if the scan fails or if the scan finds a secret. If `gitleaks` is missing, the hook warns and still checks paths. A human can set `PIPELINEKIT_ALLOW_SECRET=1` for one push to override a finding or failed scan. The path check still applies.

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
| `parse.unparsable` | `bash-guard` | block | The command cannot be parsed, or a part the guard must read is known only at run time. The cases: [commands and git](#what-bash-guard-py-checks), [merges and GitHub writes](#merges-and-github-writes) |
| `git.no-verify` | `bash-guard` | block | `--no-verify` or a prefix git takes of it (`--no-ver`), or `git commit -n`, also inside a git alias |
| `git.hookspath-option` | `bash-guard` | block | `git -c core.hooksPath=...` |
| `git.config-hookspath` | `bash-guard` | block | Changing `core.hooksPath`, also through a `GIT_CONFIG_*` variable, a git alias or by removing the `core` section |
| `git.config-global` | `bash-guard` | block | A write with `git config --global` or `--system`, or with `--file` to the global or system config or to a file known only at run time |
| `git.config-environment` | `bash-guard` | block | `HOME`, `XDG_CONFIG_HOME` or a `GIT_CONFIG_*` variable set or changed in a command that runs git, or git run under `env -i`, `exec -c`, `sudo` or `su`: git would read another config |
| `git.config-indirect` | `bash-guard` | block | What git would run cannot be seen: a shell alias in git config (except a literal `!git push origin` invoked immediately with `-c`) or one read from a variable, writing one that hides `core.hooksPath` in a `-c` or `--config-env` option or has an `--exec-path`, an `include` setting, `git config --edit` or a section rename that may change a command or protected setting, `git clone` or `git init` with `--template`, aliases nested too deeply |
| `git.override-variable` | `bash-guard` | block | Setting a human-only override of the git hooks (`ALLOW_MAIN_PUSH`, `ALLOW_PR_MERGE_PUSH` or `PIPELINEKIT_ALLOW_SECRET`), also through a builtin, arithmetic or `${NAME:=...}`, unsetting one with `env -u`, mentioning one in a command that runs git (a commit message or a literal name searched with grep or rg may), or setting a variable by a computed name on a line that runs git or contains an override name or prefix such as `ALLOW_MAIN_` |
| `git.remote-change` | `bash-guard` | block | `git remote add`, `set-url`, `rename`, `remove` or `rm`, or a `git config` write to `remote.<name>.url` or `pushurl`, or to `url.<x>.insteadOf` or `pushInsteadOf` |
| `git.push-remote` | `bash-guard` | block | A push to a remote other than `origin`, or one that a `-c` or `--config-env` setting (`remote.origin.pushurl`, `url.<x>.insteadOf`, `remote.pushDefault`, ...) sends elsewhere, or one without a remote that git's config sends elsewhere; a `git config` write to `remote.pushDefault` or `branch.<name>.pushRemote`, or to `branch.<name>.remote` with anything but `origin` or `.`, or any other `remote.<name>.push` value; `git send-pack` and `git http-push`, which skip the `pre-push` hook |
| `git.push-protected` | `bash-guard` | block | A direct push to `main` or `master`, one that deletes it (`:main`, `--delete main`), or one that reaches it because `push.default` is `upstream` and the branch tracks it |
| `git.push-all` | `bash-guard` | block | `git push --all`, `--mirror` or `--branches`, or a refspec with a wildcard or a bare `:`; a `git config` write that makes a plain push do the same or reach `main` (`push.default matching`, `remote.<name>.mirror` that is not false, `remote.<name>.push` with a wildcard, a `+`, a bare `:` or a target `main` or `master`) |
| `git.force-push` | `bash-guard` | ask | A force push to any branch: `-f` in any option group (`-uf`), `--force`, `--force-with-lease`, `--force-if-includes` or a `+` refspec, also after `git -C` or through an alias |
| `git.hookless-commit` | `bash-guard` | block | `git commit-tree` or `git fast-import`, which make commits without the git hooks |
| `git.never-stage` | `bash-guard` | block | Staging a path on the never-stage list, also through `git commit -a`, `git commit <path>` or `git update-index` |
| `git.never-stage-missing` | `bash-guard` | block | The never-stage list is missing or is not a regular file (a named pipe, for example), so nothing is staged |
| `git.bulk-staging` | `bash-guard` | block | `git add -A`, `git add .`, `git commit -a` and other bulk staging |
| `git.add-expansion` | `bash-guard` | block | A path of `git add`, `git update-index --add` or `--cacheinfo` with `$` or a backtick in it, or one that `xargs`, `find -exec` or `parallel` fills in |
| `git.pathspec-file` | `bash-guard` | block | `--pathspec-from-file` on `git add` or `git commit`, and `git update-index --stdin` or `--index-info` |
| `docker.mount-sensitive` | `bash-guard` | block | A mount of a sensitive host path such as `/etc` |
| `docker.mount-variable` | `bash-guard` | block | A mount source with an unresolved variable |
| `docker.privileged` | `bash-guard` | ask | `docker run --privileged` |
| `fetch.pipe-to-shell` | `bash-guard` | block | A download piped into a shell or interpreter |
| `fetch.substitution` | `bash-guard` | block | Downloaded code run through substitution, as in `bash -c "$(curl ...)"` |
| `fetch.process-substitution` | `bash-guard` | block | Downloaded code run through process substitution, as in `bash <(curl ...)` |
| `sql.destructive` | `bash-guard` | ask | `DROP` or `TRUNCATE` sent to a database client |
| `gh.attribution` | `bash-guard` | block | Attribution in the [title or body](#attribution-in-pull-requests-and-issues) of a pull request being opened or edited, or an issue being opened |
| `gh.refs-write` | `bash-guard` | block | `gh api`, curl or wget that creates, moves or deletes a git ref (`git/refs` also written `git%2Frefs` or `git//refs`, as for the paths of the three rows below, with `-X`/`--method` PATCH, PUT, POST or DELETE, or fields that make it a POST), or a GraphQL `createRef`, `updateRef(s)` or `deleteRef` mutation: a branch moved past the git hooks and the push rules. A contents write through `gh api`, curl or wget must name a readable `branch` other than `main` or `master`. Omitting it writes to the default branch |
| `gh.ruleset-write` | `bash-guard` | block | `gh api`, curl or wget that creates, changes or deletes a ruleset (`rulesets`, of a repository or an organization), or a GraphQL ruleset mutation |
| `gh.protection-write` | `bash-guard` | block | `gh api`, curl or wget that changes or removes classic branch protection (`branches/<branch>/protection` and below), or a GraphQL branch protection rule mutation |
| `gh.pr-merge` | `bash-guard` | block | A pull request merge outside `ship.py merge`: an unreadable command can trigger `parse.unparsable`. See [merges and GitHub writes](#merges-and-github-writes). A push that would merge one is `pre-push.pr-merged-by-push` |
| `fetch.pr-merge` | `bash-guard` | block | curl or wget sent to the same merge endpoints, or with the same mutations. An unreadable GitHub request can trigger `parse.unparsable` |
| `wait.poll-loop` | `bash-guard` | warn | A waiting loop: a `while`/`until` loop that sleeps, spins idle on a command or breaks out of `while true`/`until false`, or a `for` loop that sleeps and breaks. A simple while loop ending in an unconditional `break` runs once and gets no warning. The command runs |
| `bare-repo.marker` | `block-bare-repo-markers` | block | A file that would complete a bare git repository |
| `loop.report` | `block-bare-repo-markers` | block | A judge loop stop report written before the loop passes its checks or missing a follow-up issue number |
| `input.invalid` | `bash-guard`, `block-bare-repo-markers` | error | The hook got input it could not read |
| `internal.crash` | `bash-guard`, `block-bare-repo-markers`, `pre-commit`, `pre-merge-commit` | error | The hook itself failed, or `bash-guard.py` could not load one of its files, so the command was not checked. A git hook then warns and lets the commit through |
| `session-check.timeout` | `session-check` | error | The session-start check took longer than 4 seconds and was dropped |
| `session-check.failed` | `session-check` | error | The session-start check could not run: `check.py` is missing, gave no report or printed more than 1 MB; or the open-work count failed, or had no time left after the install check |
| `session-check.late` | `session-check` | warn | The open-work count was cut short (out of time, too much to read, or more loop folders or ship records than it reads); its line said what it found and that more may wait |
| `session-check.stopped` | `session-check` | error | The session-start hook was ended from outside with SIGTERM, SIGHUP or SIGINT before the check finished; it ended the check first |
| `format.timeout` | `post-edit-format` | warn | prettier ran longer than 5 s and was stopped, so the file stays as written. The hook prints nothing |
| `format.untrusted` | `post-edit-format` | warn | The project has a prettier that [was not run](#when-prettier-is-not-trusted), because another user owns it or a folder above it, or anyone can write to such a folder. The reason names the path. The hook prints nothing |
| `commit-msg.format` | `commit-msg` | block | The subject is not a conventional commit |
| `commit-msg.subject-length` | `commit-msg` | block | The subject is longer than 100 characters |
| `commit-msg.wip` | `commit-msg` | block | A wip commit outside `.claude/worktrees/` |
| `commit-msg.ai-attribution` | `commit-msg` | block | An AI attribution line in the message |
| `commit-msg.emoji` | `commit-msg` | block | An emoji in the message |
| `commit-msg.check-failed` | `commit-msg` | error | The message could not be checked, because `python3` is missing or failed; the commit is refused. Nothing is logged without `python3` |
| `pre-commit.never-stage` | `pre-commit`, `pre-merge-commit` | block | The commit, or a merge without conflicts, adds or changes a path on the never-stage list, however it was staged |
| `pre-commit.never-stage-base` | `pre-commit`, `pre-merge-commit` | warning, not logged | A merge brings in a listed path exactly as it is on a base branch of `origin` |
| `pre-commit.never-stage-base-failed` | `pre-commit`, `pre-merge-commit` | error | The hook could not compare the listed paths with the base branches of `origin`, so it refuses them all |
| `pre-commit.never-stage-failed` | `pre-commit`, `pre-merge-commit` | error | The never-stage check failed, for example because the list is missing, so staged or merged paths were not checked |
| `pre-commit.missing` | `commit-msg`, `pre-merge-commit` | error | The kit's shared `pre-commit` hook is missing or unreadable, so the commit or merge is refused |
| `pre-commit.secret` | `pre-commit`, `pre-merge-commit` | block | gitleaks found a secret in the staged changes or in what a merge brings in |
| `pre-commit.gitleaks-failed` | `pre-commit`, `pre-merge-commit` | error | gitleaks itself failed |
| `pre-commit.scan-not-prepared` | `pre-commit`, `pre-merge-commit` | error | The secret scan of a merge could not be prepared: no temp folder, a failing `git` or `python3`, or rules that extend a file `HEAD` does not have. The merge is refused |
| `pre-commit.allow-secret` | `pre-commit`, `pre-merge-commit` | override | `PIPELINEKIT_ALLOW_SECRET=1` let a finding or a failed scan through. A clean scan logs nothing |
| `pre-commit.file-size` | `pre-commit`, `pre-merge-commit` | block | The commit or merge adds a file over the [file size limit](file-size.html) or takes one past it |
| `pre-commit.file-size-over` | `pre-commit`, `pre-merge-commit` | warning, not logged | An existing file was already over the limit in a parent, or a merge brings in a file unchanged from a base branch |
| `pre-commit.file-size-failed` | `pre-commit`, `pre-merge-commit` | error | The file size check failed, so file sizes were not checked |
| `pre-push.never-stage` | `pre-push` | block | An outgoing commit adds or changes a path on the never-stage list |
| `pre-push.check-failed` | `pre-push` | error | The hook could not check outgoing commits and refused the push |
| `pre-push.secret` | `pre-push` | block | gitleaks found a secret in an outgoing commit |
| `pre-push.gitleaks-failed` | `pre-push` | error | gitleaks failed while scanning outgoing commits |
| `pre-push.allow-secret` | `pre-push` | override | `PIPELINEKIT_ALLOW_SECRET=1` allowed a push after a finding or a failed scan |
| `pre-push.protected-branch` | `pre-push` | block | A push to `main` or `master` |
| `pre-push.allow-main` | `pre-push` | override | `ALLOW_MAIN_PUSH=1` let such a push through |
| `pre-push.pr-merged-by-push` | `pre-push` | block | The new tip of a pushed branch holds the head of an open pull request into it, so GitHub would close that pull request as merged |
| `pre-push.allow-pr-merge` | `pre-push` | override | `ALLOW_PR_MERGE_PUSH=1` let such a push through |
| `pre-push.pr-check-skipped` | `pre-push` | error | `gh` failed or did not answer, or a branch has more open pull requests into it than the check reads, or the check itself failed or could not run, so they were not all checked; the push goes on unless a branch checked before holds an open pull request's head |

With `ask`, Claude Code prompts you instead of refusing. `warning, not logged` means the hook prints a warning and lets the commit or merge go on. `override` means a human-only variable let something through. `error` means the hook could not do its job: a guard hook then refuses the command or commit, while the session-start check, the file size check and the open pull request check of `pre-push` step aside and let it through.

