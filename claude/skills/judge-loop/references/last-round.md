# The last round

How a loop with a round budget ends, when it gets one more round, and what the user chooses when it waits. Run `loop.py` as the Commands table in [SKILL.md](../SKILL.md) shows.

A *serious* item is an open item that is blocking, or that its judge gave `"about"`: `correctness`, `security` or `money`, whatever its label. Every other item is about `other`.

A loop gets four rounds unless a `Judge rounds: N` line or another setting says otherwise ([stopping.md](stopping.md)).

## How a round ends the loop

- **The round leaves no blocking item and no item about correctness, security or money** (no serious item): the loop ends there, before the last round too. With every judge at 10 the outcome is `done`; else it is `budget`, `round` prints `Stopped early (no-serious)` when rounds were left, and the open items become follow-up issues. Two things come first: the strongest judge's read when a T3 case just called it, and the full final read of `Final round: full`. A project can turn this rule off ([stopping.md](stopping.md)).
- **It leaves a serious item and there is a next round:** fix, then the next round.
- **It leaves a serious item and was the last round:** the loop is `blocked`. It waits for the user (below), and `ship.py` does not merge its pull request until the user decided.

A loop judged to 10 (`Judge to 10:`) follows none of this: it goes on, one round at a time, until every judge gives 10.

## At most one extra round

Two things give a loop one extra round on their own, never both:

- **Money:** a blocking item about money is open after round 4, and that was the last round. The fix gets a round 5. It counts however the loop got to four rounds, by its `Judge rounds:` line or by a `resume`; a loop whose last round is another one gets none.
- **T3:** the strongest judge is called for the first time in the last round. It reads in the extra round.

| Round 4 | Round 5 | Result |
|---|---|---|
| a blocking money item | no serious item left, no first T3 case | `done` or `budget` |
| a blocking money item and the first T3 case together | the fix is judged and T3 reads in it | ends like any last round; no round 6 |
| a blocking money item, no T3 case | the first T3 case | `blocked`: T3 has not read; no round 6 |
| the first T3 case | a blocking money item or another serious item is open | `blocked`; no round 6 |

An extra round that does not fit the token budget ends the loop as `spent`; the closing line says when T3 has not read. A plan that changed while it was held for its issue numbers, with no round left, gets no extra round either: the loop is `blocked`, and `loop.py resume --rounds 1` judges the change.

## The options when a loop is `blocked`

The closing line gives the reason. Explain it with the average per round and the open items in plain words, then ask. The options in this order, the recommended one first:

1. **Go on** (only after an early stop, with rounds left): `loop.py resume --note <summary>`. Upside: every judge reads the fixes. Downside: a full round, or all that are left. Recommended then.
2. **Decide:** `loop.py settle <role> <id> --note <summary> --done --user-ok` per item, then `loop.py accept --note <summary> --user-ok`. Upside: the loop ends on the user's decision. Downside: the item ships as it is. Recommended when the judges disagree or a decision is missing.
3. **Take the work:** `loop.py accept --note <summary> --user-ok`. Upside: done now. Downside: a known gap ships.
4. **More rounds** (only when no round is left): `loop.py resume --note <summary> --rounds N`. Upside: every judge reads it again. Downside: N rounds of judge runs. Recommended when the fix is large or the average still rose, and with `N` = 1 when T3 has not read.
5. **End it:** `loop.py abandon --note <summary>`. Upside: nothing half-judged stays. Downside: nothing counts as judged.

`accept` and `settle` refuse a serious item without `--user-ok`, and so does `accept` in any `blocked` or `spent` loop, and while T3 was called and has not read: it stands for the user's own yes. An accepted item stays accepted while it is what the user took: raised again as blocking, or as another kind of serious item, it is open again.

## Loops an older kit started

A loop that was open before its items said what they are about goes on by its old rules to its end: only a blocking item makes it `blocked`, and its other open items become follow-up issues.
