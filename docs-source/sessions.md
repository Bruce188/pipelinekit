---
diataxis: explanation
---

# Side sessions

When Claude starts a side session in Claude Code Desktop, it appears under the starting session in the sidebar. Finished sessions can pile up there, making it hard to see which ones still need attention.

## Working through open issues and pull requests

Say “Work through the open issues and pull requests.” Claude keeps going in that session. A direct request can be part of a longer message, such as “Fix all open issues, parallelize heavily.” Questions, single issues, requests to list or close issues, postponed work, quotes, code and pasted notifications do not start a run.

Say “stop”, “cancel this” or “pause the work” to end the run. “Stop using local sessions” leaves it running. To disable it for a project, put `Carry on: off` on its own line in the project's CLAUDE.md.

Independent builds and fixes start together in Codex cloud when available and allowed. Otherwise Claude explains why and uses the usual builder. It checks each finished run and branch, opens a draft pull request or tells you why it couldn't, and follows the usual test, judge, token and merge rules. After two identical results for one step it leaves that item and reports it. At the end it lists your decisions once, including releases, tags, production deploys, issue closures and unanswered questions.

When only cloud runs, CI or usage resets remain, you get one line with the reason and next check time. Claude waits in the foreground or uses a wake in the same session. If the host supports neither, it tells you. It never schedules a local session.

The hooks keep progress in the kit's state directory, keyed by checkout. After a question or another task, Claude answers that message first and then continues. Resuming or compacting the same session keeps the run going. A new session sees the next step and takes over only on request. Run `python3 ~/.claude/hooks/carry.py status` to see the list. The session checks GitHub and cloud results itself. The Stop hook can remind it again when work advances, a background result arrives or a wait expires. Repeating the same notification or request does not earn another reminder.

## When Claude archives one

Claude only archives side sessions it started. It acts without asking you first, in the same turn it learns that either condition holds.

- The side session's pull request merged or closed.
- The side session reported done and the starting session checked the result by looking at the branch, pull request or files.

## What it never archives

The following sessions stay in the sidebar even if they meet one of the conditions above.

- A session that is still working.
- A session the user drove themself.
- A pinned session.
- A session with an open pull request of its own.
- A session waiting on the user.

## When a session is opened again

If you closed the starting session before it could archive a finished side session, Claude can catch up when you reopen it. Claude lists the side sessions it started, applies the same rules to those still in the sidebar and names the ones it archived in one line. If there are none to archive, Claude says nothing.

The `SessionStart` hook for `session-check.py` matches `startup|resume|compact`. On `startup` it runs the quick install check, then counts the open work in the checkout (a line such as `pipelinekit: 1 judge loop waits for you (loop.py status).`; `PIPELINEKIT_OPEN_WORK=0` turns that line off). On `resume` it sends Claude a fixed reminder about side sessions without displaying a message or running the check. Set `PIPELINEKIT_SESSION_CHECK=0` to turn off the check, the open-work line and the reminder. The rule in `CLAUDE.md` still applies as work finishes.

## In the CLI and elsewhere

In the CLI and anywhere else without the tools to list and archive sessions, Claude skips this rule silently. You see no message or error about side sessions.

## The Desktop setting

Claude Code Desktop has an optional setting that archives a session when its pull request closes. It works alongside the kit's rule, which also covers finished side sessions that never opened a pull request. `/kit` mentions the setting as a tip.

## Limits

The reminder depends on Desktop sending a `SessionStart` event with source `resume` when you reopen the session. Claude acts on your first turn after reopening, so opening the window alone does not archive anything.

The rule is an instruction for Claude. The hook cannot list or archive sessions itself. Claude skips the confirmation question, but Claude Code may still show a permission prompt for the archive tool.
