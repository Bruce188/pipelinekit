---
diataxis: explanation
---

# Side sessions

When Claude starts a side session in Claude Code Desktop, it appears under the starting session in the sidebar. Finished sessions can pile up there, making it hard to see which ones still need attention.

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

The `SessionStart` hook for `session-check.py` matches `startup|resume`. On `startup` it runs the quick install check, then [counts open work](self-check.html#when-a-session-starts) in the checkout. For a single waiting loop you might see `pipelinekit: 1 judge loop waits for you (loop.py status --kind build --name 1-live).` Set `PIPELINEKIT_OPEN_WORK=0` to turn off that line.

On `resume` the hook sends Claude a fixed reminder about side sessions without displaying a message or running the check. Set `PIPELINEKIT_SESSION_CHECK=0` to turn off the check, the open-work line and the reminder. The rule in `CLAUDE.md` still applies as work finishes.

## In the CLI and elsewhere

In the CLI and anywhere else without the tools to list and archive sessions, Claude skips this rule silently. You see no message or error about side sessions.

## The Desktop setting

Claude Code Desktop has an optional setting that archives a session when its pull request closes. It works alongside the kit's rule, which also covers finished side sessions that never opened a pull request. `/kit` mentions the setting as a tip.

## Limits

The reminder depends on Desktop sending a `SessionStart` event with source `resume` when you reopen the session. Claude acts on your first turn after reopening, so opening the window alone does not archive anything.

The rule is an instruction for Claude. The hook cannot list or archive sessions itself. Claude skips the confirmation question, but Claude Code may still show a permission prompt for the archive tool.
