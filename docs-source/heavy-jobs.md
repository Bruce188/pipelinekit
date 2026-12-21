---
diataxis: how-to
---

# Heavy jobs

Use one gate for headless jobs across projects and sessions on the same machine. Run `/kit status` in Claude Code to see how many slots are in use and which processes are waiting.

## Run a job

The installer puts the command in `~/.claude/hooks/`. If you installed into a different `CLAUDE_HOME`, use its `hooks/` directory. Put the gate before each heavy command and pass its arguments after `--`.

```bash
python3 ~/.claude/hooks/heavy_gate.py -- claude -p --agent kit-builder < build-brief.txt
python3 ~/.claude/hooks/heavy_gate.py -- claude -p --agent kit-judge < judge-brief.txt
python3 ~/.claude/hooks/heavy_gate.py -- claude -p < acceptance-brief.txt
python3 ~/.claude/hooks/heavy_gate.py -- codex exec - < brief.txt
python3 ~/.claude/hooks/heavy_gate.py -- make test
```

The kit's instructions use this form for headless builders, judges, acceptance testers and Codex runs. Leave light commands, interactive sessions and native Agent calls outside the gate. An agent starting a gated job from its Bash tool runs it in the background, since a tool timeout would stop the job while the gate waits. Run git, gh, docker, curl, wget and database clients directly: the permission rules match a command's first word, so bash-guard refuses them behind the gate. The gate schedules only commands you wrap. Wrap each job separately. Nested calls inherit the outer job's slot while the outer gate runs.

The command runs at nice 19 with its usual arguments, input, output and exit status. The gate stays as its parent, holds the slot until the command exits and passes on `SIGINT`, `SIGTERM` and `SIGHUP`. A process the command leaves running does not keep the slot, and queues for a new one if it calls the gate after the gate has ended. On Linux the command ends with the gate, even when the gate is killed. The gate uses `flock` under `~/.local/state/pipelinekit/heavy/`. Keep the same [kit state directory](components.html#rule-ids-and-the-event-log) in all projects and sessions that share slots. Separate accounts or WSL distributions with separate state directories have separate pools. A sandbox that cannot write the locks runs the job immediately.

## Power modes

The gate reads G-Helper's `config.json` before each admission and on each retry. It looks in `$APPDATA/GHelper/` or, from WSL, under `/mnt/c/Users/<user>/AppData/Roaming/GHelper/`. Where several Windows accounts have a config, or the file lives elsewhere, set `PIPELINEKIT_GHELPER_CONFIG` to the full file path in your shell environment. Missing or unreadable settings give one heavy slot.

For the active `performance_mode` N, the sustained power limit (SPL) is `limit_total_N` in watts. The firmware profile is `mode_base_N`. Built-in modes default to their own id if the base is absent. Custom modes use their own numbered fields. You can rename a mode freely.

| SPL | Base 1 | Base 0 or 2 |
|---|---|---|
| 40 W or higher | 2 slots | 1 slot |
| Below 40 W | 1 slot | Light jobs only |

For example, Night at 15 W on base 1 keeps one job moving overnight. Silent at 15 W on base 2 pauses new heavy jobs. Existing jobs finish, even if the new limit is lower, so the number of running heavy jobs drops only as they end. A long builder or judge run can keep it above the new limit for more than five minutes. Waiting jobs check again every second.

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

This shows the same tier, slot use and queue as `/kit status`. A waiting job prints `heavy_gate.py: waiting (<reason>)` on standard error when its wait starts or the reason changes: `quiet window`, `light only`, `slots full`, `load`, or `queue` when an earlier job is waiting for the same slot. Waiting jobs start in arrival order. A job held by its own project's quiet window does not hold up the others. A waiting job consumes no slot. When a slot is available, a one-minute system load of at least 16 at two slots or 10 at one slot delays the start. After 15 minutes spent waiting on load, the job may start despite high load. It still needs a free slot, an open window and a mode that allows heavy work.

The [event log](components.html#rule-ids-and-the-event-log) records tier changes, wait reasons, elapsed time when a job resumes, forced starts and unavailable locks. It omits command arguments and prompts. Run `/kit` for recent activity by rule.
