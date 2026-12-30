# Stopping a judge loop

A loop ends `done` when every judge gives 10. This file says when it stops before that, what the judges' labels mean, and how a project turns each rule off. What the last round leads to, and the one extra round, are in [last-round.md](last-round.md). `SKILL.md` points here.

## Labels and the verdict

Every item a judge raises carries a `"label"`:

- `blocker`: an acceptance criterion is not met, or the change does not do what it is for. It goes in `"blocking"`.
- `should`: a real bug that callers will hit. It goes in `"improvements"`.
- `nit`: everything else, in `"improvements"`. A request for a test is a nit unless the judge names a realistic regression and why the existing checks miss it. Rare edge cases and polish are always nits.

A blocker or a should is a real catch. A judge ends its answer with `"verdict"`: `APPROVE` when it raises no blocker and no should, else `CHANGES`. `save` refuses an answer without a verdict, an item without a valid label, a blocker in `"improvements"`, a should or nit in `"blocking"`, and an `APPROVE` with a real catch, naming the field. The 0 to 10 score stays; the stop rules read the items, not the score.

Each item also says what it is about: `"about"` is `correctness` (it does something wrong, data loss and concurrency included), `security`, `money` (it can cost or lose money) or `other`. An open item that is blocking, or about one of the first three, is *serious*: it keeps the loop open whatever its label, a `nit` about correctness too, and its judge cannot give a 10. `save` refuses an item without a valid `about`, and a serious one under `"later"`.

A result saved by an older helper, without labels, still loads. Its items count as real catches, so they never stop a loop early. A loop that was open before items had an `about` goes on by its old rules: `no-serious` does not apply to it, and only a blocking item counts as serious.

## What `round` and `status` show

After each round `round` prints, and `status` repeats for every round:

```
Labels r2: 0 blocker, 1 should, 4 nit; cost: judge tokens 182000, fix tokens 41000
```

The counts are the items still open after that round; items without a label are counted as `unlabelled`. The cost comes from the `--tokens` of each `save` and the `--fix-tokens` of the `brief` before the round; a number the session did not pass is `unknown`, never 0. The state keeps the counts per round (`status --json`: `scores[].labels`), and `round` appends one JSON line per round to `<loop>/rounds.jsonl`: `{"round", "labels", "judge_tokens", "fix_tokens"}`.

The closing line of `round` and the `Open items:` line of `status` count the open items: `Fix: 5 items (2 serious, 1 of them blocking)`. Serious items are the ones explained above; the other three do not hold the loop open.

## Stop rules

| Rule | When it stops the loop |
|---|---|
| `no-serious` | a round leaves no serious item open: no blocking item and no item about correctness, security or money |
| `all-nits` | a round leaves only nits open, none of them serious; the backstop when `no-serious` is off |
| `two-dry` | two rounds in a row with no blocker and no should, and no serious item open; the backstop when `all-nits` is off too |
| `docs-only` | the fixes after a round changed only documentation, comments, blank lines or formatting, measured at the next `brief` between the round's commit and the new head; leading whitespace counts as code in `.py`, `.yml`, `.yaml`, `.sh`, `.mk` and Makefiles, rendered pages and files the judged base's `.gitattributes` marks generated are left out, and a changed lockfile is never docs-only |
| `growth` | the fixes after a round added more than 400 lines (`Judge growth: N` sets the limit), measured the same way, generated files and lockfiles left out |

All five are on by default. Turning one off means that rule never ends a loop; the others and the round budget still do.

In a new loop, a partial read (`"read": "part"`) leaves any serious item it omits open. With rounds left, that judge gets a full brief before any rule can end the loop without asking the user. At the limit an omitted item waits for the user, even a blocking money item.

An early stop prints one line, in `round`, `brief` and `status`:

```
Stopped early (<rule>): <why>. Turn it off with 'Judge rules off: <rule>' (references/stopping.md).
```

`no-serious`, `all-nits` and `two-dry` end the loop like a used budget: the closing line reads `Stopped early by <rule> after round <n>` and names `loop.py leftovers`; what is still open becomes follow-up issues (the closing report). None of the three stops a loop with a serious item open. `docs-only` ends it the same way when no blocker, no should and no serious item is open; with one open, the fixes since the round were meant for it and are not judged, so the loop ends `blocked` (exit 3) and you ask the user. It does not stop a loop whose strongest judge was called and has not read yet. `growth` always ends `blocked`: the added lines are not judged. The ship gate does not pass a `blocked` loop.

To go on after an early stop, `loop.py resume --note <summary>` reopens the loop; the next `brief` judges the fixes, and the rule that stopped it does not fire again in that loop. The other rules still do.

The stop rules count the open items, not later items: a should about something `other`, raised after the list closed, makes that judge's verdict `CHANGES`, but it does not keep the loop open. A loop judged to 10 (`Judge to 10:`) never stops early; a final round ends one by `no-serious` only. `docs-only` and `growth` apply to build loops only, and not when the base moved since the round. A `docs-only` or `growth` stop, measured at `brief`, is logged as a line in `rounds.jsonl`: `{"stop", "round", "fix_tokens"}`; a `no-serious`, `all-nits` or `two-dry` stop writes no such line: `round` and `status` name it, and the state keeps it under `stop`.

## Defaults you can turn off

| Default | What it does | Turned off |
|---|---|---|
| `round-cap` | the round budget is 4 rounds | the default budget is 5 rounds; a `Judge rounds:` line still wins |
| `combined-final` | rounds after round 1 run three combined judges, and no full-panel final round follows them | the full panel reads everything in a last read, as with `--full-final` or a `Final round: full` line |

**The round cap.** A plan, a build and a stack get 4 rounds each, a change on a high-risk path too. A `Judge rounds: N` line sets another number; a stack keeps at most 5. At most one extra round comes on top, for money or for the strongest judge, never for both ([last-round.md](last-round.md)). The token budget (2.5M by default, or a `Judge budget:` line) can give a large change fewer rounds at `start`, shown on its `Round cap:` line, and can end a loop sooner. A changed `Judge rounds:` line or a kit update does not change the number of a loop that is already open. `start` still takes `--high-risk` and records it, but it no longer changes the number of rounds.

**The panel.** In a full-panel loop round 1 runs the six roles and every round after it three combined judges at high effort, each for two roles: `correctness+tests`, `security+operations`, `user-experience+scope`. `start --full-final`, or a `Final round: full` line, brings back the final round of the six roles, the full final read. It is one of the loop's rounds, never one past the budget, so it needs at least 3 of them. It comes after the first combined round that leaves no serious item open, scores below 10 included: `round` exits 1 with a `Final round:` line, and the full panel reads everything once. A serious item it raises starts another combined round; without one the loop ends there. A loop judged to 10 has its full final read once every combined judge gives 10, also past its budget, and any score below 10 there starts another combined round; so has a loop with `no-serious` off, within its budget. A `Final round:` line wins over `Judge rules off:` (`Final round: combined` keeps the combined judges), and `start` reads it once: to keep the six-role final round for a loop already running, abandon it and start it again with the `Final round: full` line on its base branch. Any other final round (some judges at 10 on earlier work; in a loop judged to 10, or with `no-serious` off) runs the combined judges: a judge whose 10 rests on less than a full read of this work reads every touched file whole, the others are skipped; `start` names the panel of each round on its `Panel by round:` line. The state, `status` and `scorecard.md` name the panel of each round; a gain is counted only between rounds of the same panel.

**Stalls.** A build stalls when two rounds in a row stay below the best average so far of their own panel plus 0.2: a round of the other panel neither counts nor resets that count, the first round of a panel leaves it as it is, and so does a round with every judge at 10 that rises no further. A plan compares each round with the round before; a panel change or a final round below 10 starts its count over. A round that leaves no serious item open ends the loop before it can stall. A loop of one judge (`general`) or of the judges a `Judges:` line chose keeps its judges every round.

## Turning a rule off

One line in the project's `CLAUDE.md` (or `.claude/CLAUDE.md`) on its base branch, read at `start` like the other judge lines:

```
Judge rules off: no-serious, docs-only
```

The names are the rule and default names above, separated by commas; `all` turns every one off. A name that is not a rule is dropped with a note. `start` prints the line it used.

## Credit

The reviewer brief (the blocker, should and nit labels, the verdict, the rule that a test request is a nit unless it names a realistic regression, and stopping after rounds with no real catch) follows the `sol-loop` reviewer rules of [t3dotgg/tstack](https://github.com/t3dotgg/tstack), MIT licence.
