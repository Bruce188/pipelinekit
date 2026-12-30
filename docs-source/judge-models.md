---
diataxis: explanation
---

# Judge models

The judge loop runs most judges on Opus and keeps Fable for the reads where the strongest model pays off. This page says which model judges which round, and why, so you can read the `Model:` line of a brief and the `judged by` line of `loop.py status`.

## The strongest judge

The role `strongest` is the T3 role: it raises only correctness, security, data-loss and money items, and leaves test gaps and polish to the other judges; it runs on Fable unless the round only re-checks fixes and no round since its last read shows a T3 case. Its first read, the final full read, a moved base and every round with a T3 case run it on Fable.

The other judges' briefs say so too: test gaps and polish are theirs to raise. A T3 case is what calls the strongest judge in the first place: a judge at 10 next to one that names a blocker, risk scores L and H in one round, a judge who scores the risk M or H, a change to a path of the `High risk:` line, or a release PR.

## Which model, and why

The rows are read from the top; the first that fits gives the model. The first two rows are about the other judges; every row after them is about the strongest judge. The text in the last column is the why that `brief` and `status` print.

| The judge and its round | Model | Why, as printed |
|---|---|---|
| The codex judge | Codex | `second model family` |
| Any other judge but the strongest | Opus | `T2 judge` |
| The strongest judge's first read | Fable | `T3 called after round N: <the T3 case>`, or `T3 reads the whole work` |
| The strongest judge, when the base branch moved since the last round | Fable | `base moved` |
| The strongest judge in the final full read, when every judge is at 10 and some on earlier work | Fable | `final full read` |
| Any other full read of the strongest judge | Fable | `T3 reads the whole work` |
| The strongest judge, when the work so far (the whole branch against its base) changes a high-risk path or is a release PR | Fable | `T3 case in the work: <the T3 case>` |
| The strongest judge, when a round since its last read shows a T3 case | Fable | `T3 case in round N: <the T3 case>` |
| The strongest judge, when a round since its last read was counted before the loop recorded T3 cases | Fable | `round N has no T3 record` |
| The strongest judge, when it only re-checks the fixes of the round before, and that round shows no T3 case | Opus | `re-checks the fixes of round N; no T3 case in it` |
| The strongest judge, when it only re-checks the fixes of several rounds, and none of them shows a T3 case | Opus | `re-checks the fixes since round N; no T3 case in rounds N to M` |

A round counted before the loop recorded T3 cases keeps the strongest judge on Fable: the loop cannot tell whether that round showed a T3 case, so it does not guess.

## Which Opus

The kit's agents ask for `opus`, and left to itself each Claude Code version picks its own Opus for that name. The installer therefore sets `ANTHROPIC_DEFAULT_OPUS_MODEL` in the `env` block of `~/.claude/settings.json`, so `opus` means `claude-opus-5-6` whatever the Claude Code version: for the kit's agents, for `--model opus` and for `/model opus`. A project can override the variable in its own settings. `/kit` checks only the user setting in `~/.claude/settings.json`.

The installer reads the Opus version from `claude/config/settings.template.json` and records it in the install manifest. If it replaces a different version, it prints both. `/kit` warns when the user setting is missing or differs from the version in the manifest. Updating the checkout alone leaves that comparison unchanged. If you reach Claude through a provider or gateway with its own model ids, an install replaces your id too: it prints the replaced value, so set it again after the install, and `/kit` then warns that it differs. An agent or a session that names a full model id is not affected.

## Where you see it

- `loop.py brief` prints a `Model:` line under each judge's `Start:` line, for example `Model: opus (re-checks the fixes of round 2; no T3 case in it)`. Start each judge on the agent and model its `Start:` line names; the strongest judge on Opus starts as `kit-judge`.
- `loop.py status` prints a `judged by` line under each round's scorecard line, the judges grouped by model and why: `r3 judged by: general, tests on opus (T2 judge); strongest on opus (re-checks the fixes of round 2; no T3 case in it)`. A round counted before the loop recorded its models reads `judged by: not recorded`.
- The pending round's line names the model of each judge briefed: `Pending round 3: general delta on opus, strongest delta on opus` (`delta` is a brief of what changed since the judge last read).
