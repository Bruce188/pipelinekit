# The closed list

For an install outside `~/.claude`, use the path to `loop.py` from the Commands table in `SKILL.md`.

- **Closing.** A counted round with no serious item open (blocking, or about correctness, security or money) closes the list: `round` prints `List closed in round N`, and `status` shows `List: closed in round N`. Most loops end there ([last-round.md](last-round.md)); one judged to 10, or waiting for a final read or the strongest judge's first read, goes on. `python3 ~/.claude/skills/judge-loop/loop.py close --from <round>` closes the list of a loop that is already running, from the judge files of that counted round: the items its judges named stay open, every other improvement goes to `followups.md`.
- **The brief.** In a closed round a judge's brief lists its open items word for word and asks three things: which of them are still open, any new blocking item (a security hole, money or data loss, a failing test, or something the fix broke) or other item about correctness, security or money, and the items for later, under `"later"`. An improvement about `other` outside its open items counts as a later item.
- **Later items** go to `<loop>/followups.md`. They do not lower the judge's score and do not keep the loop open: a judge with nothing still open and no new serious item scores 10, and `save` prints the score it gave next to the one that counts.
- **An empty list** keeps its 10: that judge is not briefed again unless the fix touched one of its areas in `map.md` or a new serious item was raised in the round before.
