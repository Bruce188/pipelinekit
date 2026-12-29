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
`Issue: #N` line (each may be numbered, `Q2:`, and start with `- `). Text before
the first `Q:` line counts as one question without an answer.
Each `Later:` line needs its own `Issue: #N` line (matched in order), and every
`Issue:` line of a question is a follow-up the report and pull request list. An
`A:` line that only says the question waits (`Not asked yet`, `Pending`) is no
answer.

## Where the loop stops

- Ask the user in one batch with the question tool and record the answers.
  For unanswered questions and owner rows, `brief`, `abandon` and `finish` check
  that the signed-in GitHub user (`@me`) is an assignee of the issue. If gh
  cannot verify the assignment, the command exits 3.
- `abandon` and `finish` exit 3 while any follow-up has no issue, and, for a
  build, while a branch of the loop (its own and the other branches of its
  stack) is not pushed, has commits not pushed, or has no open or merged pull
  request (a branch with a merged pull request passes, also when its remote
  branch is deleted). `finish` also exits 3 while gh cannot find a recorded
  issue number. A gh that cannot answer counts as no pull request. Without a remote no branch is checked; with
  a remote off GitHub only the push is.
- `start build --plan-loop` checks the current follow-ups against the plan's
  last successful `finish`. A failed recheck revokes that result.

## Items that wait for the owner

List the categories of build findings that need the owner's decision in
`CLAUDE.md` or `.claude/CLAUDE.md` on the base branch. For example,

```
Owner decides: money, security
```

The first line with a valid category wins. Use up to 16 distinct names.
Each starts with a letter and contains up to 30 ASCII letters, digits or
hyphens. Names are lowercased. Invalid names and the reserved word `none`
are dropped. The loop and ship gate refuse a line with more than 16 distinct names.

Only build judges get this rule. Each must tag every finding with
`owner_kind`, a listed category or `none`. A category describes the subject
of a finding, independent of whether it blocks approval or suggests an
improvement. A later `none` cannot clear a category. A judge can miss a
money finding, so keep a path rule for sensitive files as well (`Judge to
10:` or a release path).

When the build reaches 10 or stops early or at its budget, `round` and
`finish` name any open or deferred findings that need the owner. Otherwise
`round` says `No open item waits for the owner` if open items remain.
File follow-ups as above. The ship `judged` gate holds the pull request
open while a decision is pending. If the loop predates a new category,
the gate holds all unresolved findings. Rebasing does not let `skip`
set these aside.

Ask the owner before `leftovers --file`. Record the answer with
`settle <role> <id> --note <why>` and either `--done` for a fix or
`--issue N` to defer it. Open sensitive issues privately first so the
filing command keeps them out of a public repository.

The gate trusts the `settle` record. It cannot verify that the owner
answered. `finished.waits` records only what was pending at `finish`.
`settle` clears the build's finish report. Run `finish` again to refresh it.
The gate checks the current items.

Without the line nothing waits beyond the release rules and `Merges: ask
first`. A loop the user accepted (`accept`) does not wait either.

## Work left out

Two kinds of left-out work are not judge items, so they need their issue
number on their own line:

- In a plan's `## Left out` section, give each entry its own line and add
  `(#N)` once its issue is open. Each bullet or numbered item starts a new
  entry even when indented. Other indented lines continue the entry above.
  `None.` (or `Nothing is left out.`) passes; fenced code blocks are skipped.
  If all judges give 10 while an entry has no number, the plan stays open:
  `round` names each such entry and exits 1. Open the issues, add `(#N)` to
  each line of `plan.md` and change nothing else, then run `round` again: it
  ends the plan done without a new wave (`brief` refuses, as nothing needs
  judging). A plan changed beyond the numbers is judged again with `brief`.
- A builder's side finding (a check it could not run, an unrelated failing
  test, a bug next to the change): a row `- followup: <what> (#N)` in the build
  loop's `changes.md`. A round that would end the loop done while a row has no
  number exits 2, names the row and counts nothing; add the number, then run
  `round` again.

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
use bold or spell it `follow-up`. A plan held at its last round gets one more
round, as only the numbers are missing.

On any branch, `status` prints `plan <name>: judged, not built` for each plan
that ended done, at its budget or accepted and has no build. The reminder
also appears when several loops are open and `status` asks which one to show.
`start build --plan-loop <name>` removes the line (`unbuilt_plans` in
`status --json`); a plan that will not be built is dropped with `loop.py
abandon --kind plan --name <name> --note <why>`.

## Filing

`loop.py leftovers` lists the follow-ups; `leftovers --file` opens one issue
per follow-up with `gh issue create`, in the repository of the remote
(`--repo`). Use `--dir` to export files only. With more than ten follow-ups,
ask the user once whether to file them as one checklist issue
(`leftovers --file --one`). After filing, give each issue a title in your own
words with `gh issue edit N --title`. The title and body start
with `Follow-up of #N`, where N comes from the plan name (`395-demo`) or
branch (`feat/395-demo`). The helper copies the parent issue's labels and
assigns questions and owner rows to `@me`. It stops with the list if it
cannot identify a parent or find a usable label. Each
number is recorded at once (`state.json`, or `Issue: #N` under the question),
so a second run files only what is left. When gh fails the command exits 3 and
lists what has no issue yet; file those by hand and record each with
`settle <role> <id> --issue N` or an `Issue: #N` line. After a gh timeout,
look for an issue gh opened anyway before running it again. `settle --issue N`
also replaces a number recorded before, such as one `finish` says gh cannot
find. Run `leftovers --file` on a loop that is still open only before
`abandon`: an item filed and then fixed leaves its issue open.

Without a GitHub remote, list the follow-ups in the closing report instead.

## Closing report and pull request

List each issue as `#N` in the body of every build pull request, including
issues from the plan the build follows. `loop.py finish` names any missing
numbers and exits 3 so you can update the body and retry. A plan needs no PR.

On success, `finish` records the numbers in the state and writes the closing
report to `stop-report.md` in the loop folder. `abandon` writes it after the
same checks; a plan needs no PR there either. The Write and Edit hook checks the current loop
and blocks changes that leave out a follow-up number.
