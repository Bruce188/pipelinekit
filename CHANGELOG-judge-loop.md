# Judge loop changes

What changed in the `judge-loop` skill, moved out of the 0.1.0 section of
[CHANGELOG.md](CHANGELOG.md) to keep that file within the size limit.

- `judge-loop` skill (`/judge-loop`): a change beyond a small fix is planned by
  `kit-planner`, built by `kit-builder` and scored from 0 to 10 by fresh
  `kit-judge` agents, one `general` judge or, for a large or sensitive change,
  six, until each gives 10 within a round budget. `loop.py` keeps the state
  under `docs/loops/` (never staged) and says what comes next.
- A build judge reads `hunks.patch` first (the changed hunks with five lines of
  context, without lines that only moved), then `map.md`, its last result and
  `criteria.md`, and opens a source file only for a fact the hunks do not show.
  It answers `"read": "hunks"`, or stops at about 30 tool calls with `"read":
  "part"`; a 10 still needs every touched file read whole, without a cap.
- Tiered review: judges run on Opus and answer three questions with `win`
  (H/M/L) and `risk` (L/M/H; low means the exact diff can ship as it is, never
  green CI alone), both on the scorecard, and `loop.py round` calls the
  strongest model (`kit-strong-judge`, Fable) only on disagreement, medium or
  high risk, a path of the project's `High risk:` line (shown by `/kit`) or a
  release PR, and prints why, or that the loop ends without it. `Second family:
  codex` adds a Codex judge and stops the loop when Codex is missing; a new docs
  page has the swarm rules. To upgrade, run the installer again, start a new
  session (until then every loop is refused with `agents/kit-strong-judge.md is
  not installed`) and ask the judges of an open loop again.
- The `CLAUDE.md` template gains a "Plan, build, judge" section with the rules
  for every agent it starts: read a file whole once or search first, nothing
  twice, short output, a JSON form or at most 15 lines. The agent files and the
  ship skill's tester brief carry the same rules.
- A project sets its own terms in its `CLAUDE.md`: `Judge loop: off`,
  `Judge rounds: N`, `Judges: correctness, tests`. In the user-level `CLAUDE.md`
  they survive a reinstall, under `## Local`.
- Work of several issues is built and judged as stacks of pull requests:
  `loop.py stacks` groups issues that touch the same files into chains of at
  most five pull requests and about 2,500 changed lines, and
  `start build --stack` judges a chain in one loop once each pull request is
  built and self-reviewed, each item naming its pull request. `loop.py wait`
  marks a loop whose judges cannot run yet, and `Stacks: off` keeps one loop per
  pull request.
- A judge lists a hand-written file over 1,500 lines or 50,000 bytes that the
  work creates or makes longer as an item.
- Installed into another `CLAUDE_HOME`, the skill names `loop.py` by that path;
  for a home that is not an absolute path of letters, digits and `._/@+-` the
  installer warns and leaves the skill as it is.
- `round` heads the fix list `Items to fix:`; the fix prompts and the agent
  files give the order to fix in, blocking items first.
- A build loop is always named after its branch (`docs/loops/<branch>/build/`),
  and its state records the plan loop it came from as `plan_loop`, with the
  sha256 of the judged plan. With no loop open, `status` and `leftovers` show
  the checked-out branch's own build loop.
- A project agent file or folder that cannot be read stops `start` and `brief`
  with exit 3 and the path, as a link or an oversized file does; with `--agents
  fallback` it is passed over with a note.
- `status` and `brief` print a note for each area of a loop's `map.md` without a
  notes file `areas/<name>.md`, or whose name cannot be a file name;
  `status --json` lists the notes under `warnings`.
- `brief` refuses a round on unchanged work with one note per item that holds
  it: the `changes.md` row to write and the agent that writes it. A row marked
  with a round not counted yet does not count, and `save` gives a 10 with a
  blocking item its own reason and hint.
- `save` refuses an item whose evidence names no place (a `file:line`, or a
  section of the plan or a criterion by its heading, number or quoted name) and
  says which form it expects.
- `start` does not ask `gh pr view` for the base in a repository without a
  remote, and reads a remote that `gh` does not know as GitHub as no pull
  request.
- The installer leaves the `judge-loop` tests in the repo, and `/kit` no longer
  expects them in the installed skill.
- A command whose new `state.json` would be too big to save puts back the files
  it wrote or moved in the loop folder, and the earlier loop `start` moved
  aside. The refusal says how many files were put back, or which could not be;
  once the cause is fixed, the same command runs again.
- `start build` on the base branch also names the way to a plan loop
  (`loop.py start plan --name <issue>-<slug>`), which still starts there; with
  `--stack` it names the stack's top branch to switch to.
- Without a remote, `start build` and `skip` on the base branch also say to move
  it back to the commit the work began on. `skip` above the exempt size has its
  own question for the user, a question needs no skip record, `leftovers --dir`
  writes the repository and home folders as `<repo>` and `~` and names items in
  code, `settle` and `save` show a refused role or id cut, odd characters as
  `?`, and size limits are decimal.
- A full-panel loop runs the six roles in round 1 and three combined judges at
  high effort after it (`correctness+tests`, `security+operations`,
  `user-experience+scope`); `start --full-final` makes the final round a full
  one. The state, `status` and `scorecard.md` name the panel of each round, six
  roles a `Judges:` line chose keep their judges every round, and a judge after
  a combined round starts from the results for its roles.
- `loop.py start` reads a user-level `CLAUDE.md` that is a link, so its `Judge
  loop: off`, `Judge rounds` and `Judges` lines count; a link to a named pipe, a
  folder or nothing is named in one line instead of hanging. The loop's own
  files are still not read through a link.
- The judge list closes after a round with no blocking item open: judges then
  say which of their listed items are still open and add only blocking ones, and
  later items go to `followups.md`, which the hand-over names, without lowering
  the score. A judge whose list is empty keeps its 10, the loop ends `done` when
  every list is empty, and `loop.py close --from <round>` closes the list of a
  loop already running. `Judge to 10:` and `Judge to the cap:` lines in the
  project's `CLAUDE.md` say which work runs past the round budget; `start`
  prints the scope.

- Every loop has a token budget in weighted tokens (5 x output + fresh input +
  0.1 x cache read), 2.5M or a `Judge budget: N` line: `start` prints the
  estimated cost and cuts the round budget to fit, `status` shows the cost so
  far, and a loop whose next round would pass it stops as `spent` and asks the
  user (`resume --tokens N` adds to it). `start` on work already judged asks
  first (`--rejudge` with the decision a new result would change).

- Before round 1 the new read-only `kit-sweeper` agent, on the builder's model,
  lists contradictions, stale pointers, words used two ways, gaps against the
  criteria and bugs in `sweep.md`, and the builder answers each with a commit or
  a reason. A second sweep runs before the final round when the fixes since
  round 1 changed over 30% of the change. `start --no-sweep` skips it, `loop.py
  sweep save` and `sweep skip` drive it, and `status` shows it.

- Judges label every item `blocker`, `should` or `nit` and end with a verdict,
  `APPROVE` or `CHANGES`; a test request is a nit unless it names a realistic
  regression. A loop stops early after a round that leaves only nits, after two
  rounds in a row without a blocker or should, or when the fixes after a round
  changed only docs, comments or formatting or added more than 400 lines
  (`Judge growth: N`); a `Judge rules off:` line turns rules off. The round
  budget is 3, or 5 with `start --high-risk`, and rounds after round 1 run three
  combined judges. `round` and `status` show the open items per label and each
  round's cost (`rounds.jsonl`). The reviewer brief follows the `sol-loop` rules
  of t3dotgg/tstack (MIT).
- What a loop leaves open needs an issue number before it ends: `brief` exits 3
  while an `owner:` row or a question in `questions.md` has neither a decision
  nor an issue, and `abandon` while a follow-up has no issue. `settle` takes
  `--done` or `--issue N`, also for owner rows, settled and later items, and
  `leftovers --file` opens the missing issues with gh and records their numbers,
  labelled like the loop's issue, a question assigned to the owner. `finish`
  ends a loop only once every follow-up has an issue, checked with gh, and every
  branch is pushed with a pull request, then lists the issues for the closing
  report and the pull request; `start build --plan-loop` needs a plan loop that
  passed `finish`, and copies its `questions.md` and `settled.md`.
- An `Owner decides: <kinds>` line in a project's `CLAUDE.md` names the kinds of
  judge loop item that wait for the owner, such as `money`; the judges tag each
  item with one of them or `none`. An open item of a named kind keeps the pull
  request open: the stop report and `finish` name it, and the ship `judged` gate
  asks the user. Without one the open items become issues and it merges.
- Left-out work needs an issue too: a plan loop does not end done while an entry
  of the plan's `## Left out` section has no `(#N)`, nor a build loop while a `-
  followup:` row of its `changes.md` has none; `round` names each. The planner
  and builder prompts name both places, the scope judge scores `follow_ups` on
  filed work, and `status` lists a judged plan loop without a build loop as
  `plan <name>: judged, not built`.
