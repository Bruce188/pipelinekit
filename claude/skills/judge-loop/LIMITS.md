# Limits

- `start` prints "fallback: the judge and the sweeper are not limited to reading by their tools" for a loop with `--agents fallback`, and `brief` when it switches a loop to fallback: the judge's read-only rule then rests on its role text alone.
- `start` and each codex brief print "codex: the codex judge is not limited to reading by its tools; ..." when `Second family: codex` puts it on the panel: only the Codex sandbox (`--sandbox read-only`) holds it, and its commands can read any file the user can read.
- The diff files of a round (`judge/r<N>.diff`, `hunks.patch`, `stack/pr<N>.patch`) are not filtered for secrets: a path that looks like one (`.env`, a key) stays in. Such a file stays off the branch.
- What the record proves: the record says results were saved, not that a judge ran or judged well. It is a local file the session can write or remove.
- `accept`, `settle`, `skip` and `--user-ok` rest on the session's word, like `record --tester session` of the ship skill.
- Coverage: a build needs no plan loop, and commits after the judged one are covered by the acceptance test.
- With `--agents fallback` the sweep agent has write tools: SWEEP.md, Limits.
- The panel and the size are taken once, at `start`: a change that grows afterwards is not measured again.
- A combined judge reads for two roles in one run: a round after the first costs three runs instead of six, and only `--full-final` or `Final round: full` has the six roles read everything once more.
- The user-level `Judge loop: off` is a local file the session can edit, and no permission rule of the kit guards it.
- The installed agent files, the role files and `loop.py` are local files as well: a session can edit them without a prompt, and only `/kit` shows it, under "Changes since install".
- A full read cannot be proven: the judge states it, and a 10 without the statement does not count.
- Token numbers are what the session passes, the plan usage too; the helper measures nothing. The estimate and the round cap rest on the input's size and a fixed cost per judge run, not on a measurement.
- A closed list rests on each judge's split between blocking and later: a later item holds nothing back, and only `followups.md` keeps it. Scope lines match by name: a path term matches a changed file, a folder it lies in, or its name.
- `base moved` (a whole read) means the merge-base moved: a base commit not merged into the work branch brings none.
- Leaving out a judge is only as right as `map.md`: a wrong map can hide a change from a judge until its next full read, which comes at the latest in the final round or, on the last round of the budget, before its 10.
