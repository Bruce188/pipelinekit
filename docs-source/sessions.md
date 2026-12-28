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

<div data-snippet="chooser-quiz">
<script type="application/json">
{"title": "Will Claude archive this Desktop side session?",
 "questions": [
   {"key": "session", "prompt": "Which description fits?",
    "options": [
      {"value": "protected", "label": "I pinned it or drove it myself"},
      {"value": "busy", "label": "It is working, waiting for me or has an open pull request"},
      {"value": "idle", "label": "Claude started it and none of those apply"}
    ]},
   {"key": "result", "prompt": "What has the starting session confirmed?",
    "options": [
      {"value": "closed", "label": "The pull request merged or closed"},
      {"value": "checked", "label": "The side session reported done and its work was checked"},
      {"value": "pending", "label": "Neither yet"}
    ]}
 ],
 "recommend": [
   {"match": {"session": "protected"}, "pick": "Stays in the sidebar", "why": "You decide when to archive sessions you pinned or drove yourself."},
   {"match": {"session": "busy"}, "pick": "Stays in the sidebar", "why": "Ongoing work, a pending answer or an open pull request keeps the session visible."},
   {"match": {"result": "pending"}, "pick": "Stays in the sidebar", "why": "A done message alone still needs a check of the branch, pull request or files."},
   {"match": {}, "pick": "Ready to archive", "why": "Claude can archive it this turn. If you closed the starting session, reopen it and send a message."}
 ]}
</script>
</div>

## When a session is opened again

If you closed the starting session before it could archive a finished side session, Claude can catch up when you reopen it. Claude lists the side sessions it started, applies the same rules to those still in the sidebar and names the ones it archived in one line. If there are none to archive, Claude says nothing.

The `SessionStart` hook for `session-check.py` matches `startup|resume`. On `startup` it runs the quick install check, then counts the open work in the checkout (a line such as `pipelinekit: 1 judge loop waits for you (loop.py status).`; `PIPELINEKIT_OPEN_WORK=0` turns that line off). On `resume` it sends Claude a fixed reminder about side sessions without displaying a message or running the check. Set `PIPELINEKIT_SESSION_CHECK=0` to turn off the check, the open-work line and the reminder. The rule in `CLAUDE.md` still applies as work finishes.

## In the CLI and elsewhere

In the CLI and anywhere else without the tools to list and archive sessions, Claude skips this rule silently. You see no message or error about side sessions.

## The Desktop setting

Claude Code Desktop has an optional setting that archives a session when its pull request closes. It works alongside the kit's rule, which also covers finished side sessions that never opened a pull request. `/kit` mentions the setting as a tip.

## Limits

The reminder depends on Desktop sending a `SessionStart` event with source `resume` when you reopen the session. Claude acts on your first turn after reopening, so opening the window alone does not archive anything.

The rule is an instruction for Claude. The hook cannot list or archive sessions itself. Claude skips the confirmation question, but Claude Code may still show a permission prompt for the archive tool.
