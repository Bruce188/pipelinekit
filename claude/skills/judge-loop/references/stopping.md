# Stopping a judge loop

A loop ends `done` when every judge gives 10. This file says when it stops before that, what the judges' labels mean, and how a project turns each rule off. `SKILL.md` points here.

## Labels and the verdict

Every item a judge raises carries a `"label"`:

- `blocker`: an acceptance criterion is not met, or the change does not do what it is for. It goes in `"blocking"`.
- `should`: a real bug that callers will hit. It goes in `"improvements"`.
- `nit`: everything else, in `"improvements"`. A request for a test is a nit unless the judge names a realistic regression and why the existing checks miss it. Rare edge cases and polish are always nits.

A blocker or a should is a real catch. A judge ends its answer with `"verdict"`: `APPROVE` when it raises no blocker and no should, else `CHANGES`. `save` refuses an answer without a verdict, an item without a valid label, a blocker in `"improvements"`, a should or nit in `"blocking"`, and an `APPROVE` with a real catch, naming the field. The 0 to 10 score stays; the stop rules read the labels, not the score.

A result saved by an older helper, without labels, still loads. Its items count as real catches, so they never stop a loop early.

## What `round` and `status` show

After each round `round` prints, and `status` repeats for every round:

```
Labels r2: 0 blocker, 1 should, 4 nit; cost: judge tokens 182000, fix tokens 41000
```

The counts are the items still open after that round; items without a label are counted as `unlabelled`. The cost comes from the `--tokens` of each `save` and the `--fix-tokens` of the `brief` before the round; a number the session did not pass is `unknown`, never 0. The state keeps the counts per round (`status --json`: `scores[].labels`), and `round` appends one JSON line per round to `<loop>/rounds.jsonl`: `{"round", "labels", "judge_tokens", "fix_tokens"}`.

## The rules

| Rule | When it stops the loop | On by default |
|---|---|---|
| `all-nits` | a round leaves only nits open: no blocker, no should | yes |
| `two-dry` | two rounds in a row with no blocker and no should; the backstop when `all-nits` is off | yes |
| `docs-only` | the fixes after a round changed only documentation, comments, blank lines or formatting, measured at the next `brief` between the round's commit and the new head | yes |
| `growth` | the fixes after a round added more than 400 lines (`Judge growth: N` sets the limit), measured the same way | yes |
| `round-cap` | the round budget is 3 rounds, or 5 with `start --high-risk` | yes |
| `combined-final` | rounds after round 1 run three combined judges, and no full-panel final round follows them | yes |

An early stop ends the loop like a used budget: `round` or `brief` prints `Stopped early: <why>` and the closing line names `loop.py leftovers`; what is still open becomes follow-up issues (the closing report). When a blocker is still open, the loop ends `blocked` instead and you ask the user, as for a used budget. A loop judged to 10 (`Judge to 10:`) never stops early, nor does a final round. `docs-only` and `growth` apply to build loops only, and not when the base moved since the round.

**The round cap.** Pass `--high-risk` to `start` when the change touches security, auth, permissions, data loss or concurrency: the loop then gets at least 5 rounds. A `Judge rounds: N` line sets the cap for every loop of the project; `--high-risk` still raises it to 5. A stack keeps at most 5 rounds.

**The panel.** In a full-panel loop round 1 runs the six roles and every round after it three combined judges at high effort, each for two roles: `correctness+tests`, `security+operations`, `user-experience+scope`. `start --full-final` brings back the final round of the six roles: once every combined judge gives 10, `round` exits 1 with "Final round: every combined judge is at 10", the full panel reads everything once, and a score below 10 there starts another combined round. That final round may run past the budget. The state, `status` and `scorecard.md` name the panel of each round; a gain is counted only between rounds of the same panel.

**Stalls.** A build stalls when two rounds in a row stay below the best average so far of their own panel plus 0.2: a round of the other panel neither counts nor resets that count, the first round of a panel leaves it as it is, and so does a round with every judge at 10 that rises no further. A plan compares each round with the round before; a panel change or a final round below 10 starts its count over. A loop of one judge (`general`) or of the judges a `Judges:` line chose keeps its judges every round.

## Turning a rule off

One line in the project's `CLAUDE.md` (or `.claude/CLAUDE.md`) on its base branch, read at `start` like the other judge lines:

```
Judge rules off: all-nits, docs-only
```

The names are the rule names above, separated by commas; `all` turns every rule off. A name that is not a rule is dropped with a note. Turning off `round-cap` sets the budget to 5 rounds; turning off `combined-final` runs the full panel in the final round, as `--full-final` does. `start` prints the line it used.

## Credit

The reviewer brief (the blocker, should and nit labels, the verdict, the rule that a test request is a nit unless it names a realistic regression, and stopping after rounds with no real catch) follows the `sol-loop` reviewer rules of [t3dotgg/tstack](https://github.com/t3dotgg/tstack), MIT licence.