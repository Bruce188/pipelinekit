# Follow-ups: what a loop leaves open gets an issue

A judge loop does not end while something it leaves open lives only in a notes
file. Each follow-up needs an issue number, or, where nothing is left to do,
`settle --done`. `loop.py` holds this; this page says what counts and how to
clear it.

## What counts

| Follow-up | Where it lives | Cleared by |
|---|---|---|
| owner row: an item whose last row in `changes.md` is `owner:` | `changes.md`, `state.json` | `settle <role> <id> --note <why>` with `--done` or `--issue N`, or a later `fixed:` row |
| open item | `state.json` | an issue (`leftovers --file`, or `settle <role> <id> --note <why> --issue N`) |
| settled item | `settled.md` | `--done` or `--issue N` when it was settled; `settle` again with `--issue N` later |
| later item (a closed list's late catch) | `followups.md` | an issue (`leftovers --file`, or `settle <role> <id> --note <why> --issue N`) |
| question for the owner | `questions.md` | an `A:` line after asking with the question tool, or `Issue: #N` assigned to the owner |
| approved but unbuilt decision | `questions.md`, a `Later:` line | `Issue: #N` |

A later item whose judge reuses an ID for a new problem is kept as `<id>-2`,
`<id>-3` and so on, so that each has its own `settle` and issue.

`questions.md` holds one entry per `Q:` line, with its answer on an `A:` line,
an approved decision for later on a `Later:` line and its issue on an
`Issue: #N` line (each may be numbered, `Q2:`, and start with `- `). Headings
and bold questions also start entries, as in `## Q: Which port?` and
`**Which host?**`. Other text before the first question counts as one
entry. A heading like `# Questions` does not count.
Each `Later:` line needs its own `Issue: #N` line (matched in order), and every
`Issue:` line of a question is a follow-up the report and pull request list. An
`A:` line that only says the question waits (`Not asked yet`, `Pending`) is no
answer.

## Where the loop stops

- Ask the user in one batch with the question tool and record the answers.
  For unanswered questions and owner rows, `brief`, `abandon` and `finish` check
  that the repository owner is an assignee of the issue. If gh cannot
  verify the assignment, the command exits 3.
- When a build stops at done, accepted, budget, blocked, spent or stalled,
  its last line and `status` name any branch problems. These warnings leave
  the outcome unchanged. A repository with a GitHub SSH alias such as
  `git@github-work:o/r` gets the same checks as `git@github.com:o/r`.
- `abandon` and `finish` exit 3 while any follow-up has no issue, and, for a
  build, while a branch of the loop (its own and the other branches of its
  stack) is not pushed, has commits not pushed, or has no open or merged pull
  request. If the pull request was closed without merging, both commands
  name it and show `gh pr reopen <number>`. Reopen it and retry. After a
  merge, both commands still check for unpushed commits. If the remote
  branch was deleted, they compare the local branch with the head commit
  of the merged pull request. `finish` also
  exits 3 while gh cannot find a recorded issue number. If gh cannot check
  the pull request, both commands stop. Without a remote no branch is
  checked. With a remote whose URL names another host only the push is
  checked. A local path as remote counts as GitHub, because gh may know the
  repository of the checkout: both commands still ask for a pull request.
  A branch with unpushed commits and no pull request is named for both.
- `start build --plan-loop` checks the current follow-ups against the plan's
  last successful `finish`. A failed recheck revokes that result.

## Items that wait for the owner

A project names the kinds of item its owner decides with one line in its
`CLAUDE.md` or `.claude/CLAUDE.md` on the base branch, read at `start` like the
other judge lines:

```
Owner decides: money, security
```

A kind is one word of letters, digits and `-`. With the line, the brief names
the kinds and every judge tags each item `"owner_kind"`: one of them, or
`"none"`; `save` refuses an item without the tag. When the loop ends below 10
(its budget or an early stop), or at 10 with improvements left:

- No open item of a named kind: the closing line of `round` says `No open
  item waits for the owner`, each open item becomes an issue as above, and
  the pull request merges like any other.
- An open item of a named kind, or a later item of one not settled yet: the
  stop report and `finish` name the item and its kind, `finish` records it
  (`finished.waits` in the state), and the ship `judged` gate fails and asks
  the user, so the pull request stays open. Ask the owner; `settle <role> <id>
  --note <why>` with `--issue N` (its follow-up issue, to leave it for later)
  or `--done` (fixed) records the answer and lets it merge.

Without the line nothing waits beyond the release rules and `Merges: ask
first`. A loop the user accepted does not hold its pull request either;
`accept` and `finish` still name each such item and its kind.

The kind is each judge's call: a money item a judge tags `none` merges like
any other, so keep a path rule for the files that matter most as well
(`Judge to 10:`, or a release path). Once an item has a kind, a later round's
`none` does not clear it. A loop started before the line has no tags; the
ship gate then holds every open item of it for the owner.

Ask the owner before `leftovers --file`, which files every open item: settled
first, with `--done` or with `--issue N` for an issue opened in private, an
item of a kind such as security stays out of a public repository. A plan loop
holds nothing for the owner; its build loop does.

## Work left out

Two kinds of left-out work are not judge items, so they need their issue
number on their own line:

- In a plan's `## Left out` section, give each entry its own line and add
  `(#N)` once its issue is open. Each bullet or numbered item starts a new
  entry even when indented. Other indented lines continue the entry above.
  Text after the colon in `## Left out: the export page` counts too.
  A lone `None.`, `Nothing left out.`, `Nothing is left out.` or `N/A` means
  there is no work. The same wording clears a builder row. Both files skip
  fenced code blocks.
  If all judges give 10 while an entry has no number, the plan stays open:
  `round` lists the first 20 entries, counts the rest and exits 2
  (`Refused`). The scores are kept. Open the issues, add `(#N)` to
  each line of `plan.md` and change nothing else, then run `round` again: it
  ends the plan done without a new wave (`brief` refuses, as nothing needs
  judging). A plan changed beyond the numbers is judged again with `brief`.
- A builder's side finding (a check it could not run, an unrelated failing
  test, a bug next to the change): a row `- followup: <what> (#N)` in the build
  loop's `changes.md`. A round that would end the loop done while a row has no
  number exits 2 before counting the round. Add
  the number, then run `round` again.

End the line with `(#12)`, `(#12, #13)` or `(#12) (#13)`; a full stop may
follow. A number earlier in the sentence does not file the work. For a
builder row or a decision left for later, the ship check requires a number
other than the branch issue and the pull request. Without gh, open the repository's
Issues tab on GitHub, choose New issue and copy the number to the end of
the line. On GitHub, `finish` still needs gh to verify the numbers.
Exit 2 refuses to close a round. Exit 3 at `finish` stops the handover
until the issues are filed.

The first builder works before `start build` makes the loop folder, so it
lists its rows in its answer; add them to `changes.md` after `start build`.

A loop that ends at its budget names such lines, and so does `status`
(`unfiled` in `--json`). `finish` exits 3 on a loop that ended at its budget or
was accepted while a line or row has no number; `leftovers --file` then opens
the issues and adds `(#N)` to each line. For a plan, `finish` reads `plan.md`
while it differs from the judged copy only by `(#N)` marks, and the judged
copy (`plan.r<N>.md`) otherwise, so an unfiled plan cannot be built. Each
number on a line is a follow-up like the others: `finish` lists it in the
report, checks it with gh, and a build after the plan lists it in its pull
request. The heading may be at
any level and carry more words (`### Left out (later)`). A row can start
directly with `followup:` or use a bullet or number. It can also be indented,
use bold or spell it `follow-up`. The plural `followups:`, a checkbox
(`- [ ] followup:`) and a round prefix (`- r3 followup:`) count too.
A plan held at its last round gets one more round if the work changes.

On any branch, `status` prints `plan <name>: judged, not built` for each plan
that ended done, at its budget or accepted and has no build. The reminder
also appears when several loops are open and `status` asks which one to show.
`start build --plan-loop <name>` removes the line (`unbuilt_plans` in
`status --json`); a plan that will not be built is dropped with `loop.py
abandon --kind plan --name <name> --note <why>`. The list is local to this
checkout. Use the same command here if another worktree built the plan or
the build predates recording the plan loop. Give that reason in the note.

## Filing

`loop.py leftovers` lists the follow-ups; `leftovers --file` opens one issue
per follow-up with `gh issue create`, in the repository of the remote
(`--repo`). Use `--dir` to export files only. With more than ten follow-ups,
ask the user once whether to file them as one checklist issue
(`leftovers --file --one`). Each individual title includes a short summary
of the problem. The title and body start
with `Follow-up of #N`, where N comes from the plan name (`395-demo`) or
branch (`feat/395-demo`). `followups.md` then shows the number of each later
item. The helper copies the parent issue's labels and
assigns questions and owner rows to the repository owner's GitHub login.
If an organization owns the repository, ask the question directly and
record the answer. The helper lists unfiled entries and stops if it
cannot identify a parent or find a usable label. Each
number is recorded at once (`state.json`, or `Issue: #N` under the question),
so a second run files only what is left. When gh fails the command exits 3
and lists what has no issue yet. If creation times out or returns no issue
URL, the helper holds those entries on a retry. Check the repository first.
If no issue exists, file it by hand. Record the number with
`settle <role> <id> --issue N --note <why>`, an `Issue: #N` line under a
question, or `(#N)` on a work row. Settling again updates the note in
`settled.md` and replaces any earlier issue number. Use `--done` when the
work or decision leaves nothing to file.
Run `leftovers --file` on a loop that is still open only before
`abandon`: an item filed and then fixed leaves its issue open.

Without a GitHub remote, list the follow-ups in the closing report instead;
the numbers of left-out work are then taken as they are.

## Closing report and pull request

List each issue as `#N` in the body of every build pull request, including
issues from the plan the build follows. `loop.py finish` names any missing
numbers and exits 3 so you can update the body and retry. A plan needs no PR.

On success, `finish` records the numbers in the state and writes the closing
report to `stop-report.md` in the loop folder. `abandon` writes it after the
same checks; a plan needs no PR there either. The Write and Edit hook checks the current loop
and blocks changes that leave out a follow-up number.
