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

The counts are the items still open after that round; items without a label are counted as `unlabelled`. The cost comes from the `--tokens` of each `save` and the `--fix-tokens` of the `brief` before the round; a number the session did not pass is `unknown`, never 0. The state keeps the counts per round (`status --json`: `scores[].labels`), and `round` appends one JSON line per round to `<loop>/rounds.jsonl`: `{"round", "panel", "labels", "judge_tokens", "fix_tokens"}`.

## Stop rules

| Rule | When it stops the loop |
|---|---|
| `all-nits` | a round leaves only nits open: no blocker, no should |
| `two-dry` | two rounds in a row with no blocker and no should; the backstop when `all-nits` is off |
| `docs-only` | the fixes after a round changed only documentation, comments, blank lines or formatting, measured at the next `brief` between the round's commit and the new head; leading whitespace counts as code in `.py`, `.yml`, `.yaml`, `.sh`, `.mk` and Makefiles, rendered pages and files the judged base's `.gitattributes` marks generated are left out, and a changed lockfile is never docs-only |
| `growth` | the fixes after a round added more than 400 lines (`Judge growth: N` sets the limit), measured the same way, generated files and lockfiles left out |

All four are on by default. Turning one off means that rule never ends a loop; the others and the round budget still do.

An early stop prints one line, in `round`, `brief` and `status`:

```
Stopped early (<rule>): <why>. Turn it off with 'Judge rules off: <rule>' (references/stopping.md).
```

`all-nits` and `two-dry` end the loop like a used budget: the closing line reads `Stopped early by <rule> after round <n>` and names `loop.py leftovers`; what is still open becomes follow-up issues (the closing report). With a blocker open the loop ends `blocked` instead and you ask the user. `docs-only` ends it the same way when no blocker and no should is open; with a real catch open, the fixes since the round were meant for it and are not judged, so the loop ends `blocked` (exit 3) and you ask the user. `growth` always ends `blocked`: the added lines are not judged. The ship gate does not pass a `blocked` loop.

To go on after an early stop, `loop.py resume --note <summary>` reopens the loop; the next `brief` judges the fixes, and the rule that stopped it does not fire again in that loop. The other rules still do.

The stop rules count the labels of the open items, not later items: a should raised after the list closed makes that judge's verdict `CHANGES`, but it does not keep the loop open. A loop judged to 10 (`Judge to 10:`) never stops early, nor does a final round. `docs-only` and `growth` apply to build loops only, and not when the base moved since the round. A `docs-only` or `growth` stop, measured at `brief`, is logged as a line in `rounds.jsonl`: `{"stop", "round", "fix_tokens"}`; an `all-nits` or `two-dry` stop writes no such line: `round` and `status` name it, and the state keeps it under `stop`.

## Defaults you can turn off

| Default | What it does | Turned off |
|---|---|---|
| `round-cap` | the round budget is 4 rounds | the default budget is 5 rounds; a `Judge rounds:` line still wins |
| `combined-final` | Older helpers used this rule for a combined final round. New loops already default to a full final round. | Accepted for compatibility. A `Final round:` line still takes precedence. |

**The round cap.** A plan, a build and a stack get 4 rounds each, a change on a high-risk path too. A `Judge rounds: N` line sets another number for new loops. The token budget (2.5M by default, or a `Judge budget:` line) can give a large change fewer rounds at `start`, shown on its `Round cap:` line, and can end a loop sooner. Changing `Judge rounds:` or updating the kit leaves an open loop's saved budget in place. `start` still takes `--high-risk` and records it, but it no longer changes the number of rounds.

The round budget of an open loop can grow. With the user's approval, `loop.py resume --rounds N --note <summary>` adds 1 to 5 rounds after an early stop or an `ask`, `blocked` or `spent` outcome. For `spent`, also pass `--tokens N` to increase the token budget. At the cap, the helper can add a round for the strongest judge (T3) or to continue a `Judge to 10:` loop. The token budget still applies, and a stack gets at most 5 rounds in all, including the final round.

**The panel.** By default, full-panel loops and stacks run the six roles separately in round 1 and the final round. Each middle round runs three combined judges at high effort, pairing `correctness+tests`, `security+operations` and `user-experience+scope`. Once every combined judge gives 10, `round` exits 1 with "Final round: every combined judge is at 10". All six roles read the work in full, even if the combined judges already read it in full. A score below 10 there sends the fixes back to the combined judges, subject to the usual budget and stall rules. A stack counts its final read within the round cap, even with a budget of one round. Other loops can run a final round past the cap. The token budget still applies.

**Choosing the final panel.** `Final round: full` is the default. With `Final round: combined`, the combined judges can finish the loop themselves. Only a judge whose 10 rests on less than a full read of the current work needs another read. `start --full-final` overrides that setting for one loop. `start` prints the schedule on its `Panel by round:` line and saves the choice. The state, `status`, `rounds.jsonl` and `scorecard.md` identify the panels. The loop compares scores only within the same panel.

**After an update.** Existing loops keep their saved final panel. To switch an open loop from a combined final round to a full one, abandon it and restart it with `start --full-final`.

**Stalls.** A build stalls when two rounds in a row stay below the best average so far of their own panel plus 0.2: a round of the other panel neither counts nor resets that count, the first round of a panel leaves it as it is, and so does a round with every judge at 10 that rises no further. A plan compares each round with the round before; a panel change or a final round below 10 starts its count over. A loop of one judge (`general`) or of the judges a `Judges:` line chose keeps its judges every round.

## Turning a rule off

One line in the project's `CLAUDE.md` (or `.claude/CLAUDE.md`) on its base branch, read at `start` like the other judge lines:

```
Judge rules off: all-nits, docs-only
```

The names are the rule and default names above, separated by commas; `all` turns every one off. A name that is not a rule is dropped with a note. `start` prints the line it used.

## Credit

The reviewer brief (the blocker, should and nit labels, the verdict, the rule that a test request is a nit unless it names a realistic regression, and stopping after rounds with no real catch) follows the `sol-loop` reviewer rules of [t3dotgg/tstack](https://github.com/t3dotgg/tstack), MIT licence.
