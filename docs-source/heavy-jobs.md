---
diataxis: how-to
---

# Heavy jobs

Use the gate to share slots for builds and tests across projects that use the same [kit state directory](hooks.html#rule-ids-and-the-event-log). Wrap each job separately.

```bash
python3 ~/.claude/hooks/heavy_gate.py -- make test
python3 ~/.claude/hooks/heavy_gate.py status
```

## Set the heavy slots

Without G-Helper the gate defaults to one heavy slot. To run up to two heavy jobs at once, set this in the environment that starts the gate in every participating session.

```bash
export PIPELINEKIT_HEAVY_SLOTS=2
```

Use `0` to hold heavy jobs, `1` for one slot or `2` for two. Other values stop admission with an error. The override takes precedence over G-Helper and selects the corresponding power tier. Unset it to resume automatic selection. Restart waiting gates to pick up environment changes.

The gate reads G-Helper from `$APPDATA/GHelper/config.json`, a single matching Windows profile under WSL, or the path in `PIPELINEKIT_GHELPER_CONFIG`. It allows two slots at 40 W or higher and one below that, reduced by one for firmware profiles 0 and 2. A job over a lowered limit pauses after four minutes and resumes when it fits. The pause reaches the job's process group. If a stopped process holds the pool lock for five seconds, a new gate reports the timeout and exits without starting its job.

The status command shows slot use and queues. High load and project quiet windows can delay a job even with a free slot. Agents named `claude` or `codex` use a separate pool with limits of one, two and four agents across the three tiers. Set `PIPELINEKIT_AGENT_SLOTS` to three comma-separated limits to change those caps.

## Check permissions

In Claude Code, run git, gh, docker, podman, curl, wget and database clients outside the gate so their permission checks can see them. A target such as `make docker` is fine. The guard checks Bash deny and ask rules against the gated command, including quotes and redirections, and again without wrappers like `nice` or `timeout`. It reads managed, user, project, local and session command-line settings. If it cannot read the session rules, run the command directly.
