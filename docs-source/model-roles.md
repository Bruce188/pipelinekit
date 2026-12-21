---
diataxis: explanation
---

# Model roles

The judge loop (`/judge-loop`) hands its work to three kinds of agent: a planner writes the plan, a builder builds it, and a fixer fixes what the judges found. Judges score the work. When the Codex CLI is installed and signed in, the planner, the builder and the fixer run on GPT-6.3 Astra through Codex. Without Codex, everything runs on Claude as before.

## The split

| Role | With Codex | Without Codex |
|------|------------|---------------|
| Main session (orchestrates, runs the checks, pushes, opens the pull request) | Claude | Claude |
| Planner, builder, fixer | GPT-6.3 Astra through Codex, high effort | Claude Opus (`kit-planner`, `kit-builder`) |
| Judges | Claude (`kit-judge`) | Claude (`kit-judge`) |

The main session stays Claude. It runs the project's checks after every Codex run, and it pushes and opens the pull request itself, so the kit's guard hooks and git hooks still cover everything that leaves the machine. The pull request body names the model that built the change on one line, `Built by: GPT-6.3 Astra through Codex (high effort)` or `Built by: Claude Opus`. A commit counts as Astra's by its patch id, so a rebase onto the base does not turn it into Opus's. Commits carry no attribution.

## When the work falls back to Opus

Before it starts a planner, builder or fixer, the session runs `python3 ~/.claude/skills/judge-loop/astra.py status`. The work goes to Opus when one of these holds, and the session says why in one line (`fallback: Opus: <reason>`):

- the Codex CLI is not installed (looked for on `PATH`, then in `~/.local/bin`);
- Codex is not signed in (`codex login status` fails);
- the ChatGPT usage window is used up: a run that fails with Codex's usage-limit error (its `error` or `turn.failed` event, never a word in other output) writes `~/.claude/state/astra-limit.json`, which holds until the reset time of the window that ran out, or five hours when Codex reported none;
- the kit cannot hide the files of the never-stage list from Codex on this machine (below). Then the machine stays on Opus, and `/kit` says why.

A task that runs out of the usage window in the middle continues on Opus from the last commit: `astra.py run` exits 75 and prints `continue from <sha>`, and the session starts `kit-builder` with the same brief. Any changes Codex had not yet committed stay in the worktree. A stuck task does not switch: no change, a timeout or a Codex error exits 4, and the session runs it once more or reports it.

## How a Codex run is fenced in

`astra.py run --role <role> --prompt-file <file>` runs `codex exec` in the task's worktree:

- **Codex's sandbox.** `sandbox_mode=workspace-write` with `network_access=false`, `exclude_slash_tmp=true` and `exclude_tmpdir_env_var=true`, and `approval_policy=never`. Codex can write in the worktree and nowhere else: not in another directory, not in `/tmp`, not in `.git`. Its commands have no network, so it cannot push. A test runs these flags against the real Codex sandbox and tries both.
- **An outer `bwrap`.** Codex has no setting that stops it reading a file, so the runner starts Codex itself inside `bwrap`: the root is read-only, `/tmp` is a private empty `tmpfs`, and only the worktree and `~/.codex` can be written (`TMPDIR` is `.astra/tmp` in the worktree). The worktree's git directory is mounted read-only again, also when it is `.git` inside a plain checkout, so neither layer alone keeps Codex from `.git/config`; a git config with a token in a remote URL or an `http.extraHeader` is shown to Codex as a copy without it. The sockets under `/run` through which a process could start another outside both layers are hidden: `/run/user/<uid>` (the session bus and `systemd --user`), `/run/dbus`, `/run/WSL` (Windows interop) and `docker.sock`. Codex gets an allowlisted environment (`HOME`, `PATH`, locale, proxy and tool folders, no `XDG_RUNTIME_DIR`), so tokens in environment variables (`GH_TOKEN`, `AWS_*`, API keys) do not reach it. Without `bwrap`, or where `bwrap` cannot hide a file (the runner tries it on a temporary file first), the work stays on Opus.
- **Your home directory, hidden by default.** Its ordinary (not dot) folders and files are hidden, except the folders on the way to the worktree, the main checkout and the install folder of a `PATH` entry or the Codex binary (`~/go` for `~/go/bin`, the entry itself otherwise); beside those, every other entry is hidden too. Home's dot files are hidden as well (`~/.bash_history`, `~/.claude.json`, `~/.git-credentials`, `~/.npmrc`). Dot folders stay readable, because tools, their settings and caches live there, except `~/.claude` (every Claude transcript) and the usual login folders: `~/.config/gh`, `~/.config/gcloud`, `~/.docker`, `~/.kube`, `~/.azure`, `~/.gnupg`, `~/.password-store`, `~/.local/share/keyrings`, the fish history and Cargo's credentials. `/mnt` (the Windows drives on WSL) is hidden the same way.
- **Secrets, hidden.** The secret sections of the never-stage list (`.env*`, credentials, keys, credential directories) get `/dev/null` over every matching file and an empty `tmpfs` over every matching directory, in the worktree, in the main checkout of a linked worktree, and three levels deep in your home directory (`~/.ssh`, `~/.netrc`, `~/.config/<app>/credentials.json`). Links are followed to their target; a dangling one is skipped. The runner matches paths with `bash-guard.py`'s own code, so both agree. The workflow notes under `docs/` stay readable: the plan and the judge results live there. `.git` and `node_modules` are not searched.
- **The commit.** Codex cannot write `.git`, so it cannot commit. It writes a conventional commit message to `.astra/commit-msg`, and the runner commits it. Nothing Codex could have written runs during that commit: the runner pins the git directory from before the run, turns off the repository's own hooks (`.git/hooks`, `.githooks`, an in-tree `core.hooksPath`), `core.fsmonitor` and every filter and diff driver, and reads the message without following a link. The kit's own git hooks still run (secret scan, file size limit, commit message format). The commit holds only the paths that changed during the run: what you or the session left in the worktree (an untracked file, a stray `.env`, something staged) stays out of it. When Codex changed a hook, the `.git` file (also by making it a folder) or the secret scan's settings (`.gitleaks.toml`, `.gitleaksignore`), the runner disarms what changed (a scan setting is moved aside to `<name>.astra-refused`), commits nothing and refuses with `[astra.git-hook]`. When a changed path is on a secret section of the never-stage list, it commits nothing and refuses with `[astra.never-stage]`; other never-stage paths (tool caches such as `__pycache__/`, runtime state) are left out of the commit and stay in the worktree. Both go to the kit's event log (the rule, never the content). A staged path that needs a git filter (Git LFS, for one) is not committed: the runner exits 4 and says so. Workflow notes under `docs/` are left out of the commit. `AGENTS.md` is never written through a link, and a `CLAUDE.md` that links out of the checkout is not copied into it. A run that is killed before this check (a Bash timeout, for one) leaves a marker in `~/.claude/state`. The next `astra.py status` or `astra.py run` in that worktree checks the git hooks against it first, whether Codex is available or not, and exits 5 with `[astra.git-hook]` when they changed; `/kit` warns while the marker is there. After a killed run the session runs `astra.py status` before anything else commits in that worktree, the Opus fallback included.
- **The planner** writes `plan.md` in the loop folder and commits nothing; the run exits 0 when the plan is there and 4 when it is not. A plan loop's fix pass changes only `plan.md`, so it runs as `--role planner` too, never as `--role fixer`, whose commit leaves the notes under `docs/` out and would end with no change.

The model's API calls come from the Codex process, not from the sandboxed commands, so Codex still reaches OpenAI. Anything Codex reads is sent to the model. What stays readable: the rest of the file system outside your home directory, your home's dot folders apart from the secrets and folders above (`~/.codex/auth.json` among them), and any secret under a name or in a place the kit does not know.

## The kit's rules reach Codex through AGENTS.md

Codex reads `AGENTS.md`, not `CLAUDE.md`. Every run writes `AGENTS.md` in the worktree from the project's `CLAUDE.md`, and `~/.codex/AGENTS.md` from `~/.claude/CLAUDE.md`, with a first line that says it is generated: `<!-- Generated by pipelinekit from CLAUDE.md (sha256 ...). Edit CLAUDE.md instead. -->`. An `AGENTS.md` without that line is yours and is never overwritten. An untracked `AGENTS.md` and the runner's `.astra/` folder are kept out of git through `.git/info/exclude`.

`python3 ~/.claude/skills/judge-loop/astra.py agents-md` writes it by hand (`--global` for the user-level one, `--check` to only compare). `/kit` warns when a generated `AGENTS.md` no longer matches its `CLAUDE.md`.

## Usage and records

Each run appends one line to `~/.claude/state/astra-runs.jsonl`: the time, the role, the worktree, the branch, the commit before and after, the patch id of the commit, the tokens, the seconds and the exit code, and prints `astra tokens: in N, out N`. The last usage window Codex reported is kept in `~/.claude/state/astra-usage.json`; `astra.py status` and `/kit` show it, for example `40% of the 7-day window used, resets 2026-12-28 10:00 UTC`.

## Exit codes of astra.py run

| Code | Meaning | The session |
|------|---------|-------------|
| 0 | Codex built it and the runner committed it (`astra built: <sha> <subject>`), or the planner wrote the plan (`astra planned: <path>`) | runs the checks and goes on |
| 3 | Codex cannot take the work (`fallback: Opus: <reason>`) | starts the Opus agent and says the line |
| 4 | no change, timed out, no commit message, no plan, Codex failed, a path needs a git filter, or the git hooks refused the commit | runs it once more or reports it; does not switch to Opus |
| 5 | a changed path is on the never-stage list `[astra.never-stage]`, or Codex (or a killed run) changed a git hook or the secret scan's settings `[astra.git-hook]`; nothing committed | tells the user |
| 75 | the ChatGPT usage window ran out (`continue from <sha>`) | starts `kit-builder` to continue from that commit |
