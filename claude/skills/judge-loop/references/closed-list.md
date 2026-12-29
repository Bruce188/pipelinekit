# The closed list

For an install outside `~/.claude`, use the path to `loop.py` from the Commands table in `SKILL.md`.

- **Closing.** A counted round with no serious item open (blocking, or about correctness, security or money) closes the list: `round` prints `List closed in round N`, and `status` shows `List: closed in round N`. Most loops end there ([last-round.md](last-round.md)); one judged to 10, or waiting for a final read or the strongest judge's first read, goes on. `python3 ~/.claude/skills/judge-loop/loop.py close --from <round>` closes the list of a loop that is already running, from the judge files of that counted round: the items its judges named stay open, every other improvement goes to `followups.md`.
- **The brief.** In a closed round a judge's brief lists its open items word for word and asks three things: which of them are still open, any new blocking item (a security hole, money or data loss, a failing test, or something the fix broke) or other item about correctness, security or money, and the items for later, under `"later"`. An improvement about `other` outside its open items counts as a later item.
- **The read of a 10.** On a `changes` brief a 10 with `"read": "changes"` counts. On a `full` brief (a moved base, a partial read before it, the final round) a 10 counts only with `"read": "full"`, also when only later items lowered the score. The brief says which of the two holds, and `save` checks the same.
- **Later items** go to `<loop>/followups.md`, including items a judge explicitly puts in `"later"` before the list closes. They do not lower the judge's score and do not keep the loop open: a judge with nothing still open and no new serious item scores 10, and `save` prints the score it gave next to the one that counts.
- **An empty list** keeps its 10: that judge is not briefed again unless the fix touched one of its areas in `map.md` or a new serious item was raised in the round before.
- **Its limit.** A closed list rests on each judge's split between blocking and later: a later item holds nothing back, and only `followups.md` keeps it.

## Questions before a read

In `questions.md`, leave an open `Q:` alone. In new loops only
`A: user: <reply>` and `A: default: <choice>, because <reason>` answer it.
A build uses its plan loop's form. Older loops still accept plain answers.
Both forms leave the question open when the
answer means the decision is still pending. For example, `T.B.A.`, `not sure`
and `undecided for now` stop the brief. The whole choice matters. `I am not sure`,
`to be discussed` and `unknown at this time` leave the question open.
`unknown-host` and `to be discussed label` name choices. A reason alone
does not settle the question.

To choose a literal status, quote it and explain why, as in
`A: default: "not decided", because the database stores that exact status`.
Empty quotes leave the question open. For a symbol, put a comma before the
reason, as in `A: default: -, because the export uses a dash for missing data`.
