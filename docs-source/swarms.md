<!--
diataxis: explanation
-->
# Agent swarms — when, how, and who does the work

A swarm is one lead thread that spawns many worker threads (sub-agents, worktree agents, remote threads) and orchestrates them toward a large body of work. This page consolidates the operating doctrine pipelinekit follows for swarms: which work qualifies, what the environment needs, which model plays which role, how review is tiered so the scarcest model is not spent on every diff, and how to size hardware.

Status: doctrine as of 2026-12. Model names and prices date quickly — re-verify before acting on the numbers.

## 1. Does this work belong in a swarm?

Swarm only work that benefits from **unbounded parallelism**: many small, independent items where you do not know in advance how many there are.

| Good fit | Bad fit |
|----------|---------|
| Performance hunts ("find every 10x win in this codebase") | One hard bug |
| Bulk migrations, lint/type cleanups across many files | Greenfield architecture, a new 3D engine |
| Many small UX/perf fixes surfaced by an audit | Figuring out *what* to build |
| PR sweeps across dozens of open PRs | Anything that needs one coherent design decision |

Rules of thumb:

- **No fixed worker count.** If the work can be described as "N workers", it is not swarm work. Do not put a number in the prompt; let the lead decide fan-out.
- **Most work should not be swarmed** — roughly 1–10% of tasks qualify, yet they can produce a third to half of merged PRs.
- **Do not use a "swarm skill" or role personas.** Tools should give the lead what it needs to fan out. Encode *workflows* (do 1, then 2, then 3), never *roles* ("you are the backend engineer").
- **Earn the right to swarm.** Prerequisite: agents already validate their own work end-to-end (tests, running app, and ideally video/screenshot evidence on the PR). If you still verify agent output by hand, a swarm will only multiply unverified slop.

## 2. Environment prerequisites

The swarm bottleneck is **CPU, RAM and realistic test environments — not GPUs**. Each worker needs somewhere to build, run tests, start a dev server and drive a browser.

1. **Compute across target OSes.** Linux workers by default; Windows/macOS/iOS/Android nodes only if the product ships there (macOS/iOS validation legally requires Apple hardware).
2. **Two-way communication.** Spawned threads bind to the parent and report back; prompt the lead explicitly to "keep track of the threads you spawn and stay current on their state" until tooling does this natively.
3. **Validation tooling.** Test suites, Playwright, simulators, real usage data — whatever proves a change works.
4. **Multi-model review** (section 4). Different model families catch different defects.
5. **Safety nets above the code.** Nightly/canary channel, feature flags, staged rollouts. Swarms raise breakage frequency; the release system must absorb it.

Remote machines are connected over Tailscale (bind agent servers to the tailnet IP only; treat pairing tokens as passwords). Isolated Linux workers run well as Proxmox LXC containers with nesting enabled for Docker.

## 3. Who does the work — model roles

Core rule: **a lead commands workers of its own model family.** Frontier models are trained to orchestrate copies of themselves; cross-family command (Fable leading Astra workers, Astra leading Neon, …) underperforms. Mix families only at *review* time.

| Role | Model | Why |
|------|-------|-----|
| Initial plan / architecture for a large feature | Fable (`/create-plan`) | Highest-judgement step, called once per feature |
| Lead (spawn, track, merge) | Opus | Same family as the workers; preserves the scarce Fable budget |
| Workers (implement, test, open PR) | Opus | Same family as the lead |
| Optional second, independent swarm | GPT-6.3 Astra via Codex, leading Astra workers | Parallel capacity outside the Claude subscription; never commands Claude workers |
| Mechanical tasks (renames, docstrings, lint fixes, test triage) | Local Qwen4-35B-A3B | Objective pass/fail, near-zero marginal cost |
| Review panel | Qwen4 pre-filter → Opus + Astra | Two families, see section 4 |
| Tie-breaks, medium/high-risk merges | Fable | Only where judgement is genuinely contested |

Pattern: **one Fable plan, dozens of Opus executions.** Using Fable to both build and judge every diff exhausts its limit long before other capacity runs out.

## 4. Tiered review — escalate, don't default to the strongest model

| Tier | Reviewer | Action | Approx. share of diffs reaching it |
|------|----------|--------|-------------------------------------|
| 0 | CI: tests, lint, types | Reject on failure; no model call | 100% |
| 1 | Local Qwen4 | Three-question pre-filter; reject obvious slop | ~100% of tier-0 passes |
| 2 | Opus + Astra (optionally Gemini 4 Neon) | Independent scoring on two axes; unanimous low-risk → merge | ~60–70% |
| 3 | Fable | Only on panel disagreement or medium/high risk (data, security, money) | ~10–20% |

Expected effect: 5–10× less top-tier model usage for the same PR throughput.

### The three review questions

Every reviewer answers, per change:

1. Does this change have a meaningful win?
2. What is the risk of merging it now?
3. Does it introduce more complexity than it is worth?

### Scoring rules (PR sweep)

- Score **win** (high / medium / low) and **shipping risk** (low / medium / high) separately. Never conflate problem severity with patch risk: a fix for severe data loss can be a low-risk patch; a big speed-up can be high-risk.
- **Low risk** means: you would ship the exact current diff as-is, with no fix, extra test or caveat. Green CI and bot approvals alone do **not** make a PR low risk.
- **Merge only unanimous low-risk PRs.** Everything else gets a stated next action (fix, hold, drop).
- **No substitution.** If a required panel model is unavailable, stop and report; never swap in another model or shrink the panel.
- **Rank-only mode** never merges or closes anything.
- Weight wins by **frequency of use**, not raw time saved: a 90% speed-up on a rare action is worth less than 20% on an action users do constantly.

### "Full stop"

Workers drive each change to just before merge — PR open, reviewed, tested, highest achievable confidence — then stop. Merging is the lead's (or human's) decision under the rules above.

## 5. Budgeting review cost

<div data-snippet="cost-calculator"></div>

Review cost compounds with fix iterations (see [`/review` cost profile](review-cost.html)). Tiering moves most of that spend to the local pre-filter and the mid-tier panel.

## 6. Hardware sizing

Worker footprint estimates (vary heavily per project):

| Worker type | RAM | Threads |
|-------------|-----|---------|
| Light (Python/.NET service, single test suite) | ~2 GB | 1–2 |
| Heavy (Node/TS build + Playwright browser, or docker-compose stack) | ~3.5–4 GB | 2–4 |

Reserve ~6–8 GB for a Windows host OS + harness, ~2–3 GB for a headless Linux host.

Local Qwen4-35B-A3B (Dec 2026 — the only open-weight Qwen4; Qwen4-27B dense not yet released) needs ~22 GB GPU-side at IQ4 plus its Engram table memory-mapped from system RAM (~11 GB). Running it on the same 32 GB machine as the swarm is not viable.

Measured / reported Qwen4-35B-A3B throughput (generation; prompt processing at 32k in brackets):

| Hardware | tok/s |
|----------|-------|
| 8 GB laptop GPU, Q2_K with expert offload | ~36 (prompt ~500–1,250) |
| Ryzen AI Max+ 395 (Strix Halo), IQ4/Q4 | 50–73 (~1,000–1,150) |
| RTX 3090 24 GB, IQ4_XS + MTP | ~130 (estimate) |
| RTX 5090 32 GB, IQ4_NL + MTP | 198–239 (~8,300) |
| DGX Spark, NVFP4 | 64–68 (~6,400) |

Prompt processing matters more than generation for agents: reviews resend 30–40k-token contexts, so prefill speed sets turn latency.

Reference tiers (EUR, Belgium/EU retail, Dec 2026; DDR5 prices are at an all-time high, so soldered-memory boxes and refurbished DDR4 workstations are the value picks):

| Goal | Pick | Approx. price | Concurrent workers added |
|------|------|---------------|---------------------------|
| Workers only, no local model | Refurbished ThinkStation P520 (8C/16T, 32 GB DDR4 ECC, cheap RDIMM upgrades) | ~€480 | 6–8 light / 4–5 heavy |
| Workers + local Qwen4, quiet, low idle power | Ryzen AI Max+ 395 64 GB mini PC (e.g. GMKtec EVO-X2) | ~€2,350 | 8–10 light / 5–7 heavy alongside Qwen4 |
| Fastest local Qwen4 on a budget | P520 + used RTX 3090 (verify PSU) | ~€1,330 | 4–5 light alongside Qwen4 |
| Not recommended for this use | RTX 5090 build (> €6,000), DGX Spark (~$7k, ARM), 128 GB+ boxes | — | — |

Beyond ~10 parallel workers the subscription quota, not hardware, is the ceiling — which is why section 3 and 4 route most work away from the top-tier model.

## See also

- [`/review` cost profile](review-cost.html)
- [`/pipeline`](pipeline.html)
- [Agents](agents.html)
