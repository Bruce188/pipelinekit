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
- `abandon` exits 3 while any follow-up has no issue.
- `finish` exits 3 while any follow-up has no issue, and, for a build, while a
  branch of the loop (its own and the other branches of its stack) is not
  pushed, has commits not pushed, or has no open or merged pull request (a
  branch with a merged pull request passes, also when its remote branch is
  deleted), and while gh cannot find a recorded issue number. A gh that cannot
  answer counts as no pull request. Without a remote no branch is checked; with
  a remote off GitHub only the push is.
- `start build --plan-loop` checks the current follow-ups against the plan's
  last successful `finish`. A failed recheck revokes that result.

## Filing

After the loop ends, `loop.py leftovers` opens one issue per follow-up with
`gh issue create`. Use `--dir` to export files only. The title and body start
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
report to `stop-report.md` in the loop folder. `abandon` writes the report
without requiring a PR. The Write and Edit hook checks the current loop
and blocks changes that leave out a follow-up number.
