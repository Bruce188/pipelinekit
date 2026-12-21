---
diataxis: explanation
---

# Model roles

The judge loop (`/judge-loop`) hands its work to three kinds of agent: a planner writes the plan, a builder builds it, and a fixer fixes what the judges found. Judges score the work. When the Codex CLI is installed and signed in, the first plan and the build run on GPT-6.3 Astra through Codex, and every fix (of a plan or of a build) runs on Claude Opus. Without Codex, or with its usage window used up, Opus does all of it.

## The split

| Role | With Codex | Without Codex |
|------|------------|---------------|
| Main session (orchestrates, runs the checks, pushes, opens the pull request) | Claude | Claude |
| Planner (the first plan) | GPT-6.3 Astra through Codex, high effort | Claude Opus (`kit-planner`) |
| Builder | GPT-6.3 Astra through Codex, xhigh effort | Claude Opus (`kit-builder`) |
| Fixer of a plan (judge items of `plan.md`) | Claude Opus (`kit-planner`) | Claude Opus (`kit-planner`) |
| Fixer of a build (judge items of a build) | Claude Opus (`kit-builder`) | Claude Opus (`kit-builder`) |
| Judges | Claude (`kit-judge`) | Claude (`kit-judge`) |

The main session stays Claude. It runs the project's checks after every Codex run, and it pushes and opens the pull request itself, so the kit's guard hooks and git hooks still cover everything that leaves the machine. The pull request body names the model that built the change on one line, `Built by: GPT-6.3 Astra through Codex (xhigh effort)` or `Built by: Claude Opus`, which `python3 ~/.claude/skills/judge-loop/astra.py built-by --base origin/<base>` prints. A commit counts as Astra's by its SHA or its patch id, so a rebase onto the base does not turn it into Opus's; a commit the session made of a held patch counts as Astra's when every file it changes holds the content Codex wrote (the run record keeps each held file's blob), and as Opus's otherwise; a planner run never counts. Commits carry no attribution.

The runner names the model with `-m gpt-6.3-astra`, and the run record names the model it named. Codex cannot read `~/.claude`, so the runner hands it the role file itself: the prompt is a short note on the sandbox, the body of `kit-planner.md` or `kit-builder.md`, then the brief. `astra.py run --effort <level>` overrides the effort; `--role fixer` runs a fix on Astra when asked.

## When the work falls back to Opus

Before it starts a planner or a builder, the session runs `python3 ~/.claude/skills/judge-loop/astra.py status`. The work goes to Opus when one of these holds, and the session says why in one line (`fallback: Opus: <reason>`):

- the Codex CLI is not installed (looked for on `PATH`, without the entries Codex could write, then in `~/.local/bin`);
- Codex is not signed in (`codex login status` fails);
- the ChatGPT usage window is used up: a run that fails with Codex's usage-limit error (its `error` or `turn.failed` event, never a word in other output) writes `~/.claude/state/astra-limit.json`, which holds until the reset time of the window that ran out, or five hours when Codex reported none;
- the kit cannot hide the files of the never-stage list from Codex on this machine (below), or `bwrap` cannot set up a run's own mounts here (the runner tries them before Codex starts; that holds for a day, or until a run sets them up). Then the machine stays on Opus, and `/kit` says why;
- the repository has submodules (git would run code from a submodule's git directory), its git config includes a file inside the worktree, there yet or not (Codex could add a filter there), or it has a `.astra/` folder the runner did not make. `status --worktree` and `/kit` check this as `run` does.

A task that runs out of the usage window continues on Opus from the last commit (exit 75, `continue from <sha>`); what Codex had not committed stays in the worktree. A stuck task does not switch: no change, a timeout or a Codex error exits 4, and the session runs it once more or reports it. The paths a run changed and did not commit (a timeout, no commit message, a commit the hooks refused) are named on an `astra: left uncommitted for review` line and no later run commits them: by then you may have edited them, and the commit would call your edit Codex's. Review them, then commit or discard them; until then they are read-only to Codex, like every file with uncommitted edits.

## How a Codex run is fenced in

`astra.py run --role <role> --prompt-file <file>` runs `codex exec` in the task's worktree:

- **Codex's sandbox.** `sandbox_mode=workspace-write` with `network_access=false`, `exclude_slash_tmp=true` and `exclude_tmpdir_env_var=true`, and `approval_policy=never`. Codex can write in the worktree and nowhere else: not in another directory, not in `/tmp`, not in `.git`. Its commands have no network, so it cannot push.
- **An outer `bwrap`.** Codex has no setting that stops it reading a file, so the runner starts Codex itself inside `bwrap`: the root is read-only, `/tmp` is a private empty `tmpfs`, `/dev` is a fresh one with only the usual devices, Codex runs in a new session (no `TIOCSTI` into your terminal), and only the worktree and `~/.codex` can be written (`TMPDIR` is `.astra/tmp` in the worktree). The worktree's git directory is mounted read-only again, also when it is `.git` inside a plain checkout, and so is the `.git` file of a linked worktree (Codex cannot point it elsewhere), so neither layer alone keeps Codex from `.git/config`; a git config with a token in a remote URL or an `http.extraHeader` is shown to Codex as a copy without it. The sockets under `/run` through which a process could start another outside both layers are hidden: `/run/user/<uid>` (the session bus and `systemd --user`), `/run/dbus`, `/run/WSL` (Windows interop) and `docker.sock`. Codex gets an allowlisted environment, so tokens in environment variables (`GH_TOKEN`, `AWS_*`) do not reach it. Without `bwrap`, or where `bwrap` cannot hide a file (the runner tries it on a temporary file first), the work stays on Opus.
- **Your home directory, hidden by default.** Its ordinary (not dot) folders and files are hidden, except the folders on the way to the worktree, the main checkout and the install folder of a `PATH` entry or the Codex binary; beside those, every other entry is hidden too. Home's dot files are hidden as well (`~/.bash_history`, `~/.git-credentials`). Dot folders stay readable, because tools, their settings and caches live there, except `~/.claude` (every Claude transcript) and the usual login folders (`~/.config/gh`, `~/.docker`, `~/.kube`, `~/.gnupg` and others). `/mnt` (the Windows drives on WSL) is hidden the same way.
- **Secrets, hidden.** Every pattern of the never-stage list but the workflow notes (`docs/`, `whats-next.md`, `.claude/`) and the tool caches (`__pycache__/`, `.serena/` and the like), so a pattern added anywhere in the list is protected by default (`.env*`, credentials, keys, credential directories), get `/dev/null` over every matching file and an empty `tmpfs` over every matching directory, in the worktree, in the main checkout of a linked worktree, and at any depth in your home's dot folders (`~/.ssh`, `~/.config/<app>/credentials.json`). The runner matches paths with `bash-guard.py`'s own code. The workflow notes under `docs/` stay readable: the plan and the judge results live there. `.git` is not searched; `node_modules` is.
- **The commit.** Codex cannot write `.git`, so it cannot commit. It writes a conventional commit message to `.astra/commit-msg`, and the runner commits it. After a Codex run the runner executes nothing the repository controls: it pins the git directory from before the run and runs every git command with the repository's own hooks (`.git/hooks`, `.githooks`, an in-tree `core.hooksPath`), `core.fsmonitor`, every filter and diff driver, external diffs and submodule recursion turned off, and it reads and writes under `.astra/` without following a link (`.astra/` is rebuilt at the start of each run, and only a folder the runner made: it holds `made-by-pipelinekit`). The kit's own git hooks still run; the repository's own commit hooks do not (they would run what Codex wrote), and an `astra: the repository's own commit hooks were not run` line tells the session to read them, then run `astra.py hooks --commit <sha>`: that checks out the commit's parent in a throwaway worktree, stages exactly the commit's changes and commits them with its message, so the repository's hooks see what Codex committed, and removes the worktree again. The commit holds only the paths that changed during the run, and only those: it is made from an index of its own, so what you left (an untracked file, a stray `.env`, something staged) stays as it was. A file that held your edits before the run is read-only to Codex, so your edits are never overwritten or committed as Codex's. Git-ignored files Codex changed (`node_modules`, `.venv`) are named, since the checks may run them. git, `bwrap` and Codex are found on a `PATH` without relative entries and entries in the worktree or `~/.codex`.
  - **Held back for review.** A change under a path with a component that starts with a dot (`.claude/`, `.mcp.json`, `.githooks/`, `.husky/`, `.gitleaks.toml`, `.github/`; a plain `.gitignore`, `.dockerignore`, `.prettierignore`, `.eslintignore` or `.editorconfig` outside a dot folder is committed, as nothing runs it) or to a `CLAUDE*.md` (`CLAUDE.local.md` too) or `AGENTS.md` is configuration that Claude Code, Codex, a hook framework, the secret scan or CI runs or reads. Ignored files that steer an agent (`.claude/settings.local.json`, for one) count too; one that was there before the run is read-only to Codex. The runner leaves it out of the commit, keeps it in `.astra/held-<time>.patch` (against `HEAD`), takes it off the disk once the patch reverses cleanly (a tracked file goes back to `HEAD`, a new one is removed; a held file with your edits from before stays, read-only to Codex) and names the paths on an `astra: held back for review` line. The session applies what is sound with `git apply` and commits it; `built-by` counts that commit as Astra's. A nested repository Codex made is named the same way and left untracked. Held patches stay in `.astra/` across runs. A run whose only changes were held back exits 0 with `nothing to commit`, not 4.
  - **Refused.** When Codex changed a hook (the git directory's `hooks`, a `core.hooksPath` in the tree) or the `.git` file (also by making it a folder), the runner disarms what changed, commits nothing and refuses with `[astra.git-hook]`. When a changed path is on a secret section of the never-stage list, it commits nothing and refuses with `[astra.never-stage]`; the secret is never copied into a patch. When a line Codex added contains `gitleaks:allow`, which would hide it from the kit's secret scan, it commits nothing and refuses with `[astra.gitleaks-allow]`. When Codex changed its own config in `~/.codex` (a `*.toml` there, which the next Codex run reads: `notify`, MCP servers, a provider's URL), the runner puts every such file back as it was, commits nothing and refuses with `[astra.codex-config]`. All of these go to the kit's event log (the rule, never the content). Other never-stage paths (tool caches such as `__pycache__/`, workflow notes under `docs/`) are left out of the commit and stay in the worktree. A staged path that needs a git filter (Git LFS) is not committed: the runner exits 4 and says so.
  - `AGENTS.md` is never written through a link, and a `CLAUDE.md` that links out of the checkout is not copied into it.
  - A run that is killed before these checks (a Bash timeout, for one) leaves a marker in `~/.claude/state`. The next `astra.py status` or `astra.py run` in that worktree checks it first, whether Codex is available or not: it exits 5 with `[astra.git-hook]` when the hooks changed, holds back the dot paths the run changed, puts back Codex's config, and names the rest on an `astra: left uncommitted for review` line (changed by the run or by you since: it cannot tell, so it commits none of it). `/kit` warns while the marker is there, also with `--quick`. A run that is still going is left alone (the marker names its process), and a second `astra.py run` there exits 4.
- **The planner** writes `plan.md` in the loop folder and commits nothing; the run exits 0 when it changed `plan.md` or `changes.md` and 4 when neither changed. The skill runs only the first plan there; a plan loop's fix pass goes to `kit-planner` on Opus.

The model's API calls come from the Codex process, not from the sandboxed commands, so Codex still reaches OpenAI. Anything Codex reads is sent to the model. What stays readable: the rest of the file system outside your home directory, your home's dot folders apart from the secrets and folders above (`~/.codex/auth.json` among them), and any secret under a name or in a place the kit does not know.

## Guarantees and best effort

These hold on every run, and a test holds each:

- Codex and the commands it runs write only in the worktree and `~/.codex`; not in the git directory, not in `/tmp`, nowhere else. Its commands have no network and cannot push.
- Codex gets no token from the environment.
- After the run, the runner's git runs no hook, filter, diff driver, fsmonitor or submodule the repository controls, and the runner writes nothing through a link Codex laid.
- The commit holds no secret path, no line with `gitleaks:allow`, no dot path but the plain ignore and editor files above, no `CLAUDE*.md` and no `AGENTS.md`, and passes the kit's git hooks; it holds no edit you made before or during the run.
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

Each run appends a line to `~/.claude/state/astra-runs.jsonl` (role, branch, commits, patch id, tokens, seconds, exit code) and prints `astra tokens: in N, out N`. The last usage window Codex reported is kept in `~/.claude/state/astra-usage.json`; `astra.py status` and `/kit` show it.

## Exit codes of astra.py run

| Code | Meaning | The session |
|------|---------|-------------|
| 0 | Codex built it and the runner committed it (`astra built: <sha> <subject>`), all of it was held back (`nothing to commit`), or the planner wrote (`astra planned: <paths>`); an `astra: held back for review` line names a patch | reads the held patch, runs the repository's own hooks if named, runs the checks and goes on |
| 3 | Codex or the repository cannot take the work (`fallback: Opus: <reason>`) | starts the Opus agent and says the line |
| 4 | no change, timed out, no commit message, no plan, Codex failed, a path needs a git filter, a git step failed, the git hooks refused the commit, or a run is still going in that worktree | reviews the files an `astra: left uncommitted for review` line names, then runs it once more or reports it; does not switch to Opus |
| 5 | a changed path is on the never-stage list `[astra.never-stage]`, an added line says `gitleaks:allow` `[astra.gitleaks-allow]`, Codex (or a killed run) changed a git hook or the `.git` file `[astra.git-hook]`, or it changed its config in `~/.codex` `[astra.codex-config]`; nothing committed | tells the user |
| 75 | the ChatGPT usage window ran out (`continue from <sha>`) | starts `kit-builder` to continue from that commit |
