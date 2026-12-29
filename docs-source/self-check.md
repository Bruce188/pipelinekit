---
diataxis: reference
---

# Self-check

`/kit` answers one question: is anything in this install not working? Run it after installing or updating the kit, and when a hook blocks something you did not expect or fails to start. Claude can also run it on its own when a kit hook misbehaves.

## What is checked

| Section | What is checked |
|---------|-----------------|
| Install | Every hook, the event-log helper, the command readers `bash-guard.py` imports (`shellwords.py`, `waitloop.py`, `ghguard.py`, which checks `gh api`, `mergeguard.py`, which checks for a merge, and `gitconfigguard.py`, which checks git config and aliases), the file size check, git hook, skill and agent is present; `kit-judge.md` and `kit-strong-judge.md` each have no frontmatter key but `name`, `description`, `model` and `tools`, and the one tools line `Read, Grep, Glob`; hooks are executable and have LF line endings; `settings.json` is valid, its hook commands point to files that exist (also when they start the script through an interpreter such as `python3`; a hook of your own whose file is gone is a `[warn]`, worded as yours), no kit hook is wired twice on one event where both entries match the same call (a `[warn]`; matchers such as `Bash` and `Edit` never do), attribution is off and the secret deny rules are there; the SessionStart entry of `session-check.py` still has the type `command` and the timeout of 5 seconds the installer wrote, and `disableAllHooks` is not set (each a `[warn]`); the global `core.hooksPath`. A kit file over the file size limit (1,500 lines or 50,000 bytes) is a `[warn]`; the `judge-loop` and `ship` skills, which name another `CLAUDE_HOME` after the install, are measured as the kit ships them; the vendored `frontend-design` skill and the files the limit exempts by default are left out, and `--quick` skips this |
| Changes since install | Each installed file, the agent files included, against the hash recorded at install time; a kit script that lost its executable bit (a `[warn]` with the `chmod +x`); the kit's hook entries and deny/ask rules in `settings.json` (an entry you edited that still runs the kit's script is no problem, see [below](#an-edited-hook-entry)). `--quick` compares only the hooks and git hooks, so a skill script that changed or lost its executable bit shows in the full run only |
| Live probe | Each hook gets input it must block and input it must allow: `git commit --no-verify`, a `docker` mount of `/etc`, `curl` piped into `sh`, `DROP TABLE` through `psql`, a `gh api` write to a branch ref, a `HEAD` file next to `refs/`, a non-conventional commit message, a commit that adds `.env`, which is on the never-stage list, and one that adds a file over the file size limit (each to `pre-commit` and to `pre-merge-commit`), a push to `main`. The session-start check must report an install with nothing in it and say nothing about this one; it gets 6 seconds, and a check that hangs is reported as timed out. Each refusal must also arrive in an event log, which the probe keeps in a temporary directory |
| Environment | python3, Claude Code and gitleaks versions; whether `gh` is installed and logged in; a `gh`, `claude` or `gitleaks` that fails on `--version` is a `[warn]`, and its output is not shown as a version; whether Playwright for python3 is installed, has a browser downloaded and can start chromium, and in a Node project the Playwright its `node_modules` hold; WSL; a repository that sets its own `core.hooksPath`; a Bash sandbox that keeps `gh` from reading its own login file; a `frontend-design` plugin enabled next to the kit's copy, as an `[info]` line that says how to keep one; a GitHub repository in the current directory whose default branch takes a force push or deletion, as a `[warn]` that names `/kit protect` (not in `--quick` or `--no-remote`; `PIPELINEKIT_PROTECT_CHECK=0` switches it off). Only the user-level `settings.json` is read, so a plugin enabled in one project's settings is not reported |
| Updates | Whether the remote of the checkout the install was made from has commits this install lacks: `up to date`, `update available` or `not checked`, with the reason. Shown also without `--verbose`. Information only, never a problem. Not part of `--quick` |
| Activity | What the kit's hooks did in the last 7 days, read from the event log: each rule that blocked, asked, was overridden or failed, with a count and the last time. The 20 newest rules are listed, and a hook that failed within those days is listed even when newer rules fill the 20. A log that cannot be read or was not rotated is a `[warn]`. Lines that are no event (damaged, or of a kind this check does not know) are counted, events dated after now are listed and counted, and of a file over 4 MB only the newest 4 MB are read. See [Rule ids and the event log](hooks.html#rule-ids-and-the-event-log). Not part of `--quick` |

A line is `[fail]` when a guard is missing or does the wrong thing, `[warn]` when something changed but still works (for example a skill file you edited) or a hook failed while it ran, and `[info]` for context. The report's `Result:` line says `healthy`, `working` with the number of warnings, or the number of problems. A `Repair:` line with the command that repairs the install follows it when there is a problem, or a `[warn]` or `[info]` line the installer repairs (such as a checkout ahead of the install); such a line says `fix: run the repair command at the end of the report`, so the command and the checkout path in it appear once. When there is a problem, `Next: run the Repair command above, then /kit again.` ends the report. That command repeats the choices the install was made with: `--git-hooks` or `--no-git-hooks`, as the install manifest recorded the global `core.hooksPath`, and `--no-serena` for an install without serena (a manifest that does not say goes by whether serena is installed). So it does the same with or without a terminal, and `/kit update` runs the installer with the same options. The check itself changes nothing in `~/.claude`.

The report repeats a name from `settings.json` or the install manifest only when it reads as a plain name: a hook's file name, an event, a rule, a version, a branch. A path from `settings.json`, the git config or the install manifest (a hook command's file, `core.hooksPath`, the checkout) is shown the same way, once and without quotes, when it is made of letters, digits, `._@+=,~-`, `/` and single spaces, at most 120 characters; the file of a hook command is read the way a shell reads it, so quotes and what follows `;`, `&&` or `|` are not part of it. Anything else is counted or named as a path that cannot be shown, and not quoted, so a line that sits in one of those files cannot show up as a line of the report. Characters that draw as nothing or change how a line reads are removed. A plain name can still spell a word, so read the report as a list of names, not as advice.

### An edited hook entry

An entry in `settings.json` may start a kit hook in another way than the installer wrote it. Under the same event and matcher (`Write|Edit` is `Edit|Write`) and with the same arguments, it gives one `[info]` line that says it was edited, for example:

| Entry | What the report says |
|-------|----------------------|
| `python3 ~/.claude/hooks/session-check.py`, `python3 $HOME/.claude/hooks/session-check.py`, `/usr/bin/env python3 "<path>"` | `[info]`: edited, still runs the kit's script |
| `python3 <path>; true`, `<path> 2>/dev/null`, `<path> &` | `[warn]`: what is around the script can change its input or drop its answer, so a guard may not block |
| `echo <path>`, `false && <path>`, `python3 -m py_compile <path>`, a comment, another script or other arguments, no entry | `[fail]`: `kit hook no longer wired` |

The check reads the command and starts nothing. It follows `python3`, `env`, `exec`, `command`, `nohup` and `bash -c` (also `sh -c`), `NAME=value` in front, and `cd` or `env -C` to an accessible absolute directory. A missing directory gives a `[fail]`. It accepts `true && <hook>` and a single command in `{ <hook>; }`. It also follows `nice`, `time` and `timeout` with a duration, such as `timeout --foreground -k 2s 5s <hook>`. The check cannot predict whether the script will finish before the timer expires. A command it cannot follow, such as a condition or another wrapper, counts as not running the script.

An entry with `"args"` is started without a shell, so `~`, `$HOME` and a space in its `command` stay as they are: `"command": "python3 ~/.claude/hooks/session-check.py", "args": []` starts nothing. The fix suggests removing `"args"` only if that change alone restores the expected invocation. A missing entry gets the ordinary repair command.

A command prefix such as `PIPELINEKIT_SESSION_CHECK=0` or `env PIPELINEKIT_LOG=0` gives a `[warn]` naming the feature switched off. The check also recognizes `PIPELINEKIT_OPEN_WORK=0` and `PIPELINEKIT_GARDEN=0` on the session hook. It reports these switches in the environment or the settings file’s `env` block, along with Git hook overrides `ALLOW_MAIN_PUSH=1`, `ALLOW_PR_MERGE_PUSH=1` and `PIPELINEKIT_ALLOW_SECRET=1`.

Repair replaces recognized kit commands, including wrapped commands and those blocked by a missing working directory. It restores all the installed argument combinations. It keeps commands it cannot identify. If the check still reports an unverified reference after repair, inspect that entry before removing it. Two command entries with the same script, arguments and condition warn when their matchers overlap, even if only one uses `"args"`.

## When a session starts

The `session-check.py` hook runs `check.py --quick` only on `startup`. It takes well under a second, about a second on a slow machine. On `resume` it only sends Claude a [side session](sessions.html) note; after `/clear` or a compaction it does nothing. The hook itself looks at the `source` Claude Code sends, so an entry wired without a matcher behaves the same. A healthy install, warnings included, gives no output. With a `[fail]` you get one line with the number of problems the quick check found and no text from the report, and Claude is told the same, and that the full `/kit` report, with the live probes, can list more:

```text
pipelinekit: the quick check found 2 problems in this install. Run /kit for the report.
```

After that check, when something waits in the checkout, one more line counts it. Claude gets the same counts, with a `loop.py status --kind <kind> --name <name>` for each loop counted, and is told to open the loop files only when you ask:

```text
pipelinekit: 1 judge loop waits for you (loop.py status).
```

Each count clears by its own step: a loop that stopped for you with `loop.py accept`, `abandon` or `resume`; a loop on hold once its judges or the usage reset let it go on; an item waiting for your answer with an `A:` reply, a `Later:` or an `Issue: #N` line under its `Q:` in `questions.md`, or an `answered:` row in `changes.md`; a failed ship round with a passing one, or by deleting the branch. `PIPELINEKIT_OPEN_WORK=0` turns this line off and leaves the install check on.

Two settings keep the hook from running at all, and `/kit` warns about both: a SessionStart entry of `session-check.py` whose type is no longer `command` or whose timeout is no longer 5 seconds (the installer writes the entry again), and `disableAllHooks`, which switches off every hook, the kit's guards included (the installer leaves it, so remove it from `settings.json` yourself).

The hook never blocks a session. A check that takes longer than 4 seconds is dropped, together with anything it started, and shows up under Activity as `session-check.timeout`. On Linux that includes a process that left the check's process group with `setsid`, also after its parent ended, because the hook adopts what the check leaves behind; elsewhere only the process group is ended. When the hook itself is ended from outside with SIGTERM, SIGHUP or SIGINT, it ends the check first and records `session-check.stopped`. A SIGKILL cannot be caught: then nothing is recorded, and the check is left to end on its own. The hook reads at most 1 MB of the check's report, and waits at most a second for its own input to end. `PIPELINEKIT_SESSION_CHECK=0` in the environment switches it all off, and `/kit` then says so. Only `0` does: `false`, `off` or `no` leave the check on, the same as for `PIPELINEKIT_LOG`, so a switch that is mistyped or means something else never silences the check.

## Running it from a shell

The checker is `claude/skills/kit/check.py`, stdlib only. It also runs outside a session:

```bash
python3 ~/.claude/skills/kit/check.py            # full report: a few seconds, up to 75 if gh or Playwright hangs
python3 ~/.claude/skills/kit/check.py --quick    # no live probes
python3 ~/.claude/skills/kit/check.py --verbose  # also list the checks that passed
python3 ~/.claude/skills/kit/check.py --json     # for scripts
python3 ~/.claude/skills/kit/check.py --days 30  # activity of the last 30 days (1 to 365)
python3 ~/.claude/skills/kit/check.py --session ID  # activity of one session
python3 ~/.claude/skills/kit/check.py --no-remote   # do not ask the remote for updates
python3 ~/.claude/skills/kit/check.py --refresh     # ask the remote now, also when it answered earlier
```

Exit code 0 means healthy, 1 means problems were found, 2 means the checker itself failed. `scripts/verify.sh` runs the same file. The JSON output has an `activity` list with every rule, where the text report shows the 20 most recent, and an `update` object with the state of the update check. It names the checkout only in `repair`, the command that repairs the install; `kit` holds the version, commit and branch.

The repository checks itself the same way. In CI the `install-smoke` job installs the kit into an empty home directory and expects a healthy report, then removes one hook and expects the report to name it. The whole workflow also runs every Monday at 05:17 UTC and can be started by hand (`gh workflow run CI`). A failed scheduled run opens the issue `Weekly self-check failed`, or adds a comment to it while it is open (`scripts/ci-report.sh`); close the issue once a run is green again. GitHub starts scheduled runs from the default branch only, and pauses them after 60 days without activity in the repository.

The comparison data is `~/.claude/pipelinekit/manifest.json`, which the installer writes: kit version and commit, the checkout path and branch, whether serena was registered, a SHA-256 of every installed file, and the `settings.json` entries the kit owns. An install made before this file existed reports `install manifest not found`; run the installer once.

## Updates

The Updates section compares the commit the install was made from with the same branch on `origin` of that checkout. Its line is shown also without `--verbose`. It asks the remote at most once in 24 hours (`git ls-remote`, nothing is fetched) while the other checks run, so a remote that does not answer adds at most what is left of its 5 seconds once they are done. It gives the remote 5 seconds and keeps the answer in `update.json` next to the event log. A remote that did not answer is asked again after an hour, and the line says how long ago it was asked and that `--refresh` asks now. The line says `not checked`, with the reason, when the remote did not answer or lacks the branch, when the checkout the install was made from is gone, is not a git checkout or has no `scripts/install.sh` (then its fix is `git pull --ff-only` in the checkout, then the installer), and when the install manifest holds no branch or a branch name the kit does not take. An available update is an `[info]` line and never changes the result. `PIPELINEKIT_UPDATE_CHECK=0` switches the check off. `--no-remote` uses only an answer it already has and otherwise says `not checked`; `--refresh` asks the remote although it answered earlier. In `--json`, `update.state` is `unknown` when the check did not run, with a `reason` a script can tell apart: `no-checkout`, `no-commit`, `no-branch`, `no-remote` (`--no-remote` without an answer), `unreachable`, `branch-gone` (origin lacks the branch) or `quick` (under `--quick`). Switched off, it is `off` with the reason `switched-off`.

`/kit update` applies an update from inside a session:

1. `update.py plan` fetches the branch and lists the new commits, at most 30, each as one cleaned line. Nothing else changes. A remote that does not answer within 15 seconds ends the plan with `Cannot update: origin did not answer within 15 seconds`, and the fetch itself gets 60 seconds.
2. Claude shows them and asks whether to update.
3. After a yes, `update.py apply --to <commit>` fast-forwards the checkout to exactly the commit the plan listed, runs the installer and then the self-check. Its last line is `Updated <old> -> <new>. Self-check: healthy.`, or the same line with the number of problems or warnings when the new version is installed and its check has something to say. When the installer printed a warning (a `CLAUDE.md` line of yours it moved under `## Local`, say), the line ends with `Installer warning: <the warning>.`, or `Installer warnings (N): ...` naming every one of them. When the installer finished but the self-check did not run, the last line is `Partly updated <old> -> <new>: the installer finished but the self-check did not run (exit N); run /kit, or the command on the By hand line if /kit cannot start.` When the checkout moved but the install did not finish (the installer failed or did not finish), the last line is `Partly updated <old> -> <new>: the checkout is at <new> but the install did not finish; run the command on the By hand line.`, followed by how the installer ended and what the self-check said, and a line `By hand: <command>` above it holds the installer command to run again. `--to` takes the full commit id the plan printed, 40 characters 0-9 and a-f (64 in a SHA-256 checkout); any other value is refused in one line.

An update can bring a `check.py` that does not load, which `update.py` needs. Then `plan` and `apply` say so in their last line, with the error, and a `By hand:` line above it runs `git pull --ff-only` on the checkout's branch and then the installer, so a fixed commit on the remote can still be installed. A checkout on another branch, or on none, is switched back first; without `installer_options.py` the last line names the installer options to give. The same `By hand:` line comes with the refusal of a checkout that has no `scripts/install.sh`, as after an update whose commit removed it, so the installer can come back from the remote.

The installer runs with what was chosen at install time: the global git hooks stay on or off, and serena is not registered where it was skipped. The update is refused, and nothing changes, when the checkout has uncommitted changes, is on another branch or has commits the remote lacks, and when the remote moved after the plan. The same two commands work from a shell:

```bash
python3 ~/.claude/skills/kit/update.py plan              # what would change
python3 ~/.claude/skills/kit/update.py apply --to COMMIT # the full commit id the plan printed
```

## Sandbox and limits

The Environment section warns about one conflict that is easy to miss. When the Bash sandbox is on, a `Read` deny rule for the `gh` login file (`hosts.yml`) also applies to `gh` itself, so `gh` fails in sandboxed commands, and so does `git` over https when it asks `gh` for the token. The line names the fix: add `gh *` to `sandbox.excludedCommands` in `settings.json`, or run `gh` outside the sandbox. Every `Read` deny rule that takes in the login file counts, a broader one such as `Read(~/.config/**)` too, and so does the place `GH_CONFIG_DIR` moves the file to. Excluding a single `gh` command, such as `gh pr list`, leaves the warning on, since the other `gh` commands stay in the sandbox. With `GH_TOKEN` or `GITHUB_TOKEN` set, in the environment or in the `env` of `settings.json`, `gh` does not need the file, and the line is an `[info]`. `GH_ENTERPRISE_TOKEN` and `GITHUB_ENTERPRISE_TOKEN` count only when `GH_HOST` names a GitHub Enterprise Server host, since `gh` uses them for no other host. The line is part of `--quick` too, since it reads settings and starts no program. The session-start check still says nothing about it: it speaks up only on a `[fail]`, and this line is at most a `[warn]`.

For `gh` and Playwright the lines are `[pass]` or `[info]`, never a problem: they are your tools, and `gh auth status` also fails without network. The one exception is a `gh` that fails on `--version`, a `[warn]` as for `claude` and `gitleaks`. Only the exit code of `gh auth status` is used; its output, which names the account and the token's scopes, is dropped. Playwright for python3 starts headless chromium once and closes it, so `/kit` tells `installed, but no browser is downloaded` (fix: `python3 -m playwright install chromium`) apart from a browser that does not start (fix: `python3 -m playwright install --with-deps chromium`). Chromium starts while the other tools are asked, so this adds at most its 30 seconds to the report. In a folder with a `package.json` (up to the top of the git repository) it reads the version from `node_modules/playwright` or `node_modules/@playwright/test` there or in a folder above, up to that top; nothing of the project runs.

Two things are outside its reach. A `permissions.deny` match, or a prompt you declined, leaves no trace to report: Activity lists only what the kit's own hooks did. And the report describes the environment it runs in: another WSL distro, an SSH host or a sandboxed session can differ, so run the check there.

