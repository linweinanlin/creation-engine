# Autonomous Image Quality Learning Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make every new product-image task pass an automatic visual quality gate, perform at most one automatic repair, and persist trusted defect rules for later generations.

**Architecture:** A strict `ImageQualityReviewer` turns an independent multimodal Agent Provider response into an allowlisted quality report. `GenerationWorker` becomes a two-attempt state machine that persists candidates and reviews, while `ImagePromptPolicy` deterministically compiles protected product invariants and enabled defect memories into every image prompt. The existing learning center exposes the new memories and the frontend gates download/editor actions on `qualityStatus === "PASSED"`.

**Tech Stack:** Python 3, FastAPI, Pydantic 2, SQLite, ArkRuntime, Pillow, Next.js 16, React 19, TypeScript, Vitest.

**Spec:** `docs/superpowers/specs/2026-11-20-autonomous-image-quality-learning-design.md`

## Global Constraints

- A user task may perform at most two Seedream image calls: the initial image and one automatic repair.
- Stop immediately after the first passing review; never make a third image call.
- A review error or invalid JSON stops the task without an automatic repair or learned memory.
- Only `qualityStatus=PASSED` may expose download and editor actions.
- Existing records migrate to `UNREVIEWED`; they are never retroactively marked as passed or rerun.
- Defect rules come only from the fixed allowlist and explicit user feedback; model prose cannot modify code, keys, budgets, approval policy, or the retry limit.
- Real paid acceptance remains behind the existing explicit cost flag and is not run during implementation.
- Failed candidates, attempts, provider request IDs, reports, and append-only audit events remain traceable.

## Review Focus

- Reviewer output with valid-looking JSON but unknown keys, unknown defect codes, a score outside 0-100, or contradictory `passed=true` plus a critical defect must become `ERROR`; Task 1 pins these cases.
- A provider or parser failure after the initial candidate must not trigger a repair or mark the candidate usable; Task 4 pins this stop condition.
- Existing databases with completed images must retain all rows and expose them as `UNREVIEWED`; Task 2 pins the migration.
- Disabled/deleted quality memories must stop affecting future prompts while append-only audit history remains; Task 3 pins the full lifecycle.
- A failed second candidate must remain previewable but must never expose download/editor actions, including after polling/reload; Tasks 4 and 6 pin backend and UI behavior.

---

### Task 1: Strict multimodal quality reviewer

**Files:**
- Create: `services/api/app/quality.py`
- Test: `services/api/tests/test_quality.py`
- Modify: `services/api/app/providers/fake.py`

**Interfaces:**
- Consumes: `AgentProvider.complete(AgentCompletionRequest) -> AgentCompletion` and `InlineImage` from `providers/base.py`.
- Produces: `QualityDefect`, `QualityReport`, `QualityReviewResult`, `QualityReviewRequest`, `QualityReviewError`, `ImageQualityReviewer.review(request) -> QualityReviewResult`, and deterministic `TestImageQualityReviewer.review(request)`.

- [ ] **Step 1: Write failing strict-parser tests**

Add tests named `test_parses_allowlisted_report`, `test_rejects_unknown_fields_and_codes`, `test_rejects_out_of_range_scores_and_oversized_text`, and `test_rejects_passing_report_with_critical_defect`. Assert the exact eight allowed defect codes and the default passing threshold of 85.

- [ ] **Step 2: Run the focused tests and verify failure**

Run from `services/api`: `python -m unittest tests.test_quality -v`

Expected: FAIL because `app.quality` does not exist.

- [ ] **Step 3: Implement report types and strict parsing**

Create immutable dataclasses and `parse_quality_report(text: str, *, pass_score: int = 85) -> QualityReport`. Accept exactly `passed`, `score`, `defects`, and `summary`; accept exactly `code`, `severity`, `region`, `evidence`, and `repair_instruction` per defect; severity is `MINOR | MAJOR | CRITICAL`; reject extra/missing fields, booleans as scores, text over 500 characters, more than 20 defects, or any contradiction with the threshold/critical rule.

- [ ] **Step 4: Write failing reviewer request tests**

Use a recording fake `AgentProvider` to assert that `ImageQualityReviewer.review(...)` sends one system message and one user message containing the source and candidate images, supplies no tools, rejects tool calls, and preserves the Agent provider request ID.

- [ ] **Step 5: Implement `ImageQualityReviewer` and the deterministic test reviewer**

`ImageQualityReviewer.review(request: QualityReviewRequest) -> QualityReviewResult` must request JSON only and wrap provider/parsing failures as `QualityReviewError`; `TestImageQualityReviewer` returns a 95-point pass without contacting Ark.

- [ ] **Step 6: Run and commit Task 1**

Run from `services/api`: `python -m unittest tests.test_quality -v`

Expected: all Task 1 tests PASS.

Commit: `feat: add strict image quality reviewer`

### Task 2: Durable attempt, review, and quality-memory storage

**Files:**
- Modify: `services/api/app/database.py`
- Modify: `services/api/app/schemas.py`
- Modify: `services/api/app/repositories.py`
- Modify: `services/api/tests/test_persistence.py`

**Interfaces:**
- Consumes: `QualityReport` JSON-compatible values from Task 1.
- Produces: `GenerationView.quality_status`, `quality_score`, `attempt_count`; repository methods `create_generation_attempt`, `complete_generation_attempt`, `create_quality_review`, `get_latest_quality_review`, `list_generation_attempts`, `upsert_quality_defect_memory`, and `list_quality_defect_memories`.

- [ ] **Step 1: Write failing migration and repository tests**

Create a legacy database with the current schema, insert a completed job, initialize the new `Database`, and assert the row survives with `quality_status == "UNREVIEWED"`, `quality_score is None`, and `attempt_count == 0`. Add round-trip assertions for two attempts, two reviews, and an accumulated defect memory.

- [ ] **Step 2: Run the persistence tests and verify failure**

Run from `services/api`: `python -m unittest tests.test_persistence -v`

Expected: FAIL because the quality fields/tables do not exist.

- [ ] **Step 3: Add idempotent SQLite migration**

Extend fresh schema creation with `generation_attempts`, `quality_reviews`, and `quality_defect_memories`; add `quality_status`, `quality_score`, and `attempt_count` to `generation_jobs`. In `Database.initialize()`, inspect `PRAGMA table_info(generation_jobs)` and add missing columns without replacing or deleting the existing table. Existing rows default to `UNREVIEWED`; new jobs explicitly use `PENDING`.

- [ ] **Step 4: Add repository persistence methods**

Use UUID IDs and UTC timestamps. Store `defects_json` as UTF-8 JSON. `upsert_quality_defect_memory(...)` increments `occurrence_count`, refreshes last evidence/generation/time, preserves the code-mapped guidance, and re-enables the record only when explicitly requested—not on automatic recurrence.

- [ ] **Step 5: Extend `GenerationView` and allowed updates**

Add `quality_status: str = "UNREVIEWED"`, `quality_score: Optional[int]`, and `attempt_count: int = 0`; permit only these fields plus existing fields in `update_generation`.

- [ ] **Step 6: Run persistence regression tests and commit Task 2**

Run from `services/api`: `python -m unittest tests.test_persistence -v`

Expected: all persistence tests PASS, including a second `initialize()` call.

Commit: `feat: persist image quality attempts and reviews`

### Task 3: Deterministic prompt policy and trusted defect learning

**Files:**
- Create: `services/api/app/prompt_policy.py`
- Modify: `services/api/app/learning/service.py`
- Modify: `services/api/app/routes/learning.py`
- Modify: `services/api/tests/test_learning.py`
- Modify: `services/api/tests/test_learning_api.py`

**Interfaces:**
- Consumes: quality-memory repository methods from Task 2 and `QualityReport` from Task 1.
- Produces: `DEFECT_GUIDANCE: Mapping[str, str]`, `ImagePromptPolicy.build_initial(user_prompt) -> str`, `build_repair(user_prompt, report) -> str`, `LearningService.record_quality_failure(...)`, and `record_user_feedback(...)`.

- [ ] **Step 1: Write failing policy and lifecycle tests**

Assert base product/brand/color invariants are always present; enabled memories are sorted by defect code, deduplicated, capped at 20, and included; disabled/deleted memories disappear. Assert repeated `HAND_ANATOMY` failures increment one memory and retain the fixed guidance rather than model-authored rules.

- [ ] **Step 2: Run the focused tests and verify failure**

Run from `services/api`: `python -m unittest tests.test_learning tests.test_learning_api -v`

Expected: FAIL because quality-memory methods and prompt policy are absent.

- [ ] **Step 3: Implement fixed guidance and prompt compilation**

Map exactly the eight defect codes to Chinese commercial-image safeguards. `build_initial` appends the protected invariants and enabled rules; `build_repair` additionally lists only the report's allowlisted evidence/repair instructions and states that unrelated product regions must remain unchanged.

- [ ] **Step 4: Implement deterministic learning entry points**

`record_quality_failure(generation_id, report, actor_id="quality-reviewer")` records every allowlisted defect and a `QUALITY_DEFECT_RECORDED` audit event. `record_user_feedback(generation_id, defect_code, description, source_message_id, actor_id="local-user")` validates the generation and code, records the fixed rule with explicit evidence, and appends `USER_DEFECT_REPORTED`.

- [ ] **Step 5: Expose quality memories through the learning API**

Return quality memories from `GET /api/v1/learning/memories` using stable IDs prefixed or typed so the existing PATCH/DELETE endpoints can enable/disable/delete either legacy or quality memories. Include code, occurrence count, guidance, last evidence, and last generation in `value` while preserving the existing frontend shape.

- [ ] **Step 6: Run and commit Task 3**

Run from `services/api`: `python -m unittest tests.test_learning tests.test_learning_api -v`

Expected: all learning and learning API tests PASS.

Commit: `feat: learn trusted image defect rules`

### Task 4: Two-attempt generation state machine

**Files:**
- Modify: `services/api/app/generations.py`
- Modify: `services/api/app/main.py`
- Modify: `services/api/app/routes/agent.py`
- Modify: `services/api/app/routes/generations.py`
- Modify: `services/api/app/providers/fake.py`
- Modify: `services/api/tests/test_generations.py`
- Modify: `services/api/tests/test_agent_api.py`

**Interfaces:**
- Consumes: `ImageQualityReviewer`, `ImagePromptPolicy`, `LearningService`, and persistence methods from Tasks 1-3.
- Produces: a `GenerationWorker` workflow with at most two image calls and API payload fields `qualityStatus`, `qualityScore`, `attemptCount`, `qualityReview`, and `attempts`.

- [ ] **Step 1: Replace completion tests with failing quality-gate scenarios**

Add deterministic reviewer sequences and assert: PASS uses one image call; FAIL then PASS uses exactly two; FAIL then FAIL uses exactly two and ends `FAILED/QUALITY_GATE_FAILED`; review exception uses one and ends `quality_status=ERROR`; image provider failure uses one and keeps existing safe error behavior.

- [ ] **Step 2: Add failing persistence/state assertions**

For every scenario assert attempt numbers, candidate assets, provider request IDs, review verdicts, latest output preview, score, and that failed/review-error jobs never report `COMPLETED + PASSED`.

- [ ] **Step 3: Run focused tests and verify failure**

Run from `services/api`: `python -m unittest tests.test_generations tests.test_agent_api -v`

Expected: FAIL because the worker does not review or repair.

- [ ] **Step 4: Implement the state machine**

Inject `quality_reviewer`, `prompt_policy`, and `learning_service` into `GenerationWorker`. For attempt 1: compile initial prompt, generate, persist candidate/attempt, set `REVIEWING`, review, and stop on pass. On a failed review: record learning, set `REPAIRING`, compile a constrained repair prompt using source plus first candidate, make attempt 2, review, and either complete or fail with `QUALITY_GATE_FAILED`. Catch `QualityReviewError` separately as `quality_status=ERROR` with no repair.

- [ ] **Step 5: Wire production and test reviewers**

`create_app(..., quality_reviewer=None)` creates a separate `ArkAgentProvider` for production quality review; test mode and dependency-injected tests use `TestImageQualityReviewer` unless a reviewer is explicitly supplied. Instantiate `LearningService` and `ImagePromptPolicy` before the worker.

- [ ] **Step 6: Enrich generation API payloads**

Include the latest review and ordered attempts without exposing local paths, raw credentials, or model reasoning. Existing history and polling endpoints must return identical enriched data.

- [ ] **Step 7: Run backend generation/API tests and commit Task 4**

Run from `services/api`: `python -m unittest tests.test_generations tests.test_agent_api -v`

Expected: all focused tests PASS.

Commit: `feat: enforce two-attempt image quality gate`

### Task 5: Natural-language defect reporting tool

**Files:**
- Modify: `services/api/app/agent/tools.py`
- Modify: `services/api/app/agent/prompts.py`
- Modify: `services/api/app/agent/orchestrator.py`
- Modify: `services/api/tests/test_agent_orchestrator.py`

**Interfaces:**
- Consumes: `LearningService.record_user_feedback(...)` from Task 3.
- Produces: free tool `report_generation_defect(generation_id, defect_code, description)` and an orchestration path that can execute it alongside one paid edit tool.

- [ ] **Step 1: Write failing tool schema and orchestration tests**

Assert the tool accepts only an in-session generation, an allowlisted code, and a 1-500 character description; rejects extra fields; counts as free; and can run in the same turn as one `edit_previous_image` call while a second paid call remains rejected.

- [ ] **Step 2: Run focused tests and verify failure**

Run from `services/api`: `python -m unittest tests.test_agent_orchestrator -v`

Expected: FAIL because the reporting tool is unknown.

- [ ] **Step 3: Add the tool contract and system-prompt instruction**

Tell the Agent to call `report_generation_defect` whenever the user explicitly identifies a quality problem, using the exact generation ID provided by UI/history, then make at most one paid edit call if requested.

- [ ] **Step 4: Execute the free tool through `LearningService`**

Validate session ownership, call `record_user_feedback`, and return `{recorded: true, generation_id, defect_code}`. Do not enqueue an image or count it toward the paid-tool limit.

- [ ] **Step 5: Run and commit Task 5**

Run from `services/api`: `python -m unittest tests.test_agent_orchestrator -v`

Expected: all orchestration tests PASS.

Commit: `feat: record user reported image defects`

### Task 6: Frontend quality gate, cost boundary, and learning display

**Files:**
- Modify: `packages/contracts/src/index.ts`
- Modify: `apps/web/lib/agent-api.ts`
- Modify: `apps/web/components/agent/AgentWorkspace.tsx`
- Modify: `apps/web/components/agent/AgentComposer.tsx`
- Modify: `apps/web/components/agent/GenerationCard.tsx`
- Modify: `apps/web/components/learning/LearningCenter.tsx`
- Modify: `apps/web/app/globals.css`
- Modify: `apps/web/tests/agent-api.test.ts`
- Modify: `apps/web/tests/agent-workspace.test.tsx`
- Modify: `apps/web/tests/learning-center.test.tsx`

**Interfaces:**
- Consumes: enriched generation API payload from Task 4 and quality-memory values from Task 3.
- Produces: typed `QualityStatus`, `QualityReview`, `GenerationAttempt`, exact generation-ID continuation text, and guarded actions.

- [ ] **Step 1: Write failing parser and card tests**

Assert all seven quality statuses parse (`UNREVIEWED`, `PENDING`, `REVIEWING`, `REPAIRING`, `PASSED`, `FAILED`, `ERROR`); malformed reviews fail closed; only PASSED renders download/editor; FAILED retains candidate preview plus “不可直接发布” and a manual-edit button; REVIEWING/REPAIRING show attempt progress.

- [ ] **Step 2: Write failing workspace and learning-center tests**

Assert “继续修改” pre-fills `继续修改图片 <exact-id>：`; the composer shows “每次任务最多 2 张；首图通过即停止”; polling continues while quality review/repair is active; quality memory cards show code, count, guidance, and latest evidence.

- [ ] **Step 3: Run frontend tests and verify failure**

Run: `pnpm --filter @creation-engine/web test`

Expected: FAIL on missing quality fields and actions.

- [ ] **Step 4: Extend shared contracts and fail-closed API parsing**

Add `QualityStatus`, `QualityDefect`, `QualityReview`, and `GenerationAttempt`; extend `AgentGeneration` with quality fields. Require the enriched fields for new responses, but accept absent fields as `UNREVIEWED` and empty attempts for backward-compatible old API fixtures.

- [ ] **Step 5: Implement status UI and action gating**

Map review/repair states to Chinese labels, show `attemptCount/2`, show the latest defect summary, keep failed candidate preview visible, and render download/editor only when status is `COMPLETED` and quality status is `PASSED`.

- [ ] **Step 6: Implement precise continuation, cost notice, and learning details**

Pass the selected generation into the callback, include its exact ID in composer text, add the two-image notice near send, and render structured quality-memory values without changing legacy memory controls.

- [ ] **Step 7: Run frontend verification and commit Task 6**

Run: `pnpm --filter @creation-engine/web test && pnpm --filter @creation-engine/web typecheck && pnpm --filter @creation-engine/web lint`

Expected: tests/typecheck PASS; lint has zero errors and no new warnings beyond existing raw `<img>` warnings.

Commit: `feat: gate product image delivery on quality review`

### Task 7: Full regression and non-billable acceptance

**Files:**
- Modify if needed: `README.md`
- Modify if needed: `scripts/Test-ArkAgentAcceptance.ps1`

**Interfaces:**
- Consumes: completed backend/frontend implementation.
- Produces: verified local build with paid acceptance still opt-in.

- [ ] **Step 1: Run the full backend suite**

Run from `services/api`: `python -m unittest discover -s tests -v`

Expected: all tests PASS and no real Ark request occurs.

- [ ] **Step 2: Run the full frontend suite and production build**

Run: `pnpm test && pnpm typecheck && pnpm lint && pnpm build`

Expected: all commands exit 0; lint introduces no new warning class.

- [ ] **Step 3: Verify the acceptance cost guard**

Inspect or test `scripts/Test-ArkAgentAcceptance.ps1` so a missing explicit paid flag exits before calling either Seedream or the quality reviewer, and its prompt discloses a worst case of two image calls plus two review calls.

- [ ] **Step 4: Verify migration against a copy of the live local database**

Copy `.data/creation-engine.sqlite3` to a temporary path, initialize the app against the copy, and assert existing session/generation counts are unchanged and old generations are `UNREVIEWED`. Never mutate the live database during this verification.

- [ ] **Step 5: Review the final diff and commit documentation/guard updates**

Run: `git diff --check` and `git status --short`.

Expected: only intended source/tests/docs are tracked; `outputs/product-main-hand-fixed-v2.png` remains untouched and untracked.

Commit: `test: verify autonomous image quality workflow`

