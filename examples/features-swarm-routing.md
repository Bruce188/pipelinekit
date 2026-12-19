# Feature Pipeline — swarm model routing + tiered review

> Copy to `docs/features-swarm-routing.md` and run `/pipeline docs/features-swarm-routing.md`.
> Background and rationale: `docs-source/swarms.md` (rendered: `documentation/swarms.html`).
>
> Goal: stop spending the top-tier model (Fable) on every review. Fable plans and breaks ties; Opus leads and executes; a second model family (Astra via Codex) sits on the review panel; a local OpenAI-compatible model (Qwen4-35B-A3B on llama-server) pre-filters reviews and takes mechanical tasks.
>
> Features are ordered by dependency: later ones assume earlier ones merged.

---

## feat/model-enum-fable

**Description:** Extend every `model:` surface to accept `fable` in addition to `opus | sonnet | haiku | inherit`: agent frontmatter (`claude/agents/CLAUDE.md` rules), skill frontmatter (`claude/skills/CLAUDE.md` rules), the `/pipeline` phase model table, the `REVIEW.md` `review-model:` validator, and the model-overlay resolver (add `claude/model-overlays/fable.md` and a versioned slug for the current Fable release, following the existing fallback chain). Before wiring, verify the slug the Agent tool actually accepts for Fable on the current harness; if the bare alias is rejected, map `fable` to the full model ID in one place and document it.

**Constraints:** Do not change any agent's current default model in this feature. Existing `opus | sonnet | haiku | inherit` behaviour must be byte-identical. One mapping table for alias → model ID; no scattered literals.

**Acceptance Criteria:**
1. `model: fable` passes every frontmatter/lint check that `model: opus` passes.
2. `REVIEW.md` `review-model: fable` is accepted; an unknown value still fails with the existing error.
3. Overlay resolution for `fable` follows versioned slug → `fable.md` → `claude.md` → no-op, covered by a test.
4. A test asserts the alias → model-ID mapping exists exactly once in the codebase.

### Run Log

---

## feat/phase-model-roles

**Description:** Change `/pipeline` phase defaults to the swarm doctrine: plan → `fable`, analyze → `opus`, implement (lead + TDD workers) → `opus`, review → tiered (see next feature; until it merges, `opus`). Make every phase default overridable from a single project config block (e.g. `PIPELINE.md` or a `pipeline-models:` section in `REVIEW.md` — pick one and document it) so users without Fable access can fall back to `opus` for planning. Enforce the same-family rule: when a lead dispatches workers, workers inherit the lead's model family unless the task prompt `Model:` header explicitly overrides, and a cross-family override (e.g. Fable lead → non-Claude worker) logs a `CROSS_FAMILY_DISPATCH` warning.

**Constraints:** Task prompt `Model:` header precedence over phase default stays as today. Do not touch the UAT and docs phases (stay `sonnet`). Update `docs-source/review-cost.md` and the phase table in `claude/skills/pipeline/SKILL.md`.

**Acceptance Criteria:**
1. With no config, plan dispatch passes `model: fable` and implement passes `model: opus`.
2. A config override `plan: opus` makes the plan dispatch use `opus`.
3. A worker dispatched without a `Model:` header inherits the lead's family.
4. A cross-family worker override emits exactly one `CROSS_FAMILY_DISPATCH` log line and still dispatches.
5. Rendered docs updated via `render.py`; `richness_check.py` passes.

### Run Log

---

## feat/review-tiered-escalation

**Description:** Restructure `/review` (pipeline-review) into four escalation tiers. Tier 0: CI/tests/lint/types — reject with no model call on failure. Tier 1: optional local pre-filter (provider from `feat/local-openai-worker-provider`; skipped silently when unavailable). Tier 2: a panel of at least two model families (default: `opus` + `codex`/Astra via `claude/host-adapters/codex.sh`; optional third, e.g. Gemini, via `gemini.sh`). Tier 3: escalation model (default `fable`) invoked ONLY when the panel disagrees or any panelist rates shipping risk medium/high. Every reviewer answers the three questions (meaningful win? risk of merging now? complexity worth it?) and emits structured `win: high|medium|low` and `risk: low|medium|high` fields, scored separately. Configure via `REVIEW.md`: `review-panel:` (list), `review-escalation-model:`, `review-prefilter:` (on/off). If a required panel member is unavailable (host adapter exit 2), STOP and report — never substitute a model or shrink the panel.

**Constraints:** Preserve the existing severity/category taxonomy and the 6-agent specialist fan-out for large diffs as the content of the Claude panel seat; this feature changes who sits on the panel and when escalation fires, not the specialist prompts. Keep `--no-teams`, `--scope`, `--force` semantics. Record per-tier invocation counts in the review output so cost savings are observable.

**Acceptance Criteria:**
1. A tier-0 failure produces a review verdict without any model dispatch.
2. When both panelists return `risk: low`, the escalation model is not invoked.
3. When panelists disagree, or either returns `risk: medium|high`, the escalation model is invoked exactly once.
4. A missing panel host adapter (exit 2) aborts the review with `PANEL_UNAVAILABLE: <member>` and no substitution.
5. "Green CI" alone never yields `risk: low` — covered by a fixture where CI passes but the diff has an unhandled error path.
6. Review output contains a `Tier counts:` line.

### Run Log

---

## feat/pr-sweep-skill

**Description:** Add `claude/skills/pr-sweep/SKILL.md`: rank a set of open PRs by win and shipping risk using the tiered panel from `feat/review-tiered-escalation`, then act. Scope: PRs named/linked in the invocation; if none, all open PRs authored by the current user in the current repo. Snapshot each PR's head SHA before reviewing and refuse to act if it moved. Output a ranked table (PR, win, risk, panel verdicts, next action: ship / fix / hold / drop / duplicate). Merge ONLY unanimous low-risk PRs; close PRs the panel marks obsolete or duplicate (with a comment stating why); for everything else state exactly what the PR needs. `--rank-only` never merges or closes. Win ranking weights frequency of use, not raw time saved. Low risk is defined strictly: the exact current diff would ship as-is with no fix, extra test or caveat.

**Constraints:** Uses `gh` for PR operations. Never force-push, never merge a PR whose head SHA changed since snapshot, never merge without unanimous panel agreement. Follows skill authoring rules in `claude/skills/CLAUDE.md` (block-list `allowed-tools`, `paths:` scoping, tests directory).

**Acceptance Criteria:**
1. `--rank-only` on a fixture set produces the ranked table and zero `gh pr merge` / `gh pr close` calls.
2. A PR with one non-low panel rating is never merged.
3. A PR whose head SHA changes between snapshot and action is skipped with `SHA_MOVED`.
4. Duplicate detection closes the newer duplicate with an explanatory comment.
5. Skill appears in `claude/skills/INDEX.md` after `scripts/build_skills_index.py`.

### Run Log

---

## feat/local-openai-worker-provider

**Description:** Add a host adapter `claude/host-adapters/local-openai.sh` (and a matching `claude/lib/worker-provider/local-openai.md`) that sends a prompt to any OpenAI-compatible endpoint (llama.cpp `llama-server`, Ollama, vLLM) configured via `PIPELINE_LOCAL_LLM_URL`, `PIPELINE_LOCAL_LLM_MODEL` and optional `PIPELINE_LOCAL_LLM_API_KEY`. Uses: (a) tier-1 review pre-filter, (b) worker class for tasks whose prompt header declares `worker: local-openai` — intended for mechanical tasks with objective pass/fail (renames, docstrings, lint fixes, test triage). Exit 2 when the endpoint is unset or unreachable so existing fallback semantics (`WORKER_UNAVAILABLE` → single ClaudeWorker re-dispatch) apply unchanged.

**Constraints:** Endpoint must be loopback or a tailnet address by default; refuse public hosts unless `PIPELINE_LOCAL_LLM_ALLOW_REMOTE=1`. Never log the API key. shellcheck-clean. No new Python dependencies.

**Acceptance Criteria:**
1. Unset URL → exit 2 with `WORKER_UNAVAILABLE: local-openai (endpoint unset)`.
2. Unreachable URL → exit 2 within a bounded timeout (≤ 10 s).
3. A public-IP URL without the allow flag → exit 1 with a clear error.
4. Against a stub OpenAI-compatible server, the adapter writes the completion to `<output-file>` and exits 0 (test in `claude/host-adapters/tests/`).
5. `/create-plan` documents `worker: local-openai` as a valid optional header and when to use it.

### Run Log
