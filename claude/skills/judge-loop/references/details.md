# Judge loop: details

`SKILL.md` points here for the finer points of agents, folders and cost.

## Agents and folders

- A planner or builder prompt may name the notes file of its area instead of
  sending the agent to read the code again.
- Two branches built from one plan loop get two build folders.
- The agents choice is stored and shown by `status`; `brief --agents kit` or
  `brief --agents fallback` changes it on a running loop.

## Standalone judging

For a review, study check or pull request check outside a plan or build, use
`python3 ~/.claude/skills/judge-loop/loop.py start job --name <name> --input <file>`.
Use one stable name per piece of work, including when asking to judge it again.
If a result already exists outside the helper, name it and ask what decision
a fresh result would change before starting. Keep the old result unless the
user names a decision.

Give the path from the repository root to a plain text file of up to 1 MB
containing the work, such as a study or an exported diff. Leave secrets out.
The helper measures the file and copies it to `docs/loops/<name>/job/input.md`.
It uses one general judge by default, or the project's panel or `--panel full`.
Report the estimate and cap, write the checks in that folder's `criteria.md`,
then follow step 5 of the skill. There is no planner, build or sweep.

Use `--kind job --name <name>` to select this job alongside other loops.
Report the findings. For another round on revised work, update the local
`input.md` and record the changes in `changes.md`. A review alone gives no
permission to change the original. Each brief keeps its own `input.r<N>.md`.
Each brief measures the revised input for that round, keeping earlier costs and the original round cap.
At a budget stop, show the cost, scores and open items before asking. On
approval use `resume --tokens N --note <summary>`, adding `--rounds N` when
the round cap also ran out. A finished job leaves the build record alone.

## Cost and reads

- The cost so far counts a judge saved without `--tokens` at its estimate.
- `base moved` (every judge reads the whole work) means the merge-base with
  the base branch moved: a commit on the base branch that is not merged into
  the work branch does not bring a full read.

## A state too big to save

- `state.json` holds at most 5 MB. A command whose new state is larger is
  refused with exit 2, keeps the saved state and puts every file it wrote,
  moved or removed in the loop folder back as it was; its last line says so, or
  names the files it could not put back. Once the cause is fixed, the same
  command runs as if the first run had not happened.
- `leftovers --file` checks that the issue numbers fit before it opens an issue.
