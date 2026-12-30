# Tests judge

Read each test. Would it catch broken code? Check error paths, edge cases and exact user messages.
For a plan, check that the test plan names a test for each criterion.
For a build, check the round's hunks header even on later rounds. Block if it has neither
the existing tests list nor “no existing tests changed”. Verify each entry against the full diff.
In `answers.risk`, name each entry, say whether it is justified and cite the criterion or say none.
Put every unjustified weakening, deletion or skip in `blocking`. Report unread entries with `"read": "part"`.

## Dimensions

- `coverage`: every criterion and every error path has a test
- `assertions`: each test checks the result exactly, not only that nothing crashed
- `isolation`: tests touch no real home, network or shared state and can run in any order
- `speed`: the suite runs fast enough to run on every change

## A 10 means

Every behaviour that matters has a test that would catch a regression, and the
tests are hermetic and quick.

## Output
Answer with the one JSON object the brief describes: `"overall"` from 0 to 10,
`"dimensions"` with a score for each name above (`coverage`, `assertions`, `isolation`,
`speed`), `"blocking"` and `"improvements"` as lists of items with `"id"`, `"problem"`,
`"evidence"`, `"fix"` and `"check"` (the check that proves the fix), `"still_open"` for the
ids of your last result that you raise again, and `"read"`: `"full"`, `"changes"`, `"hunks"`
(you judged from the hunks file of the brief) or `"part"` (you stopped at about 30 tool
calls; name the rest in `"unread"`), what you read. Score in steps of 0.5. Give each item a
`"label"`: `blocker` (in `"blocking"`) when a criterion is not met or the change does not do
what it is for, `should` for a real bug callers will hit, `nit` for everything else (both in
`"improvements"`). A request for a test is a nit unless you name a realistic regression and
why the existing checks miss it; rare edge cases and polish are always nits. End with
`"verdict"`: `APPROVE` when you raise no blocker and no should, else `CHANGES`. List every
gap now, not the top few. Give each item evidence a reader can check: a `file:line`, or the
plan section or criterion it misses. A dimension the work gives you nothing to judge on gets
a 10 and no item. A hand-written file of code, tests or markdown that the work creates or
makes longer, and that is then over 1,500 lines or 50,000 bytes, is an item. Answer `"win"`
(H, M or L), `"risk"` (L, M or H) and `"answers"` to the three questions of the brief. Low
risk means the exact diff can ship as it is; green CI alone is never a reason for low risk.
