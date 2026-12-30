# Judge loop: details

`SKILL.md` points here for the finer points of agents, folders and cost.

## Agents and folders

- A planner or builder prompt may name the notes file of its area instead of
  sending the agent to read the code again.
- Two branches built from one plan loop get two build folders.
- The agents choice is stored and shown by `status`; `brief --agents kit` or
  `brief --agents fallback` changes it on a running loop.

## Cost and reads

- The cost so far counts a judge saved without `--tokens` at its estimate.
- `base moved` (every judge reads the whole work) means the merge-base with
  the base branch moved: a commit on the base branch that is not merged into
  the work branch does not bring a full read.
- A combined judge reads for two roles in one run: a round after the first
  costs three runs instead of six, and only `--full-final` or
  `Final round: full` has the six roles read everything once more (from 3
  rounds on).
- With `--agents fallback` the sweep agent has write tools: `SWEEP.md`, Limits.
- `start` and each codex brief print "codex: the codex judge is not limited to
  reading by its tools; ..." when `Second family: codex` puts it on the panel:
  only the Codex sandbox (`--sandbox read-only`) holds it, and its commands can
  read any file the user can read.
- Scope lines match by name: a path term matches a changed file, a folder it
  lies in, or its name.
