---
diataxis: explanation
---

# Model roles

The judge loop (`/judge-loop`) runs plans, builds and fixes on GPT-6.3 Astra through Codex. When Codex reaches its usage limit, Opus takes over by default; a project can have the loop wait for the reset and resume on Astra instead. Opus also takes over if Codex is missing or signed out. Fable judges score the work.

## The split

| Role | With Codex | Without Codex |
|------|------------|---------------|
| Main session (orchestrates, runs the checks, pushes, opens the pull request) | Claude | Claude |
| Planner (the first plan) | GPT-6.3 Astra through Codex, high effort | Claude Opus (`kit-planner`) |
| Builder | GPT-6.3 Astra through Codex, xhigh effort | Claude Opus (`kit-builder`) |
| Fixer of a plan (judge items of `plan.md`) | GPT-6.3 Astra through Codex, high effort | Claude Opus (`kit-planner`) |
| Fixer of a build (judge items of a build) | GPT-6.3 Astra through Codex, high effort | Claude Opus (`kit-builder`) |
| Judges | Claude (`kit-judge`) | Claude (`kit-judge`) |

The main session stays Claude. It runs the project's checks after every Codex run, and it pushes and opens the pull request itself, so the kit's guard hooks and git hooks still cover everything that leaves the machine. The pull request body names the model that built the change on one line, `Built by: GPT-6.3 Astra through Codex (xhigh effort)` or `Built by: Claude Opus`, which `python3 ~/.claude/skills/judge-loop/astra.py built-by --base origin/<base>` prints. A commit counts as Astra's by its SHA or its patch id, so a rebase onto the base does not turn it into Opus's; a commit the session made of a held patch counts as Astra's when every file it changes holds the content Codex wrote (the run record keeps each held file's blob), and as Opus's otherwise; a planner run never counts. Commits carry no attribution.

The runner names the model with `-m gpt-6.3-astra`, and the run record names the model it named. Codex cannot read `~/.claude`, so the runner hands it the role file itself: the prompt is a short note on the sandbox, the body of `kit-planner.md` or `kit-builder.md`, then the brief. `astra.py run --effort <level>` overrides the effort. Plan fixes use `--role planner` and build fixes use `--role fixer`.

## When Codex reaches its usage limit

The default is `Codex at limit: opus`: the plan, build or fix goes on with Opus, and the runner says so (`fallback: Opus: ChatGPT usage window used up …`). To wait for the Codex reset instead and resume on Astra, put this line in the project's `CLAUDE.md` on the base branch:

```text
Codex at limit: wait
```

The first matching line in `CLAUDE.md`, then `.claude/CLAUDE.md`, wins. This setting is project-only. An unknown value is reported and means `opus`. Remove the line to restore the default. For a different pull request base, pass `--base <branch>` to both `astra.py status` and `astra.py run`.

A failed run with a usage-limit error in a Codex `error` or `turn.failed` event records the limit in `~/.claude/state/astra-limit.json`. The runner takes the latest reset of the exhausted windows, including the weekly one, and a reset the error gives as a number or as text in UTC, such as `Resets at 2026-12-23 13:15 UTC`. If Codex gives no reset time, the runner retries after five hours. A percentage alone never stops a run.

When the task waits, a known limit pauses it before Codex starts. A limit reached during a run pauses it after the usual file checks. The brief stays in the loop folder. `/kit` and `astra.py status` show the last reported usage, the reset or retry time, the setting in force and the waiting tasks. No judge round is spent. The session runs `astra.py status --wait` in the background for up to an hour at a time, then retries the same role and brief on Astra once the limit clears. If the session ends, the next session can pick up the task from the report. No background service runs between sessions.

## When the work falls back to Opus

The session checks `python3 ~/.claude/skills/judge-loop/astra.py status` before each plan, build or fix. It reports the reason when Opus takes over.

- the Codex CLI is missing or `codex login status` fails, with either setting;
- the usage limit is reached, with `Codex at limit: opus` (the default);
- the kit cannot hide the files of the never-stage list from Codex on this machine (below). Then the machine stays on Opus, and `/kit` says why;
- `bwrap` cannot set up a run's own mounts in this worktree (the runner tries them before Codex starts). That run goes to Opus (exit 3); the next run in that worktree tries again, other worktrees are not touched, and `astra.py status` and `/kit` name the last failure for a day or until a run sets the mounts up;
- the repository has submodules (git would run code from a submodule's git directory), its git config includes a file inside the worktree, there yet or not (Codex could add a filter there), or it has a `.astra/` folder the runner did not make. `status --worktree` and `/kit` check this as `run` does.

With `opus`, a task interrupted by the limit continues on Opus from the last commit (exit 75, `continue from <sha>`). With either setting, partial edits stay in the worktree for review before continuing. A stuck task does not switch: no change, a timeout or a Codex error exits 4, and the session runs it once more or reports it. The paths a run changed and did not commit (a timeout, no commit message, a commit the hooks refused) are named on an `astra: left uncommitted for review` line and no later run commits them: by then you may have edited them, and the commit would call your edit Codex's. Review them, then commit them or move them outside the worktree and its hook folders; until then they are read-only to Codex, like every file with uncommitted edits.

## How a Codex run is fenced in

`astra.py run --role <role> --prompt-file <file>` runs `codex exec` in the task's worktree:

- **Codex's sandbox.** `sandbox_mode=workspace-write` with `network_access=false`, `exclude_slash_tmp=true` and `exclude_tmpdir_env_var=true`, and `approval_policy=never`. Codex can write in the worktree and nowhere else: not in another directory, not in `/tmp`, not in `.git`. Its commands have no network, so it cannot push.
- **An outer `bwrap`.** Codex has no setting that stops it reading a file, so the runner starts Codex itself inside `bwrap`: the root is read-only, `/tmp` is a private empty `tmpfs`, `/dev` is a fresh one with only the usual devices, Codex runs in a new session (no `TIOCSTI` into your terminal), and only the worktree and `~/.codex` can be written (`TMPDIR` is `.astra/tmp` in the worktree). The worktree's git directory is mounted read-only again, also when it is `.git` inside a plain checkout, and so is the `.git` file of a linked worktree (Codex cannot point it elsewhere), so neither layer alone keeps Codex from `.git/config`; a git config with a token in a remote URL or an `http.extraHeader` is shown to Codex as a copy without it. The sockets under `/run` through which a process could start another outside both layers are hidden: `/run/user/<uid>` (the session bus and `systemd --user`), `/run/dbus`, `/run/WSL` (Windows interop) and `docker.sock`. Codex gets an allowlisted environment, so tokens in environment variables (`GH_TOKEN`, `AWS_*`) do not reach it. Without `bwrap`, or where `bwrap` cannot hide a file (the runner tries it on a temporary file first), the work stays on Opus.
- **Your home directory, hidden by default.** Its ordinary (not dot) folders and files are hidden, except the folders on the way to the worktree, the main checkout and the install folder of a `PATH` entry or the Codex binary; beside those, every other entry is hidden too. Home's dot files are hidden as well (`~/.bash_history`, `~/.git-credentials`). Dot folders stay readable, because tools, their settings and caches live there, except `~/.claude` (every Claude transcript) and the usual login folders (`~/.config/gh`, `~/.docker`, `~/.kube`, `~/.gnupg` and others). `/mnt` (the Windows drives on WSL) is hidden the same way.
- **Outside your home, hidden too.** Every top-level folder but the system ones (`/usr`, `/etc`, `/var`, `/opt`, `/proc` and the like) and the way to the worktree is hidden: `/srv`, `/data`, a repository under `/work`. The sites under `/var/www` are hidden, and `/opt` is searched three folders deep for the secrets of the never-stage list.
- **Secrets, hidden.** Every pattern of the never-stage list but the workflow notes (`docs/`, `whats-next.md`, `.claude/`) and the tool caches (`__pycache__/`, `.serena/` and the like), so a pattern added anywhere in the list is protected by default (`.env*`, credentials, keys, credential directories), get `/dev/null` over every matching file and an empty `tmpfs` over every matching directory, in the worktree, in the main checkout of a linked worktree, and at any depth in your home's dot folders (`~/.ssh`, `~/.config/<app>/credentials.json`). The runner matches paths with `bash-guard.py`'s own code. The workflow notes under `docs/` stay readable: the plan and the judge results live there. `.git` is not searched; `node_modules` is.
- **The commit.** Codex cannot write `.git`, so it cannot commit. It writes a conventional commit message to `.astra/commit-msg`, and the runner commits it. After a Codex run the runner executes nothing the repository controls: it pins the git directory from before the run and runs every git command with the repository's own hooks (`.git/hooks`, `.githooks`, an in-tree `core.hooksPath`), `core.fsmonitor`, every filter and diff driver, external diffs and submodule recursion turned off, and it reads and writes under `.astra/` without following a link (`.astra/` is rebuilt at the start of each run, and only a folder the runner made: it holds `made-by-pipelinekit`). The kit's own git hooks still run; the repository's own commit hooks do not (they would run what Codex wrote), and an `astra: the repository's own commit hooks were not run` line tells the session to read them, then run `astra.py hooks --commit <sha>`: that checks out the commit's parent in a throwaway worktree, stages exactly the commit's changes and commits them with its message, so the repository's hooks see what Codex committed, and removes the worktree again. The commit holds only the paths that changed during the run, and only those: it is made from an index of its own (in the git directory, so a `TMPDIR` that is gone does not matter), so what you left (an untracked file, a stray `.env`, something staged) stays as it was. A file that held your edits before the run is read-only to Codex, so your edits are never overwritten or committed as Codex's. Git-ignored files Codex changed (`node_modules`, `.venv`) are named, since the checks may run them. git, `bwrap` and Codex are found on a `PATH` without relative entries and entries in the worktree or `~/.codex`.
  - **Held back for review.** A change under a path with a component that starts with a dot (`.claude/`, `.mcp.json`, `.githooks/`, `.husky/`, `.gitleaks.toml`, `.github/`; a plain `.gitignore`, `.dockerignore`, `.prettierignore`, `.eslintignore` or `.editorconfig` outside a dot folder is committed, as nothing runs it) or to a `CLAUDE*.md` (`CLAUDE.local.md` too), `AGENTS.md` or `AGENTS.override.md`, or to what one of these leads to through a link of yours, is configuration that Claude Code, Codex, a hook framework, the secret scan or CI runs or reads. Ignored files that steer an agent or are git hooks (`.claude/settings.local.json`, or anything in `.claude/`, `.codex/`, `.agents/`, `.githooks/` or `.husky/`) count too, and so do tracked ones marked `skip-worktree` or `assume-unchanged`; one that was there before the run is read-only to Codex. The runner leaves it out of the commit, keeps it in `.astra/held-<time>.patch` (against `HEAD`), takes it off the disk once the patch reverses cleanly (a tracked file goes back to `HEAD`, a new one is removed; a held file with your edits from before stays, read-only to Codex) and names the paths on an `astra: held back for review` line. The session applies what is sound with `git apply` and commits it; `built-by` counts that commit as Astra's. A nested repository Codex made stays on disk, untracked. The runner lists it separately because no patch holds it. Held patches stay in `.astra/` across runs. A run whose only changes were held back exits 0 with `nothing to commit`, not 4.
  - **Refused.** When Codex changed a hook (the git directory's `hooks`, a `core.hooksPath` in the tree) or the `.git` file (also by making it a folder), the runner disarms what changed (a link Codex laid goes, a file loses its execute bits, the `.git` file gets its old content), commits nothing and refuses with `[astra.git-hook]`. A hook folder or hook of yours that is a link is checked where it leads, as long as that is in the worktree. When a changed path is on a secret section of the never-stage list, it commits nothing and refuses with `[astra.never-stage]`; the secret is never copied into a patch. When a line Codex added contains `gitleaks:allow`, which would hide it from the kit's secret scan, it commits nothing and refuses with `[astra.gitleaks-allow]`. When Codex changed its own config in `~/.codex` (a `*.toml` there, which the next Codex run reads: `notify`, MCP servers, a provider's URL; or its `rules/`, `skills/`, `prompts/`, `AGENTS.md`), the runner puts every such file back as it was, keeps the changed copies in `~/.claude/state/astra-codex-config-<time>/` and names that folder, commits nothing and refuses with `[astra.codex-config]`. When a path to hold back cannot be taken off the disk (Codex laid a link in its way, or left its folder read-only), it commits nothing and refuses with `[astra.hold-back]`; follow the advice for each path and run `status` to check again. All of these go to the kit's event log (the rule, never the content). Other never-stage paths (tool caches such as `__pycache__/`, workflow notes under `docs/`) are left out of the commit and stay in the worktree. A staged path that needs a git filter (Git LFS) is not committed: the runner exits 4 and says so.
  - **Checked once more.** After the disarming, the putting back and the holding back, one check looks at the disk again: is every hook and settings file Codex left really gone or inert, also once a closed folder is opened with `chmod`? What is not, is a file that a hook of yours beside it can read in, is a hook link of yours that leads elsewhere now, or sits in a folder the runner cannot search, is named with the reason as `still active`, and the run exits 5. Follow the instructions for each entry below; `status` and `run` in that worktree keep refusing until then, and disarm what they can reach by then. Another folder git cannot list ends the run with exit 4 and its name, and `status` refuses until it can list the folder.

    - Restore missing access first. Use `chmod u+rwx` on a folder, `chmod u+rw` on a file, or grant write access to the parent as indicated. Run `status` to check again.
    - If the patch failed, fix the reported error and run `status` to retry. Keep everything in place.
    - Remove only entries marked for removal. These hold no data or match a blob in the patch from this check. Run `status` again.
    - Move other flagged paths outside the worktree and its hook folders, run `status`, then put back what you want to keep. Leave the checkout’s own `.git` in place and follow its separate instructions.
  - `AGENTS.md` is never written through a link, and a `CLAUDE.md` that links out of the checkout is not copied into it.
  - A run that is killed before these checks (a Bash timeout, for one) leaves a marker in `~/.claude/state`. The next `astra.py status` or `astra.py run` in that worktree checks it first, whether Codex is available or not: it exits 5 with `[astra.git-hook]` when the hooks changed, holds back the dot paths the run changed, puts back Codex's config, and names the rest on an `astra: left uncommitted for review` line (changed by the run or by you since: it cannot tell, so it commits none of it). Codex's config is put back too, and what is there now is kept in the backup folder first, so a change you made since the kill is not lost. `/kit` warns while the marker is there, also with `--quick`. A run that is still going is left alone: each run, and `status`, holds a lock on the worktree, so a second `astra.py run` there exits 4 with `a run is still going`.
- **The planner** writes `plan.md` in the loop folder and commits nothing; the run exits 0 when it changed `plan.md` or `changes.md` and 4 when neither changed. The same applies to a plan fix.

The model's API calls come from the Codex process, not from the sandboxed commands, so Codex still reaches OpenAI. Anything Codex reads is sent to the model. That includes your global `~/.claude/CLAUDE.md`, which every run copies to `~/.codex/AGENTS.md` and which Codex sends to OpenAI as its instructions: the identity line with your name and e-mail address and every other rule in it. Keep out of that file what OpenAI should not see. What stays readable: the rest of the file system outside your home directory, your home's dot folders apart from the secrets and folders above (`~/.codex/auth.json` among them), and any secret under a name or in a place the kit does not know.

## Guarantees and best effort

These hold on every run, and a test holds each:

- Codex and the commands it runs write only in the worktree and `~/.codex`; not in the git directory, not in `/tmp`, nowhere else. Its commands have no network and cannot push.
- Codex gets no token from the environment.
- After the run, the runner's git runs no hook, filter, diff driver, fsmonitor or submodule the repository controls, and the runner writes nothing through a link Codex laid.
- The commit holds no secret path, no line with `gitleaks:allow`, no dot path but the plain ignore and editor files above, no `CLAUDE*.md` and no `AGENTS.md`, and passes the kit's git hooks; it holds no edit you made before the run and no file git ignored before the run. Edits you make while a run is going are not told apart from Codex's: a commit or a staged change during the run stops the runner's commit (exit 4, `HEAD or the index changed`), but an unstaged edit to a file Codex may write is committed as Codex's. Do not edit a worktree while a run is going in it.
- Codex's config in `~/.codex` is as it was before the run.

These are best effort, a list of the usual places, not a guarantee; each is one list in `astra_mask.py` to read and extend:

- which files are secrets: the never-stage list but its notes and caches (`patterns(secret=True)`, the exceptions in `NOT_SECRET` and `CACHES`), searched at any depth in the worktree and home's dot folders;
- which dot folders in home are hidden (`HOME_EXTRA`); every other dot folder stays readable;
- which sockets are hidden (`RUN_DIRS`, `RUN_SOCKETS`). Abstract unix sockets cannot be hidden (the network namespace is shared so that Codex reaches the model), but Codex's own sandbox refuses its commands any unix socket connect;
- which system files stay readable for name resolution (`NET_FILES`);
- which tokens are scrubbed from a git config shown to Codex (a remote URL's user info, `http.extraHeader`).

The sandbox ends at the commit. The session then runs the project's checks, and those run what Codex wrote (tests, a `conftest.py`, build scripts) with the session's rights, under the session's own guard hooks. Review the held patch, and read what Codex built, before running anything it changed that a check would not run anyway.

## The kit's rules reach Codex through AGENTS.md

Codex reads `AGENTS.md`, not `CLAUDE.md`. Every run writes `AGENTS.md` in the worktree from the project's `CLAUDE.md`, and `~/.codex/AGENTS.md` from `~/.claude/CLAUDE.md`, with a first line that says it is generated: `<!-- Generated by pipelinekit from CLAUDE.md (sha256 ...). Edit CLAUDE.md instead. -->`. An `AGENTS.md` without that line is yours and is never overwritten. An untracked `AGENTS.md` and the runner's `.astra/` folder are kept out of git through `.git/info/exclude`.

`python3 ~/.claude/skills/judge-loop/astra.py agents-md` writes it by hand (`--global` for the user-level one, `--check` to only compare). `/kit` warns when a generated `AGENTS.md` no longer matches its `CLAUDE.md`, and when its `CLAUDE.md` is gone; the next run removes such a generated `AGENTS.md`.

## Usage and records

Each run appends a line to `~/.claude/state/astra-runs.jsonl` (role, branch, commits, patch id, tokens, seconds, exit code) and prints `astra tokens: in N, out N`. The last usage window Codex reported is kept in `~/.claude/state/astra-usage.json`; `astra.py status` and `/kit` show it (`astra usage: 46% of the 7-day window used`). `codex exec --json` does not print it, so the runner reads the `rate_limits` of the newest session file Codex wrote during the run (`~/.codex/sessions/<y>/<m>/<d>/rollout-*.jsonl`).

## Exit codes of astra.py run

| Code | Meaning | The session |
|------|---------|-------------|
| 0 | Codex built it and the runner committed it (`astra built: <sha> <subject>`), all of it was held back (`nothing to commit`), or the planner wrote (`astra planned: <paths>`); an `astra: held back for review` line names a patch | reads the held patch, runs the repository's own hooks if named, runs the checks and goes on |
| 2 | a wrong argument, or `--worktree` names no folder that can be opened | corrects the command |
| 3 | Codex or the repository cannot take the work (`fallback: Opus: <reason>`) | starts the Opus agent and says the line |
| 4 | no change, timed out, no commit message, no plan, Codex failed, a path needs a git filter, a git step failed, a folder cannot be listed, the git hooks refused the commit, or a run is still going in that worktree | reviews the files an `astra: left uncommitted for review` line names, then runs it once more or reports it; does not switch to Opus |
| 5 | a changed path is on the never-stage list `[astra.never-stage]`, an added line says `gitleaks:allow` `[astra.gitleaks-allow]`, Codex (or a killed run) changed a git hook or the `.git` file `[astra.git-hook]`, it changed its config in `~/.codex` `[astra.codex-config]`, or a path to hold back is still on the disk `[astra.hold-back]`; nothing committed; `still active` names what can still run or be read | tells the user, commits nothing there while a path is still active |
| 6 | a cached or new usage limit with `wait` | waits for the reset and retries the same brief on Astra |
| 75 | the window ran out during a run with `opus`, the default (`continue from <sha>`) | continues from that commit on `kit-planner` or `kit-builder` |
