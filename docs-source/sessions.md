---
diataxis: explanation
---

# Side sessions

In Claude Code Desktop, a session can start other sessions. They appear under it in the sidebar. The kit gives each issue its own side session and has the session that started them, the main session, follow each one to its end.

A session pays for its whole history on every step. One session per issue keeps that history short, and the issue holds what a fresh session needs to go on.

## When work gets its own session

When you ask for a piece of work, Claude finds or creates the issue, starts one session for it and gives you one line that links both and says [where it runs](#where-an-issue-is-built). The issue holds the goal, the acceptance criteria and the decisions already made.

- The session has its own branch, and on your computer its own worktree. It ends in one pull request, one stack of pull requests or one stated result.
- A quick question is answered where you asked it. The main session does a small fix itself, and any work you ask it to do there.
- Issues that change the same part of a file, or the same generated file, run one after another, or as one stack in one session, and one line says why. All others are built at the same time, also when they touch the same file, and merged in order.
- A side session builds its own issue and starts no sessions.

You can also keep a session for ongoing discussion. It writes issues and records decisions in the project's files, and builds nothing.

### How many run at once

At most 3 sessions on your computer and 8 in the cloud run at once. The first limit keeps your computer usable; the second keeps an eye on the usage allowance all sessions share. With under a quarter of that allowance left, Claude starts no new cloud session until it resets.

Each session counts until it is archived. The other issues wait in the list, by priority, and the next one starts when a place is free. To set other numbers, use `Side sessions: N` for your computer and `Cloud sessions: N` for the cloud, from 1 to 99, each on a line of its own in the project's `CLAUDE.md`:

```text
Side sessions: 2
Cloud sessions: 12
```

`/kit` shows both numbers.

## Where an issue is built

An issue is built in a cloud session by default. Your computer stays free, and the work goes on when it sleeps or restarts. That needs all of these:

- the project is on GitHub, and so is the branch the work starts from;
- the main session has a tool that starts cloud sessions, or can hand the brief to a session that has one;
- the issue needs no secret, key, live data, running service or device of your computer;
- the project does not [keep it local](#keep-work-on-your-computer).

Anything else is built on your computer, and the same line says why. Code that handles money, credentials or production access stays there too, unless the project's `CLAUDE.md` says such code may be built in the cloud.

The cloud session does everything that needs computing, so none of it runs on your computer: building, tests and fix passes. It runs the tests of the files it changes; CI runs the whole suite, once. The main session keeps what has to be there: finding or creating the issue, the brief, opening the pull request, reading its records and the CI result, and the merge with its gates.

The acceptance test and the judges run where the main session runs. They start from the pushed branch and follow the [normal rules](shipping.html).

### What a cloud session can see

A cloud session works on a fresh clone from GitHub. It sees what is pushed, the project's own `CLAUDE.md` included, and the brief the main session sends it. It does not see your `~/.claude`, the conversation in the main session, work that has not been pushed, files git ignores, or the servers and logins of your computer.

The brief therefore carries the issue, the branch to start from, the name of the new branch (for a stack, of each branch), the files, the checks, the commit rules, what done looks like and the limits. The limits are always the same: push only that new branch (or the name the app gave it), no force push, no pull request, no merge, no settings, no secrets. The text is in `~/.claude/skills/kit/cloud-brief.md`.

A cloud session uses the same usage allowance as your other sessions. Several at once use it up faster.

### When a cloud session does not start

Claude says a session runs only once it has really started. When the app refuses or the session does not appear, you read why and what you can do about it, and the issue is built on your computer. A session without the tools to start cloud sessions passes the brief to one that has them, or builds locally and says so.

### Keep work on your computer

Put one of these on a line of its own in the project's `CLAUDE.md`:

```text
Cloud: off
Cloud: not src/payments/, *.sql
```

`Cloud: off` keeps every issue on your computer. `Cloud: not <paths>` keeps issues that change those paths there. The line counts as it stands in your checkout; in `~/.claude/CLAUDE.md` it counts for every project without a line of its own. The first line wins. `/kit` shows the line in use, or that there is none or no valid one.

## How the main session follows them up

The main session keeps a list in `docs/loops/sessions-<name>.md` in its checkout, where `<name>` stands for its work. The list names each issue, its session, its state and the next step. The file is local and on the never-stage list. You can open it at any time to see why a session is waiting.

Claude goes through the list when a session reports, before it starts another one, before it ends its turn and when you open the main session again. It looks up the real state of each session, so one that went quiet without a report is noticed too. A cloud session can finish without a message, so Claude also looks at its branch. Every session is in one of these states:

| State | What the main session does |
|-------|----------------------------|
| Working, itself or its agents | Leaves it alone |
| Merged, closed or result delivered | Checks the result, archives it, starts the next issue |
| Pull request open, or a finished branch in the cloud | Opens the pull request if there is none. Sees it through: checks, review, merge, by the [normal rules](shipping.html) |
| Stopped before it was done | Sends it the next step once. If there is still no progress, writes what is done and what is left in the issue, archives it and starts a fresh session from the issue. If that one stops too, asks you |
| Waiting for the user | Asks you in the main session, all waiting questions in one list, and passes the answer on |
| Waiting for something else, such as a usage limit or another pull request | Notes what it waits for and picks it up when that is over |
| No longer needed | Says so in the issue and archives it |

While a side session still works, the main session also schedules one check within the hour, if it has a tool that can wake it later.

An answer you give is passed on as that answer only. It approves nothing else: what needed your yes still needs it, in the session that asks. A permission prompt in a side session stays there for you to answer.

## When a session is archived

Claude archives a side session without asking you, in the same turn it learns the work is finished or no longer needed. That includes one you typed in, unless you asked to keep it.

Before archiving, it commits and pushes what is left to the session's branch. For anything that cannot be pushed, such as a file on the never-stage list, it names the file in the issue and keeps a copy outside the session's worktree.

It never archives:

- a session you opened yourself;
- a pinned session;
- a running session.

## When a session is opened again

The list is a file, so a reopened main session still has it. Claude goes through it by the same rules and says in one line what changed. If there is nothing to do, Claude says nothing. Without a list, it looks at the side sessions it started.

The `SessionStart` hook for `session-check.py` matches `startup|resume`. On `startup` it runs the quick install check, then [counts open work](self-check.html#when-a-session-starts) in the checkout. For a single waiting loop you might see `pipelinekit: 1 judge loop waits for you (loop.py status --kind build --name 1-live).` Set `PIPELINEKIT_OPEN_WORK=0` to turn off that line.

On `resume` the hook sends Claude a fixed reminder about side sessions without displaying a message or running the check. Set `PIPELINEKIT_SESSION_CHECK=0` to turn off the check, the open-work line and the reminder. The rule in `CLAUDE.md` still applies.

## In the CLI and elsewhere

In the CLI and anywhere else without the tools to start, list, message and archive sessions, Claude skips this rule silently. It works in the session you are in, as before, and you see no message about side sessions.

## The Desktop setting

Claude Code Desktop has an optional setting that archives a session when its pull request closes. It works alongside the kit's rule, which also covers finished side sessions that never opened a pull request. `/kit` mentions the setting as a tip.

## Limits

The rule is an instruction for Claude. The hook only reminds: it cannot list, message or archive sessions, and it does not check that Claude went through the list before it ended a turn. A session that goes quiet while the main session is idle is noticed at the next scheduled check, or when you next write to the main session or open it again.

The reminder depends on Desktop sending a `SessionStart` event with source `resume` when you reopen the session. Claude acts on your first turn after reopening, so opening the window alone does nothing.

Claude skips the confirmation question before archiving, but Claude Code may still show a permission prompt for the archive tool.
