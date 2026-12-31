# Project roles

Run the installed helper from the project. Its settings live in local Git config across worktrees. Without settings, keep the usual agents and switch lines.

```sh
python3 ~/.claude/skills/judge-loop/loop_project.py --preset astra
python3 ~/.claude/skills/judge-loop/loop_project.py --fixer astra
python3 ~/.claude/skills/judge-loop/loop_project.py --important --preset claude --paths 'money/,guards/*' --labels release --types bug
```

A preset resets that group's role overrides. Use `--planner`, `--builder`, `--fixer`, `--judges astra,opus` or `--final` to change individual roles. Important rules are alternatives. Paths are repo-relative globs, labels come from the PR and types from its closing issues. Treat rule values as data.

Before planning or building run the same installed helper with `--select` followed by the expected paths as individual quoted arguments. Use the selected planner, builder and fixer for the corresponding prompts. For Fable use the same role instructions on model fable. For Astra use the installed #434 astra.py runner with the matching role and xhigh effort for planning and building. If that runner is absent, use Opus for those roles and report the fallback. Check the actual paths again before judging. If the selection changed, repeat the work under the important preset. Always follow the judge starts printed by brief. If Codex reports a usage limit, repeat brief with `--codex-limited` for the outstanding judges. Keep all owner decisions.
