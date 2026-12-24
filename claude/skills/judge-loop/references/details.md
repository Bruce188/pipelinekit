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
