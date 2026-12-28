---
diataxis: explanation
---

# Swarm rules

A swarm is several agents working on one goal at the same time. The kit holds a swarm to three rules: no fixed number of workers, workflows rather than roles, and only work that already proves itself gets swarmed. They make more agents mean more finished work rather than more noise.

## No fixed number of workers

The work sets the count. Split the goal into pieces that can be built and judged on their own, then start one worker per independent piece. Two pieces that touch the same files are one piece. A swarm of one is fine; a swarm sized to a number chosen in advance is not.

## Workflows rather than roles

A swarm runs a workflow per piece: plan, build, judge, acceptance test. It is not a standing team of personas such as "the architect" or "the tester" that hand work to each other. Each piece goes through the same steps with fresh agents, and the judge loop decides when a piece is done, by the same rules as work done by one session.

## Only work that already proves itself

Only a workflow that has already proven itself on one piece fans out. The T0 checks (CI, lint, a green base) and the acceptance test of #430 must pass on one piece before the same workflow runs on the others. A workflow that fails on one piece fails on twenty, at twenty times the cost.

<div data-snippet="chooser-quiz">
<script type="application/json">
{"title": "Can two changes run in parallel?",
 "questions": [
   {"key": "changes", "prompt": "Can each be built and judged independently, with no files in common?",
    "options": [{"value": "separate", "label": "Yes, each stands alone"}, {"value": "linked", "label": "They share files or one needs the other"}]},
   {"key": "workflow", "prompt": "Has one piece passed CI, lint and acceptance testing on a green base?",
    "options": [{"value": "proven", "label": "Yes"}, {"value": "unproven", "label": "Not yet"}]}
 ],
 "recommend": [
   {"match": {"changes": "linked"}, "pick": "Keep one worker", "why": "Group the shared edits or finish the prerequisite before starting the dependent change."},
   {"match": {"workflow": "unproven"}, "pick": "Try one piece first", "why": "Get the checks and acceptance test passing before repeating the workflow."},
   {"match": {}, "pick": "Use two workers", "why": "Give each worker one change and the whole workflow, from planning through acceptance."}
 ]}
</script>
</div>

See [Plan, build, judge](skills.html#plan-build-judge) for the loop each piece goes through.
