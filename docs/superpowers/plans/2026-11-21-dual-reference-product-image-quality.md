# Dual-Reference Product Image Quality Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make every product-image edit preserve the original uploaded product, execute a persisted itemized change brief, and expose itemized quality evidence through one bounded auto-repair cycle.

**Architecture:** SQLite persists an immutable root product asset, normalized request briefs, immutable suggestion sets, all review attempts, and category-level learning. The orchestrator converts direct requirements or a confirmed suggestion set into one canonical brief; the generation worker sends the root product plus the previous result in a fixed order, and the reviewer compares those references against the candidate and the same brief. The API and Next.js UI fail closed and render requirement checks, preservation checks, defects, and attempt history.

**Tech Stack:** Python 3.9, FastAPI, SQLite, `unittest`, TypeScript, Next.js 16, React, Vitest.

**Spec:** `docs/superpowers/specs/2026-11-21-dual-reference-product-image-quality-design.md`

## Global Constraints

- One user turn may create at most one paid image task.
- One image task makes at most two Seedream calls and at most two quality-review calls; provider failures are never retried automatically.
- Only `COMPLETED + PASSED` results expose download or editor actions.
- Root product assets, suggestion sets, generations, and selected requirements must belong to the current session.
- `required_changes` contains 1-8 unique requirements; every requirement has an ID, category, label, instruction, and acceptance criterion.
- Requirement categories are exactly `TEXTURE_DETAIL`, `SCENE_COLOR`, `COMPOSITION_LAYOUT`, `DETAIL_CLEANUP`, and `OTHER`.
- Legacy prompt/instruction calls remain readable and normalize to one requirement; legacy images are never presented as quality failures without a report.
- Automated tests use fake providers and make no real Ark request. Real paid acceptance remains separately authorized.
- Learning cannot alter models, tools, budgets, call limits, credentials, quality thresholds, approval policy, or code.

## Review Focus

- A missing, cross-session, or cyclic parent/root chain must stop before Seedream; Task 3 adds these tests.
- `select_all` or selected IDs against a stale/cross-session requirement set must be rejected rather than silently falling back; Task 2 adds these tests.
- A reviewer response with missing, duplicate, or unknown requirement IDs must become `QUALITY_REVIEW_ERROR`; Task 4 adds these tests.
- `PARTIAL` on any required change, or any failed preservation check, must block delivery even with score 85+; Task 4 adds these tests.
- Legacy rows and legacy tool arguments must remain readable, accurately labeled, and fail closed without invented review reasons; Tasks 1 and 6 add these tests.

---

### Task 1: Persist root references, request briefs, suggestion sets, and expanded reviews

**Files:**
- Modify: `services/api/app/database.py`
- Modify: `services/api/app/repositories.py`
- Modify: `services/api/app/schemas.py`
- Modify: `services/api/tests/test_persistence.py`

**Interfaces:**
- Consumes: existing `Database`, `AgentRepository`, `GenerationView`, `generation_jobs`, and `quality_reviews`.
- Produces: `GenerationView.root_source_asset_id: Optional[str]`, `GenerationView.request_brief: Optional[Dict[str, Any]]`, `AgentRepository.create_edit_requirement_set(...)`, `AgentRepository.get_edit_requirement_set(...)`, and expanded quality-review persistence.

- [ ] **Step 1: Write failing persistence and migration tests**

Add tests that assert:

- new generation rows round-trip `root_source_asset_id` and canonical `request_brief_json`;
- an immutable requirement set round-trips session ID, source generation ID, five complete requirement fields, and timestamps;
- `quality_reviews` round-trip ordered `requirement_checks` and `preservation_checks` in addition to defects;
- initializing a legacy database preserves row IDs/counts, leaves new fields nullable/empty, and keeps the old generation `UNREVIEWED`.

- [ ] **Step 2: Run persistence tests and verify RED**

Run from `services/api`: `python -m unittest tests.test_persistence -v`

Expected: FAIL because the new columns, table, view fields, and repository methods do not exist.

- [ ] **Step 3: Add the idempotent SQLite migration**

In `database.py`:

- add nullable `root_source_asset_id` and `request_brief_json` to `generation_jobs`;
- add non-null JSON columns defaulting to `[]` for `requirement_checks_json` and `preservation_checks_json` on `quality_reviews`;
- create `edit_requirement_sets(id, session_id, source_generation_id, requirements_json, created_at)` with foreign keys and session/source index;
- create `requirement_failure_memories(id PRIMARY KEY, category UNIQUE, occurrence_count, guidance, last_evidence, last_generation_id, enabled, first_seen_at, last_seen_at)` with the fixed category check.

Use the existing column-inspection migration pattern; do not rebuild or rewrite legacy tables.

- [ ] **Step 4: Implement repository and schema round trips**

Add or extend these signatures:

```python
AgentRepository.create_generation(..., root_source_asset_id: Optional[str] = None,
                                  request_brief: Optional[Dict[str, Any]] = None) -> GenerationView
AgentRepository.create_edit_requirement_set(session_id: str, source_generation_id: str,
                                            requirements: List[Dict[str, Any]]) -> Dict[str, Any]
AgentRepository.get_edit_requirement_set(requirement_set_id: str) -> Dict[str, Any]
AgentRepository.create_quality_review(..., requirement_checks: List[Dict[str, Any]],
                                      preservation_checks: List[Dict[str, Any]]) -> Dict[str, Any]
AgentRepository.list_quality_reviews(generation_id: str) -> List[Dict[str, Any]]
```

JSON serializers must return parsed objects; missing legacy JSON must produce `None` or empty arrays, never malformed strings.

- [ ] **Step 5: Run persistence tests and full backend suite**

Run: `python -m unittest tests.test_persistence -v`

Then: `python -m unittest discover -s tests -v`

Expected: all PASS, no network calls.

- [ ] **Step 6: Commit Task 1**

```powershell
git add services/api/app/database.py services/api/app/repositories.py services/api/app/schemas.py services/api/tests/test_persistence.py
git commit -m "feat: persist dual-reference image briefs"
```

### Task 2: Normalize direct requirements and confirmed suggestion sets

**Files:**
- Create: `services/api/app/request_briefs.py`
- Create: `services/api/tests/test_request_briefs.py`
- Modify: `services/api/app/agent/tools.py`
- Modify: `services/api/app/agent/prompts.py`
- Modify: `services/api/app/agent/orchestrator.py`
- Modify: `services/api/tests/test_agent_orchestrator.py`

**Interfaces:**
- Consumes: Task 1 requirement-set repository methods.
- Produces: immutable `RequestBrief`, `Requirement`, `normalize_direct_brief(...)`, `resolve_requirement_selection(...)`, free tool `propose_edit_requirements`, and structured generate/edit tool arguments.

- [ ] **Step 1: Write failing brief normalization tests**

Test these literal behaviors:

- 1-8 direct requirements normalize whitespace, receive stable `req-1...req-N` IDs, and preserve the fixed category enum;
- duplicate, empty, oversized, extra-field, or invalid-category entries are rejected;
- legacy `prompt` or `instruction` becomes one `OTHER` requirement with a concrete acceptance criterion;
- `select_all=true` expands every persisted requirement in order;
- selected IDs preserve persisted order and reject unknown, duplicate, empty, cross-session, and mismatched-source sets.

- [ ] **Step 2: Run brief tests and verify RED**

Run: `python -m unittest tests.test_request_briefs -v`

Expected: FAIL because `request_briefs.py` and structured validators do not exist.

- [ ] **Step 3: Implement immutable brief types and resolvers**

Create:

```python
@dataclass(frozen=True)
class Requirement:
    id: str
    category: str
    label: str
    instruction: str
    acceptance_criteria: str

@dataclass(frozen=True)
class RequestBrief:
    required_changes: Tuple[Requirement, ...]
    preserve_rules: Tuple[str, ...]
    forbidden_changes: Tuple[str, ...]
    aspect_ratio: str

normalize_direct_brief(arguments: Mapping[str, Any], *, default_aspect_ratio: str) -> RequestBrief
resolve_requirement_selection(requirement_set: Mapping[str, Any], arguments: Mapping[str, Any],
                              *, session_id: str, source_generation_id: str,
                              default_aspect_ratio: str) -> RequestBrief
```

Always append the fixed product-fidelity and no-watermark rules server-side; do not trust the Agent to supply them.

- [ ] **Step 4: Extend tool schemas and orchestration**

- Add free `propose_edit_requirements(source_generation_id, requirements[])` and persist its immutable set.
- Extend `generate_product_image` and `edit_previous_image` with structured fields from the spec while accepting legacy prompt/instruction shapes during migration.
- For edit, require exactly one source of requirements: direct `requirements[]` or `requirement_set_id` plus selection.
- Pass the canonical `RequestBrief` to `GenerationService`; the Agent never supplies `root_source_asset_id`.
- Update the system prompt so suggestions are proposed through the free tool and later selected by stable IDs.

- [ ] **Step 5: Add orchestrator integration tests**

Test a full sequence: propose four requirements, user says “4点都要”, Agent selects all, and the created generation stores exactly four requirements. Also test direct requirements, partial selection, cross-session rejection, one-paid-task cumulative limits, duplicate request IDs, and the existing two-round tool bound.

- [ ] **Step 6: Run focused and full backend tests**

Run: `python -m unittest tests.test_request_briefs tests.test_agent_orchestrator -v`

Then: `python -m unittest discover -s tests -v`

Expected: all PASS.

- [ ] **Step 7: Commit Task 2**

```powershell
git add services/api/app/request_briefs.py services/api/tests/test_request_briefs.py services/api/app/agent/tools.py services/api/app/agent/prompts.py services/api/app/agent/orchestrator.py services/api/tests/test_agent_orchestrator.py
git commit -m "feat: persist and execute itemized edit requirements"
```

### Task 3: Generate with immutable root and previous-version references

**Files:**
- Modify: `services/api/app/generations.py`
- Modify: `services/api/app/prompt_policy.py`
- Modify: `services/api/app/main.py`
- Modify: `services/api/app/acceptance.py`
- Modify: `services/api/tests/test_generations.py`
- Modify: `services/api/tests/test_agent_orchestrator.py`

**Interfaces:**
- Consumes: Task 2 `RequestBrief` and Task 1 generation fields.
- Produces: `GenerationService.enqueue(..., root_source_asset_id, request_brief, ...)`, `AgentRepository.resolve_root_source_asset_id(...)`, and fixed image ordering for initial, edit, and repair calls.

- [ ] **Step 1: Write failing dual-reference worker tests**

Assert:

- initial generation sends one image and stores root equal to the uploaded source;
- edit sends images in exact order `(root original, previous output)` and preserves the same root across multiple parent generations;
- repair sends `(root original, previous output, failed candidate)` without duplicate images;
- prompts enumerate every required change and acceptance criterion, plus preserve/forbidden rules;
- missing assets, cross-session roots, parent cycles, or an unresolved legacy root stop before the image provider is called.

- [ ] **Step 2: Run generation tests and verify RED**

Run: `python -m unittest tests.test_generations -v`

Expected: FAIL because the worker currently treats only `source_asset_id` as the truth reference.

- [ ] **Step 3: Implement safe root resolution**

Add:

```python
AgentRepository.resolve_root_source_asset_id(generation_id: str, *, max_depth: int = 100) -> str
```

Prefer a persisted root ID, otherwise walk parents to the earliest source. Track visited generation IDs, enforce the depth bound, and validate asset/session ownership.

- [ ] **Step 4: Compile prompts from the canonical brief**

Extend `ImagePromptPolicy` with:

```python
build_initial(brief: RequestBrief) -> str
build_repair(brief: RequestBrief, report: QualityReport) -> str
```

The repair prompt includes only failed/partial requirement checks, failed preservation checks, and defects; it explicitly freezes passed requirements and all unmentioned areas.

- [ ] **Step 5: Wire fixed reference ordering through service and worker**

Persist root and brief at enqueue time. Deduplicate identical root/source assets for first generation. Build `QualityReviewRequest` with root, optional previous image, candidate, brief, and actual prompt. Update acceptance wiring without issuing a real request.

- [ ] **Step 6: Run focused and full backend tests**

Run: `python -m unittest tests.test_generations tests.test_agent_orchestrator -v`

Then: `python -m unittest discover -s tests -v`

Expected: all PASS.

- [ ] **Step 7: Commit Task 3**

```powershell
git add services/api/app/generations.py services/api/app/prompt_policy.py services/api/app/main.py services/api/app/acceptance.py services/api/tests/test_generations.py services/api/tests/test_agent_orchestrator.py
git commit -m "feat: preserve original product across image edits"
```

### Task 4: Enforce itemized quality reports and targeted repair

**Files:**
- Modify: `services/api/app/quality.py`
- Modify: `services/api/app/generations.py`
- Modify: `services/api/app/prompt_policy.py`
- Modify: `services/api/tests/test_quality.py`
- Modify: `services/api/tests/test_generations.py`

**Interfaces:**
- Consumes: Task 2 requirement IDs/categories and Task 3 multi-reference `QualityReviewRequest`.
- Produces: `RequirementCheck`, `PreservationCheck`, expanded `QualityReport`, strict parser validation, and both review attempts persisted in order.

- [ ] **Step 1: Write failing strict-parser tests**

Cover exact-key JSON with:

- every required ID appearing exactly once;
- statuses only `PASS`, `PARTIAL`, `FAIL`;
- preservation codes exactly `PRODUCT_STRUCTURE`, `TEXT_LOGO`, `COLOR_MATERIAL`, and `UNREQUESTED_CHANGE`, each appearing once with `PASS`/`FAIL`;
- rejected missing/unknown/duplicate requirement IDs, missing preservation codes, extra fields, oversized text, contradictory pass, and invalid enums;
- any `PARTIAL`/`FAIL`, failed preservation check, score below 85, or `CRITICAL` defect forcing `passed=false`.

- [ ] **Step 2: Run quality tests and verify RED**

Run: `python -m unittest tests.test_quality -v`

Expected: FAIL because reports currently contain only score, defects, summary, and pass.

- [ ] **Step 3: Expand quality types and production protocol**

Add frozen types:

```python
RequirementCheck(requirement_id: str, status: str, evidence: str)
PreservationCheck(code: str, status: str, evidence: str)
QualityReport(passed: bool, score: int,
              requirement_checks: Tuple[RequirementCheck, ...],
              preservation_checks: Tuple[PreservationCheck, ...],
              defects: Tuple[QualityDefect, ...], summary: str)
```

The production reviewer prompt must state image roles, embed the canonical brief, provide the exact JSON schema and enums, and forbid tools/reasoning/extra fields.

- [ ] **Step 4: Persist both review attempts and target repair**

Store checks in Task 1 columns. The API-facing repository must return reviews ordered by attempt number. On first failure, build repair only from failed checks/defects; on second failure, keep both reports and stop with `QUALITY_GATE_FAILED`.

- [ ] **Step 5: Add state-machine integration assertions**

For PASS, FAIL→PASS, FAIL→FAIL, malformed review, and provider failure, assert image/review call counts, ordered candidate assets, ordered review payloads, requirement completion, latest preview, score, and no `COMPLETED + PASSED` contradiction.

- [ ] **Step 6: Run focused and full backend tests**

Run: `python -m unittest tests.test_quality tests.test_generations -v`

Then: `python -m unittest discover -s tests -v`

Expected: all PASS.

- [ ] **Step 7: Commit Task 4**

```powershell
git add services/api/app/quality.py services/api/app/generations.py services/api/app/prompt_policy.py services/api/tests/test_quality.py services/api/tests/test_generations.py
git commit -m "feat: verify every requested image change"
```

### Task 5: Learn non-product-specific requirement failure patterns

**Files:**
- Modify: `services/api/app/learning/service.py`
- Modify: `services/api/app/repositories.py`
- Modify: `services/api/tests/test_learning.py`
- Modify: `services/api/tests/test_learning_api.py`

**Interfaces:**
- Consumes: Task 1 `requirement_failure_memories` table and Task 4 requirement checks.
- Produces: `LearningService.record_requirement_failures(generation_id, brief, report)`, category memory views, controls, and audit events.

- [ ] **Step 1: Write failing learning tests**

Assert that failed/partial checks increment only their fixed category, store bounded generic evidence and the latest generation ID, appear in Learning Center data, preserve disable/delete controls, and never store product-specific prompt text, brand names, asset IDs other than generation linkage, model settings, or provider reasoning.

- [ ] **Step 2: Run learning tests and verify RED**

Run: `python -m unittest tests.test_learning tests.test_learning_api -v`

Expected: FAIL because requirement-category memories do not exist.

- [ ] **Step 3: Implement fixed category guidance and audit**

Add a fixed guidance mapping for the five categories. Implement repository upsert/list/update/delete and expose stable `requirement:<uuid>` IDs through the existing learning API. Automatic reviews preserve a disabled memory; explicit user feedback may re-enable it.

- [ ] **Step 4: Feed enabled category guidance into prompt compilation**

`ImagePromptPolicy` may append only the fixed guidance string for enabled categories. It must not copy raw evidence or product-specific text into future prompts.

- [ ] **Step 5: Run focused and full backend tests**

Run: `python -m unittest tests.test_learning tests.test_learning_api -v`

Then: `python -m unittest discover -s tests -v`

Expected: all PASS.

- [ ] **Step 6: Commit Task 5**

```powershell
git add services/api/app/learning/service.py services/api/app/repositories.py services/api/app/prompt_policy.py services/api/tests/test_learning.py services/api/tests/test_learning_api.py
git commit -m "feat: learn requirement failure categories"
```

### Task 6: Return complete quality evidence through the API

**Files:**
- Modify: `services/api/app/routes/agent.py`
- Modify: `services/api/app/routes/generations.py`
- Modify: `services/api/tests/test_agent_api.py`
- Modify: `packages/contracts/src/index.ts`
- Modify: `apps/web/lib/agent-api.ts`
- Modify: `apps/web/tests/agent-api.test.ts`

**Interfaces:**
- Consumes: Tasks 1-5 persisted root, brief, and ordered reviews.
- Produces: camelCase `rootSourceAssetId`, `requestBrief`, `qualityReviews`, requirement/preservation checks, and fail-closed frontend parsing.

- [ ] **Step 1: Write failing backend payload tests**

Assert session history and generation polling return the same payload with root ID, complete brief, attempts, ordered reviews, checks, defects, and no local path, raw credential, provider reasoning, or unregistered asset data. Legacy generations return `requestBrief=null`, `qualityReviews=[]`, and `qualityStatus=UNREVIEWED`.

- [ ] **Step 2: Run backend API tests and verify RED**

Run: `python -m unittest tests.test_agent_api -v`

Expected: FAIL because only the latest summary review is exposed.

- [ ] **Step 3: Implement shared backend serialization**

Build one serializer used by history and polling. Preserve the existing `qualityReview` latest-review compatibility field while adding ordered `qualityReviews`.

- [ ] **Step 4: Write failing contract/parser tests**

Add TypeScript fixtures for full data, legacy data, duplicate/unknown requirement IDs, invalid statuses, invalid scores, missing evidence, and mismatched attempt/review ordering. Invalid quality data must throw and never downgrade to deliverable.

- [ ] **Step 5: Implement contracts and fail-closed parsing**

Add exact types for `RequestBrief`, `RequirementCheck`, `PreservationCheck`, and `QualityReview[]`. Validate 1-8 unique requirements, complete review IDs, bounded attempts, and legacy fallback only when all new fields are absent.

- [ ] **Step 6: Run focused backend/frontend tests**

Run: `python -m unittest tests.test_agent_api -v`

Then: `pnpm --filter @creation-engine/web exec vitest run tests/agent-api.test.ts`

Expected: all PASS.

- [ ] **Step 7: Commit Task 6**

```powershell
git add services/api/app/routes/agent.py services/api/app/routes/generations.py services/api/tests/test_agent_api.py packages/contracts/src/index.ts apps/web/lib/agent-api.ts apps/web/tests/agent-api.test.ts
git commit -m "feat: expose itemized product image reviews"
```

### Task 7: Explain failures and history accurately in the UI

**Files:**
- Modify: `apps/web/components/agent/GenerationCard.tsx`
- Create: `apps/web/components/agent/QualityEvidence.tsx`
- Modify: `apps/web/components/agent/MessageList.tsx`
- Modify: `apps/web/components/learning/LearningCenter.tsx`
- Modify: `apps/web/app/globals.css`
- Modify: `apps/web/tests/agent-workspace.test.tsx`
- Modify: `apps/web/tests/learning-center.test.tsx`

**Interfaces:**
- Consumes: Task 6 contracts and parsed payloads.
- Produces: itemized requirement/preservation/defect UI, two-attempt timeline, accurate legacy copy, and deterministic next-step messaging.

- [ ] **Step 1: Write failing component tests**

Assert:

- PASS shows score, every requirement with evidence, attempt count, download, continue, and editor;
- final FAIL shows score, failed/partial requirement rows, preservation failures, defect severity/region/evidence/repair instruction, and both attempt summaries;
- legacy `UNREVIEWED` says “历史结果 · 未执行新版自动质检” and never says “质检未通过” or invents a reason;
- ERROR explains that quality could not be verified and blocks delivery;
- no blocked state exposes download/editor;
- Learning Center renders category counts and fixed guidance without raw product evidence in the prompt-rule display.

- [ ] **Step 2: Run component tests and verify RED**

Run: `pnpm --filter @creation-engine/web exec vitest run tests/agent-workspace.test.tsx tests/learning-center.test.tsx`

Expected: FAIL because the card currently renders only a summary.

- [ ] **Step 3: Build `QualityEvidence` and integrate the card**

Render four sections only when data exists: requirement completion, product preservation, defects, and attempt timeline. Use text plus icons so severity is not color-only. Keep candidate preview for blocked results and preserve existing continuation behavior.

- [ ] **Step 4: Add deterministic failure explanation**

The card derives a short headline from structured data: highest-severity defect, count of failed/partial requirements, and whether auto-repair was exhausted. Do not call an Agent model to summarize the report.

- [ ] **Step 5: Run frontend tests, typecheck, and lint**

Run: `pnpm --filter @creation-engine/web test`

Then: `pnpm --filter @creation-engine/web typecheck`

Then: `pnpm --filter @creation-engine/web lint`

Expected: tests/typecheck PASS; lint has zero errors and no new warning class.

- [ ] **Step 6: Commit Task 7**

```powershell
git add apps/web/components/agent/GenerationCard.tsx apps/web/components/agent/QualityEvidence.tsx apps/web/components/agent/MessageList.tsx apps/web/components/learning/LearningCenter.tsx apps/web/app/globals.css apps/web/tests/agent-workspace.test.tsx apps/web/tests/learning-center.test.tsx
git commit -m "feat: explain every image quality decision"
```

### Task 8: Full non-paid verification, migration rehearsal, and live restart

**Files:**
- Modify if needed: `README.md`
- Modify if needed: `scripts/Test-ArkAgentAcceptance.ps1`
- Modify if needed: `services/api/app/acceptance.py`
- Modify if needed: `services/api/tests/test_acceptance.py`

**Interfaces:**
- Consumes: completed backend/frontend implementation.
- Produces: verified local application with real paid acceptance still opt-in.

- [ ] **Step 1: Run the full backend suite**

Run from `services/api`: `python -m unittest discover -s tests -v`

Expected: all PASS; no real Ark request.

- [ ] **Step 2: Run full frontend verification**

Run: `pnpm --filter @creation-engine/web test`

Then: `pnpm --filter @creation-engine/web typecheck`

Then: `pnpm --filter @creation-engine/web lint`

Then: `pnpm --filter @creation-engine/web build`

Expected: all exit 0; lint introduces no new warning class.

- [ ] **Step 3: Verify migration on a copied live database**

Copy `.data/creation-engine.sqlite3` to a unique temporary directory, initialize `Database` against the copy, and assert unchanged session/message/generation IDs and counts, preserved old outputs, correct nullable/empty new fields, and no write to the live file.

- [ ] **Step 4: Verify the real-acceptance cost guard without a paid call**

Run the PowerShell acceptance script without its explicit paid flag and assert nonzero exit before Python/provider invocation. Update the disclosure if the real acceptance path's maximum Agent/Image/Review calls changed; never run the paid flag during implementation.

- [ ] **Step 5: Update documentation**

Document dual references, suggestion confirmation, itemized reviews, legacy labeling, learning boundaries, maximum calls, and the exact separate real-acceptance authorization.

- [ ] **Step 6: Review and restart the live app**

Run `git diff --check` and inspect `git status --short`; preserve the user-owned untracked `outputs/` directory. Restart through `scripts/Stop-CreationEngine.ps1` and `scripts/Start-CreationEngine.ps1 -NoBrowser`, then verify `/health`, configured model IDs, root page, Learning Center, a legacy card, and a synthetic test-mode itemized failure without a real Ark call.

- [ ] **Step 7: Commit Task 8**

```powershell
git add README.md scripts/Test-ArkAgentAcceptance.ps1 services/api/app/acceptance.py services/api/tests/test_acceptance.py
git commit -m "test: verify dual-reference image quality workflow"
```

