# Judge loop: a cloud session

`SKILL.md` points here for a loop that runs in a cloud session.

## Before the loop

1. Install the kit and check it, in the checkout you work on:
   `python3 ~/.claude/skills/kit/check.py --cloud`. Every `[fail]` line is
   something that stops the export later: fix it before anything is judged.
2. The kit was installed in this session: its agents load only when a session
   starts. When the agent list does not show `kit-judge`, start with
   `--agents fallback`. When `/judge-loop` or `/ship` is not in the skill list
   either, read their `SKILL.md` under `~/.claude/skills/` and follow it.
3. `gh pr` and `gh issue` do not work there. The helpers read the same facts
   with `gh api` by themselves; `loop.py leftovers --file` opens its issues that
   way too. Hints for creating issues and reading pull requests use `gh api`.
   Use `gh api` yourself where a step names `gh issue edit`.

## The loop

Every command of the loop is the same. The full test run of a commit is the CI
run on it: push, then `ship.py green`. Run only the tests of the files you
touch in the session. A question for the user cannot be asked while nobody
watches: a loop that ends in `ask`, `blocked` or `spent` is exported as it is,
and the user answers on their machine (`accept`, `settle`).

## Merging, or sending the records

The cloud session can merge itself: `ship.py merge`, with every gate. To merge on
another machine, or when it says that this session may not merge, send the records.

Once the loop ended and the acceptance test is recorded, both on the pushed
head: `python3 ~/.claude/skills/ship/ship.py export`. On the machine that
merges, with the branch checked out and up to date: `ship.py import`, then
`loop.py status` (the same rounds, scores, models and tokens, and an `Imported:`
line) and `ship.py merge`.
Write findings without coded characters such as `\u0069`, `%69` or `&lt;`: a line
that holds one is not sent. A code with an empty line in it is not recognised.

The judges' answers stay where they were written, and a new round needs them. So
the user can answer an imported loop (`accept`, `settle`, `leftovers --file`,
`finish`), but more rounds run in the session that made it: `resume` there, then
export again. When that session is gone, `abandon` it here and start a new loop.

## What an imported record proves

As much as a local one, and no more: results were saved for this commit of this
branch of this repository, whole and unchanged since the export, by a session
whose account can write to the repository. It does not prove that a judge ran.
An account with write access could have made it by hand, as a session can write
a local record by hand.
