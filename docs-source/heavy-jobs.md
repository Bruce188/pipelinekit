---
diataxis: how-to
---

# Heavy jobs

Use one gate for headless jobs across projects and sessions on the same machine. It counts two kinds of job apart:

- Agents: a command named `claude` or `codex` (`claude -p`, `codex exec`). They mostly wait on the network, so several share the machine.
- Heavy commands: anything else you wrap, such as test suites, browser runs and builds, including those an agent starts.

Run `/kit status` in Claude Code to see the tier, heavy slots in use, agents running and which processes are waiting.

## Run a job

The installer puts the command in `~/.claude/hooks/`. If you installed into a different `CLAUDE_HOME`, use its `hooks/` directory. Put the gate before each heavy command and pass its arguments after `--`.

```bash
python3 ~/.claude/hooks/heavy_gate.py -- claude -p --agent kit-builder < build-brief.txt
python3 ~/.claude/hooks/heavy_gate.py -- claude -p --agent kit-judge < judge-brief.txt
python3 ~/.claude/hooks/heavy_gate.py -- claude -p < acceptance-brief.txt
python3 ~/.claude/hooks/heavy_gate.py -- codex exec - < brief.txt
python3 ~/.claude/hooks/heavy_gate.py -- make test
```

The kit's instructions use this form for headless builders, judges, acceptance testers and Codex runs, and for test suites, browsers and builds inside them. Leave light commands, interactive sessions and native Agent calls outside the gate. An agent starting a gated job from its Bash tool runs it in the background, since a tool timeout would stop the job while the gate waits. Run git, gh, docker, curl, wget and database clients directly: the permission rules match a command's first word, so bash-guard refuses them behind the gate. The gate schedules only commands you wrap. Wrap each job separately. A job inside a heavy command, and an agent inside an agent, runs on the outer slot while the outer gate runs: the nested gate becomes the command, in the outer command's process group. A heavy command inside an agent takes a heavy slot of its own.

The command runs at nice 19 with its usual arguments, input, output and exit status. The gate stays as its parent and holds the slot until the command exits. Like `timeout`, it runs the command in its own process group, so give it input from a file or pipe rather than the terminal. `SIGINT`, `SIGTERM` and `SIGHUP` go on to the whole group, and a cancelled job keeps its slot until its last worker has ended. A process the command starts in a new session does not keep the slot, and queues for a new one if it calls the gate after the gate has ended. When the gate or its process group is killed, or the command is killed directly, its workers end too, and the slot frees once they have. The gate uses `flock` under `~/.local/state/pipelinekit/heavy/`. Keep the same [kit state directory](components.html#rule-ids-and-the-event-log) in all projects and sessions that share slots. Separate accounts or WSL distributions with separate state directories have separate pools. A sandbox that cannot write the locks counts no slots, but a job still waits out a quiet window and light only.

## Permission rules behind the gate

Claude Code's permission rules match the start of the command, which for a gated job is `python3 …/heavy_gate.py --`. bash-guard therefore checks the command behind the gate against the Bash `deny` and `ask` rules of the managed policy settings (`/etc/claude-code/managed-settings.json` and `managed-settings.d/*.json`, under `/Library/Application Support/ClaudeCode/` on macOS), the user settings (`~/.claude/settings.json`, and `$CLAUDE_CONFIG_DIR/settings.json` when that is set), the project and local settings (`.claude/settings.json`, `.claude/settings.local.json`), and the session's own command line (`--settings`, `--disallowedTools`): `python3 ~/.claude/hooks/heavy_gate.py -- npm publish` is refused under `Bash(npm publish*)`, and `-- rm -rf build` is asked about under `Bash(rm -rf *)`, just as the bare commands would be (`gate.deny-rule`, `gate.ask-rule`). It matches the command from the word after `--`, and again without wrappers such as `nice`, `timeout` and `env`. It reads the command line of the nearest `claude` process above the hook from `/proc`. Where it cannot read those rules, it refuses every gated command (`gate.unknown-rules`) and you run the command without the gate: a hook with no `claude` process above it, a `--settings` file it cannot read, and, on macOS, where `ps` joins a command line's words, any session started with `--settings` or `--disallowedTools`. Rules it cannot see at all, such as server-managed settings or a macOS configuration profile, still do not reach a command behind the gate. It also refuses git, gh, docker, podman, curl, wget and database clients there, including behind `nice`, `ionice`, `flock`, `strace`, `xargs`, `bash -lc` and similar launchers. Allow rules stop matching, so a headless job outside bypass mode is asked about a gated test run. Allow each gated command you need on its own, for example `Bash(python3 ~/.claude/hooks/heavy_gate.py -- pytest *)` or `Bash(python3 ~/.claude/hooks/heavy_gate.py -- npm test*)`. A blanket `Bash(python3 *heavy_gate.py -- *)` allows every command behind the gate that none of your `deny` or `ask` rules and none of bash-guard's refusals match.

## Power modes

To set the limit with or without G-Helper, export `PIPELINEKIT_HEAVY_SLOTS=2` in the shell that starts the gate. Use `0` for light only, `1` for one heavy slot or `2` for full. Other values stop new jobs with an error. This selects the power tier, including its agent cap. Set the same value in every session sharing the pool. Unset it to resume automatic selection.

The gate reads G-Helper's `config.json` before each admission and on each retry. It looks in `$APPDATA/GHelper/` or, from WSL, under `/mnt/c/Users/<user>/AppData/Roaming/GHelper/`. Where several Windows accounts have a config, or the file lives elsewhere, set `PIPELINEKIT_GHELPER_CONFIG` to the full file path in your shell environment. Missing or unreadable settings give one heavy slot.

For the active `performance_mode` N, the sustained power limit (SPL) is `limit_total_N` in watts. The firmware profile is `mode_base_N`. Built-in modes default to their own id if the base is absent, and to a stock limit if G-Helper stores none: 30 W for Balanced, 45 W for Turbo and 15 W for Silent. Custom modes use their own numbered fields; one without a limit gets one heavy slot. You can rename a mode freely.

| SPL | Base 1 | Base 0 or 2 | Agents |
|---|---|---|---|
| 40 W or higher | 2 heavy slots (full) | 1 heavy slot | 4 at full |
| Below 40 W | 1 heavy slot | Light jobs only | 2 at one heavy slot, 1 at light only |

For example, Night at 15 W on base 1 keeps one heavy command and two agents moving overnight. Silent at 15 W on base 2 holds back new heavy commands; one agent can still run. Waiting jobs check again every second.

To change the agent caps, set `PIPELINEKIT_AGENT_SLOTS` to three whole numbers for light only, one heavy slot and full, such as `1,2,4` (the default), in the environment the gate runs in. Anything else gives the defaults. An agent starts only while at least 3 GB of memory is available; on a small VM, a devcontainer or a memory-capped WSL, set `PIPELINEKIT_AGENT_MEMORY_GB` to a lower number, such as `1.5`, or `0` to turn the check off.

A lower limit applies to new starts at once. A heavy command that no longer fits keeps running for four minutes, so a short one can finish, then the gate pauses it (`SIGSTOP` to its process group) until it fits again, so the number of running heavy commands drops within five minutes. Commands in the lower slots go first. A paused command keeps its slot and prints `heavy_gate.py: paused (over the limit)`, then `heavy_gate.py: continued`. Running agents are never paused: a paused agent would lose its connection, so their number drops as they end.

A pause has limits. It stops only the command's own process group: a worker that starts its own group or session, such as some browsers and build servers, keeps running. A paused test run's wall-clock timeouts and network connections can fail once it continues, so a paused suite may report errors that are not its own. At light only, every running heavy command stays paused until the mode allows heavy work again. To let running heavy commands finish instead, set `PIPELINEKIT_HEAVY_PAUSE=0` in the environment the gate runs in; a lower limit then holds back new starts only.

## Set quiet windows

In the project's `.pipelinekit.json`, list the local times when heavy jobs should wait.

```json
{
  "quiet_windows": ["12:00-13:00", "22:30-06:00"]
}
```

The gate looks up from the working directory to the repository root and uses the nearest file. Windows repeat daily. They include the start and exclude the end, so the overnight example lets jobs start at 06:00. Invalid entries and equal endpoints have no effect. Removing the list lifts the restriction on the next check.

## Check a wait

```bash
python3 ~/.claude/hooks/heavy_gate.py status
```

If another process holds the pool lock for five seconds, the gate reports a timeout. A new job exits without starting. Retry after the lock holder resumes.

This shows the same tier, slot use and queue as `/kit status`. A waiting job prints `heavy_gate.py: waiting (<reason>)` on standard error when its wait starts or the reason changes: `quiet window`, `light only`, `slots full`, `memory`, `load`, or `queue` when an earlier job of the same kind is waiting. Waiting jobs of each kind start in arrival order. A job held by its own project's quiet window does not hold up the others. A waiting job consumes no slot.

When a slot is available, the one-minute system load can still delay the start. For a heavy command the limit is 16 at two slots and 10 at one slot. For an agent it is 0.6 times the number of hardware threads, 12 on 20 threads, and an agent also waits while less than 3 GB of memory is available. After 15 minutes spent waiting on load, a heavy command may start despite high load. It still needs a free slot, an open window and a mode that allows heavy work. An agent never starts on high load or low memory, however long it waits, so agents cannot crowd out heavy work.

The [event log](components.html#rule-ids-and-the-event-log) records tier changes, wait reasons (`agent, ` in front for an agent), elapsed time when a job resumes, forced starts, pauses and unavailable locks, and the waits of a job that runs without the lock directory. It omits command arguments and prompts. Run `/kit` for recent activity by rule.
