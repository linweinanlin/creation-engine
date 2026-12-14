# Ark Image Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a persistent, multi-turn Volcengine Ark image agent that can reason over user text and images, invoke controlled Seedream tools, preserve history, and improve low-risk declarative Skills under approval-gated evolution rules.

**Architecture:** FastAPI owns SQLite state, local media, Ark providers, the agent tool loop, a single-worker generation queue, and the learning policy engine. Next.js renders conversations, real generation cards, the existing editor, and a learning center. Agent and image providers are injected behind protocols so automated tests never issue paid calls; one explicitly gated acceptance script performs the authorized real Agent + Seedream request.

**Tech Stack:** Python 3.9, FastAPI, SQLite, `arkruntime`, Pillow, multipart uploads, Next.js 16, React 19, TypeScript, Vitest

**Spec:** `docs/superpowers/specs/2026-11-17-ark-product-image-loop-design.md`

## Global Constraints

- `ARK_API_KEY` remains server-only and must never be logged, stored, returned to the browser, committed, or placed in shortcut arguments.
- Default models are `doubao-seed-evolving` for the Agent and `doubao-seedream-5-0-pro-260628` for images, overridable only through server environment variables.
- Each user message may create at most one paid image job; image concurrency is exactly 1 in this local slice.
- Uploads accept only decodable JPEG, PNG, or WebP images up to 30MB and are stored under opaque UUID names.
- SQLite and media live under `.data/`, which Git ignores; API responses never expose absolute disk paths.
- Automated tests use fake providers and make zero paid/network model calls.
- Fake providers are available only through dependency injection or a subprocess-only `CREATION_ENGINE_TEST_MODE=1`; normal desktop startup must refuse fake mode and must never present fake output as a user result.
- The real acceptance path requires the explicit `-AllowPaidCall` switch and performs one Agent planning call plus one `1K` image generation.
- Agent-accessible tools cannot modify approval policy, budget limits, tool allowlists, credentials, audit events, or executable code.
- Low-risk evolution is limited to declarative prompt overlays, defaults, and routing settings that do not increase cost or permissions; all other changes require user approval.

## Review Focus

- Duplicate `clientRequestId` values must return the original message/job and never cause a second paid request; covered in Task 5 and Task 6 tests.
- Malformed, oversized, spoofed, or path-traversal uploads must fail before any provider call; covered in Task 2 tests.
- Unknown tools, cross-session assets, malformed arguments, tool loops, and a second paid tool call must be rejected; covered in Task 5 tests.
- Process restart must preserve history and mark orphaned `QUEUED/RUNNING` jobs `FAILED/INTERRUPTED` without replaying them; covered in Task 4 tests.
- Any proposed model, code, external-data, permission, or cost change must remain `PENDING_APPROVAL`, while the Agent cannot alter policy or audit rows; covered in Task 10 tests.

---

### Task 1: Persistent core schema and configuration

**Files:**
- Create: `services/api/app/config.py`
- Create: `services/api/app/database.py`
- Create: `services/api/app/repositories.py`
- Create: `services/api/app/schemas.py`
- Create: `services/api/tests/test_persistence.py`
- Modify: `.gitignore`

**Interfaces:**
- Produces: `Settings.from_env(project_root: Path) -> Settings` with `api_key`, `agent_model`, `image_model`, `data_dir`, `database_path`, and upload/cost limits.
- Produces: `Database(path: Path).initialize()`, `.connect()`, and `.recover_interrupted_jobs()`.
- Produces: `AgentRepository` methods for sessions, messages, assets, tool calls, and generation jobs.
- Produces: Pydantic views `SessionView`, `MessageView`, `AssetView`, `ToolCallView`, `GenerationView`, and `AgentCapabilityView`.

- [ ] **Step 1: Write failing persistence tests**

Add tests asserting that a session with messages, an asset, a tool call, and a generation survives a new `Database` instance; duplicate `client_request_id` returns the original user message; and recovery changes only `QUEUED/RUNNING` jobs to `FAILED` with `INTERRUPTED`.

- [ ] **Step 2: Run the persistence tests and confirm failure**

Run: `$env:PYTHONPATH='services/api'; python -m unittest services.api.tests.test_persistence -v`

Expected: FAIL because the configuration, database, repository, and schema modules do not exist.

- [ ] **Step 3: Implement settings, schema creation, transactions, and core repositories**

Use standard-library `sqlite3`, foreign keys, WAL mode, UTC ISO timestamps, explicit transactions, and parameterized SQL. Create `agent_sessions`, `agent_messages`, `assets`, `tool_calls`, and `generation_jobs` with the uniqueness and ownership constraints in the spec. Add `.data/` to `.gitignore`.

- [ ] **Step 4: Run persistence and existing backend tests**

Run: `$env:PYTHONPATH='services/api'; python -m unittest services.api.tests.test_persistence services.api.tests.test_domain services.api.tests.test_api -v`

Expected: all tests pass and no `.data` file is tracked.

- [ ] **Step 5: Commit**

Commit: `feat: add persistent agent data model`

### Task 2: Safe local media storage

**Files:**
- Create: `services/api/app/media.py`
- Create: `services/api/tests/test_media.py`
- Modify: `services/api/requirements.txt`

**Interfaces:**
- Consumes: `Settings.data_dir`, `AgentRepository.create_asset(...)`.
- Produces: `MediaStore.save_upload(session_id, filename, content_type, stream) -> AssetView`.
- Produces: `MediaStore.save_generated(session_id, data: bytes, media_type: str) -> AssetView`.
- Produces: `MediaStore.resolve_registered(opaque_name: str) -> Path`.

- [ ] **Step 1: Write failing media tests**

Cover valid PNG/JPEG/WebP, empty files, MIME/extension mismatch, undecodable bytes, exactly 30MB, over 30MB, hostile filenames, unknown media IDs, and `../` traversal. Assert invalid files create neither database rows nor provider-visible assets.

- [ ] **Step 2: Run tests and confirm failure**

Run: `$env:PYTHONPATH='services/api'; python -m unittest services.api.tests.test_media -v`

Expected: FAIL because `MediaStore` does not exist.

- [ ] **Step 3: Implement bounded streaming validation and opaque storage**

Add pinned-compatible `Pillow` and `python-multipart` requirements. Stream into a temporary file, stop after 30MB + 1 byte, verify with Pillow, normalize the accepted media type, atomically rename to a UUID filename, and only then create the asset row. Resolve downloads only through registered opaque names.

- [ ] **Step 4: Run tests**

Run: `$env:PYTHONPATH='services/api'; python -m unittest services.api.tests.test_media -v`

Expected: all media tests pass.

- [ ] **Step 5: Commit**

Commit: `feat: store agent media safely`

### Task 3: Ark Agent and Seedream provider adapters

**Files:**
- Create: `services/api/app/providers/__init__.py`
- Create: `services/api/app/providers/base.py`
- Create: `services/api/app/providers/ark.py`
- Create: `services/api/tests/test_ark_providers.py`
- Modify: `services/api/requirements.txt`

**Interfaces:**
- Produces: `AgentProvider.complete(request: AgentCompletionRequest) -> AgentCompletion`.
- Produces: `ImageProvider.generate(request: ImageGenerationRequest) -> GeneratedImage`.
- Produces: `AgentCompletion(text, tool_calls, learning_observations, provider_request_id)` and `GeneratedImage(data, media_type, provider_request_id)`.
- Ark providers accept an injected SDK client for tests and otherwise build `arkruntime.Ark` from `Settings`.

- [ ] **Step 1: Write failing provider contract tests**

Use a fake SDK client to assert multimodal messages, tool JSON schemas, model IDs, Base64 Data URLs, `b64_json`, PNG, size, and request IDs. Cover invalid tool JSON, missing image data, corrupt Base64, authentication, rate-limit, balance, and generic platform errors; assert sanitized exceptions never include the API key.

- [ ] **Step 2: Run tests and confirm failure**

Run: `$env:PYTHONPATH='services/api'; python -m unittest services.api.tests.test_ark_providers -v`

Expected: FAIL because provider protocols and Ark adapters do not exist.

- [ ] **Step 3: Implement official SDK adapters**

Add `arkruntime>=0.6,<1`. Map the Chat completion response into the internal `AgentCompletion` envelope and `client.images.generate(...)` into `GeneratedImage`. Convert provider failures into typed, sanitized `ProviderError(code, message, request_id, retryable)` without logging request headers or image Base64.

- [ ] **Step 4: Run provider tests**

Run: `$env:PYTHONPATH='services/api'; python -m unittest services.api.tests.test_ark_providers -v`

Expected: all tests pass without network access.

- [ ] **Step 5: Commit**

Commit: `feat: integrate ark agent and image providers`

### Task 4: Generation service and single-worker execution

**Files:**
- Create: `services/api/app/generations.py`
- Create: `services/api/tests/test_generations.py`

**Interfaces:**
- Consumes: `AgentRepository`, `MediaStore`, and `ImageProvider`.
- Produces: `GenerationService.enqueue(tool_call_id, source_asset_id, prompt, aspect_ratio, parent_generation_id=None) -> GenerationView`.
- Produces: `GenerationService.retry(generation_id, tool_call_id) -> GenerationView`.
- Produces: `GenerationWorker.start()`, `.submit(generation_id)`, and `.shutdown()` using exactly one worker.

- [ ] **Step 1: Write failing generation tests**

Assert state flow `QUEUED -> RUNNING -> COMPLETED`, durable output asset creation, failure persistence, version-chain parents, manual retry, no automatic paid retry, one concurrent provider call, and restart recovery without replay.

- [ ] **Step 2: Run tests and confirm failure**

Run: `$env:PYTHONPATH='services/api'; python -m unittest services.api.tests.test_generations -v`

Expected: FAIL because generation service and worker do not exist.

- [ ] **Step 3: Implement generation lifecycle**

Map aspect ratios to Seedream-supported sizes, use `1K` only when explicitly supplied by the acceptance path and `2K` otherwise, persist every state before side effects, save generated bytes before marking complete, and never enqueue recovered interrupted jobs.

- [ ] **Step 4: Run generation and persistence tests**

Run: `$env:PYTHONPATH='services/api'; python -m unittest services.api.tests.test_generations services.api.tests.test_persistence -v`

Expected: all tests pass.

- [ ] **Step 5: Commit**

Commit: `feat: execute persistent image jobs`

### Task 5: Controlled multi-turn Agent orchestration

**Files:**
- Create: `services/api/app/agent/__init__.py`
- Create: `services/api/app/agent/prompts.py`
- Create: `services/api/app/agent/tools.py`
- Create: `services/api/app/agent/orchestrator.py`
- Create: `services/api/tests/test_agent_orchestrator.py`

**Interfaces:**
- Consumes: `AgentProvider`, `AgentRepository`, `MediaStore`, and `GenerationService`.
- Produces: `AgentOrchestrator.submit_message(session_id, content, client_request_id, upload=None) -> AgentTurnResult`.
- Produces tool handlers named exactly `generate_product_image`, `edit_previous_image`, `create_white_background`, `retry_generation`, and `list_generation_history`.
- `AgentTurnResult` contains persisted user/assistant messages, tool calls, and zero or one new generation.

- [ ] **Step 1: Write failing orchestration tests**

Cover clarification without a tool, legal generation, white-background prompt constraints, history lookup, retry of failed work, second-turn editing of the latest successful result, duplicate `client_request_id`, unknown tools, extra fields, invalid enum values, cross-session assets, a second paid call, more than three free calls, and a provider-supplied secret/path in an error.

- [ ] **Step 2: Run tests and confirm failure**

Run: `$env:PYTHONPATH='services/api'; python -m unittest services.api.tests.test_agent_orchestrator -v`

Expected: FAIL because prompts, tools, and orchestrator do not exist.

- [ ] **Step 3: Implement the bounded tool loop**

Build a concise system prompt with capability boundaries, the active declarative Skill version placeholder, and the five function schemas. Persist the user message before calling the provider. Validate every call server-side, execute at most three free tools and one paid tool, return structured tool results to the provider once, persist the final reply and learning observations, and stop on any policy violation.

- [ ] **Step 4: Run orchestration and generation tests**

Run: `$env:PYTHONPATH='services/api'; python -m unittest services.api.tests.test_agent_orchestrator services.api.tests.test_generations -v`

Expected: all tests pass with fake providers and no network calls.

- [ ] **Step 5: Commit**

Commit: `feat: add multi-turn image agent orchestration`

### Task 6: Agent, generation, and media HTTP API

**Files:**
- Create: `services/api/app/routes/__init__.py`
- Create: `services/api/app/routes/agent.py`
- Create: `services/api/app/routes/generations.py`
- Create: `services/api/app/routes/media.py`
- Create: `services/api/tests/test_agent_api.py`
- Modify: `services/api/app/main.py`

**Interfaces:**
- Produces the capability, session, message, generation, and media endpoints defined in the spec.
- App factory accepts optional `settings`, `agent_provider`, and `image_provider` overrides for tests.

- [ ] **Step 1: Write failing API tests**

Assert capability state without leaking secrets, session creation/list/detail, multipart message submission returning persisted messages and a job, duplicate request idempotency, polling, history filtering, registered media download, CORS allowlist, invalid uploads, and `503` when Ark is unconfigured.

- [ ] **Step 2: Run tests and confirm failure**

Run: `$env:PYTHONPATH='services/api'; python -m unittest services.api.tests.test_agent_api -v`

Expected: FAIL because routers and dependency wiring do not exist.

- [ ] **Step 3: Implement routers and application lifespan**

Wire database initialization/recovery and worker start/stop through FastAPI lifespan. Add only localhost/127.0.0.1:3000 to CORS. Stream media with verified media types and safe download names. Preserve existing `/health` and legacy domain endpoints until the frontend migration is complete.

- [ ] **Step 4: Run the complete backend suite**

Run: `$env:PYTHONPATH='services/api'; python -m unittest discover -s services/api/tests -v`

Expected: all backend tests pass.

- [ ] **Step 5: Commit**

Commit: `feat: expose image agent api`

### Task 7: Shared frontend contracts and API client

**Files:**
- Modify: `packages/contracts/src/index.ts`
- Create: `apps/web/lib/agent-api.ts`
- Create: `apps/web/tests/agent-api.test.ts`

**Interfaces:**
- Produces TypeScript types matching all Agent API views and status enums.
- Produces `createSession`, `listSessions`, `loadSession`, `sendMessage`, `loadGeneration`, and `agentMediaUrl`.

- [ ] **Step 1: Write failing API client tests**

Assert multipart field names, opaque client request UUIDs, response validation, error messages, polling status parsing, and that no key/model credential is sent by the browser.

- [ ] **Step 2: Run tests and confirm failure**

Run: `pnpm --filter @creation-engine/web test -- agent-api.test.ts`

Expected: FAIL because contracts and client do not exist.

- [ ] **Step 3: Implement contracts and client**

Use `NEXT_PUBLIC_API_BASE_URL` only for the local API origin; never expose Ark configuration. Validate unknown JSON before returning typed data and convert API errors into user-facing Chinese messages.

- [ ] **Step 4: Run frontend unit tests and typecheck**

Run: `pnpm --filter @creation-engine/web test -- agent-api.test.ts; pnpm typecheck`

Expected: tests and typecheck pass.

- [ ] **Step 5: Commit**

Commit: `feat: add image agent web client`

### Task 8: Conversational image Agent workspace

**Files:**
- Create: `apps/web/components/agent/AgentWorkspace.tsx`
- Create: `apps/web/components/agent/ConversationSidebar.tsx`
- Create: `apps/web/components/agent/MessageList.tsx`
- Create: `apps/web/components/agent/AgentComposer.tsx`
- Create: `apps/web/components/agent/GenerationCard.tsx`
- Create: `apps/web/tests/agent-workspace.test.tsx`
- Modify: `apps/web/app/page.tsx`
- Modify: `apps/web/app/globals.css`

**Interfaces:**
- Consumes Task 7 client and contract types.
- Produces the primary new-session, conversation, attachment, send, polling, retry-through-chat, download, and editor-link workflow.

- [ ] **Step 1: Write failing workspace tests**

Cover new/switch session, image preview/removal, 30MB client validation, send/idempotency, clarification response, queued/running/completed/failed cards, polling stop conditions, “继续修改” prefill, retry as a user message, download, refresh restoration, and disabled send when capability is unconfigured.

- [ ] **Step 2: Run tests and confirm failure**

Run: `pnpm --filter @creation-engine/web test -- agent-workspace.test.tsx`

Expected: FAIL because Agent components do not exist.

- [ ] **Step 3: Implement the Agent-first homepage**

Replace the demo dashboard as the primary page. Keep legacy workflow components in source temporarily, but do not render fake tasks or sample reviews in the default route. Use a two-second condition-based poll only while visible jobs are queued/running and cancel timers on unmount or session change.

- [ ] **Step 4: Run component tests, accessibility assertions, and typecheck**

Run: `pnpm --filter @creation-engine/web test -- agent-workspace.test.tsx; pnpm typecheck`

Expected: all tests and typecheck pass.

- [ ] **Step 5: Commit**

Commit: `feat: build conversational image agent ui`

### Task 9: Generated-result editor integration

**Files:**
- Modify: `packages/contracts/src/index.ts`
- Modify: `apps/web/lib/editor-data.ts`
- Modify: `apps/web/app/editor/[id]/page.tsx`
- Modify: `apps/web/components/editor/EditorWorkspace.tsx`
- Modify: `apps/web/tests/editor.test.tsx`

**Interfaces:**
- Consumes generation IDs and media URLs from Tasks 6-8.
- Produces an editor document whose image layer uses the selected generated asset instead of `/samples/lingerie.png`.

- [ ] **Step 1: Extend editor tests and verify failure**

Add tests asserting a generation-backed document renders its result URL, export uses that URL with `crossOrigin="anonymous"`, generated results survive version save, and an unknown generation renders a recoverable error rather than the sample image.

- [ ] **Step 2: Run the focused editor tests**

Run: `pnpm --filter @creation-engine/web test -- editor.test.tsx`

Expected: FAIL because editor layers do not carry asset URLs.

- [ ] **Step 3: Implement generation-backed editor documents**

Add an optional `sourceUrl` to image layers, load the generation server-side, populate the editor document from the result asset, remove hard-coded export/render image paths, and keep local version editing for this slice.

- [ ] **Step 4: Run editor and full frontend tests**

Run: `pnpm --filter @creation-engine/web test`

Expected: all frontend tests pass.

- [ ] **Step 5: Commit**

Commit: `feat: edit real agent generations`

### Task 10: Long-term memory, Skill versions, evaluation, and approval policy

**Files:**
- Create: `services/api/app/learning/__init__.py`
- Create: `services/api/app/learning/service.py`
- Create: `services/api/app/learning/evaluator.py`
- Create: `services/api/app/learning/policy.py`
- Create: `services/api/app/learning/default_skill.json`
- Create: `services/api/tests/test_learning.py`
- Modify: `services/api/app/database.py`
- Modify: `services/api/app/repositories.py`
- Modify: `services/api/app/agent/orchestrator.py`

**Interfaces:**
- Produces: `LearningService.process_turn(turn_result)`, `.list_memories()`, `.update_memory(...)`, `.delete_memory(...)`, `.propose_skill(...)`, `.approve(...)`, `.reject(...)`, and `.rollback(...)`.
- Produces: `SkillEvaluator.evaluate(candidate, baseline, dataset) -> EvaluationResult`.
- Produces: `EvolutionPolicy.decide(proposal, evaluation) -> AUTO_CANARY | PENDING_APPROVAL | REJECTED`.
- Consumes structured learning observations from the existing Agent completion; creates no extra model call by default.

- [ ] **Step 1: Write failing learning and policy tests**

Assert explicit memory write/edit/disable/delete, observed signals not overriding explicit memory, draft-only reflection, immutable audit append, one active version, allowed low-risk fields, required approval for model/tool/code/external-data/cost changes, forbidden policy/budget/allowlist/audit changes, deterministic evaluation, canary promotion, and rollback on metric regression.

- [ ] **Step 2: Run tests and confirm failure**

Run: `$env:PYTHONPATH='services/api'; python -m unittest services.api.tests.test_learning -v`

Expected: FAIL because learning modules and tables do not exist.

- [ ] **Step 3: Implement declarative evolution**

Add `memory_items`, `skill_versions`, `improvement_proposals`, `evaluation_runs`, and append-only `audit_events`. Seed one `ACTIVE` default Skill. Limit automatically activatable diffs to the exact declarative keys `prompt_overlays`, `default_aspect_ratio`, and `route_defaults`; all other fields are rejected or require approval. Use fixed invariants plus historical task metrics without network calls.

- [ ] **Step 4: Inject active Skill and process observations**

Load the active Skill into each Agent system prompt, attach its version to messages/jobs, and call `LearningService.process_turn` after the final Agent response. Ensure learning failures never corrupt or roll back the user’s completed generation.

- [ ] **Step 5: Run learning, orchestration, and full backend tests**

Run: `$env:PYTHONPATH='services/api'; python -m unittest services.api.tests.test_learning services.api.tests.test_agent_orchestrator -v; python -m unittest discover -s services/api/tests -v`

Expected: all tests pass and no test contacts Ark.

- [ ] **Step 6: Commit**

Commit: `feat: add approval-gated agent evolution`

### Task 11: Learning API and Learning Center

**Files:**
- Create: `services/api/app/routes/learning.py`
- Create: `services/api/tests/test_learning_api.py`
- Create: `apps/web/components/learning/LearningCenter.tsx`
- Create: `apps/web/lib/learning-api.ts`
- Create: `apps/web/tests/learning-center.test.tsx`
- Create: `apps/web/app/learning/page.tsx`
- Modify: `apps/web/app/globals.css`
- Modify: `apps/web/components/agent/ConversationSidebar.tsx`

**Interfaces:**
- Produces the memory, proposal approval/rejection, Skill version, audit, and rollback endpoints in the spec.
- Produces `/learning` UI with memory controls, diffs, evaluation metrics, approval actions, version history, and rollback.

- [ ] **Step 1: Write failing backend Learning API tests**

Assert read/update/delete memory, list proposals, approve/reject high-risk updates, rollback, audit creation, and absence of any endpoint that mutates approval policy, hard budgets, allowlists, or audit events.

- [ ] **Step 2: Write failing frontend Learning Center tests**

Assert memory controls, proposal evidence/diff/cost/risk display, approve/reject confirmation, version badges, audit visibility, and rollback confirmation.

- [ ] **Step 3: Run focused tests and confirm failure**

Run: `$env:PYTHONPATH='services/api'; python -m unittest services.api.tests.test_learning_api -v; pnpm --filter @creation-engine/web test -- learning-center.test.tsx`

Expected: FAIL because the API and UI do not exist.

- [ ] **Step 4: Implement Learning API and UI**

Keep approval actions user-only at the HTTP layer; never register them as Agent tools. Show exact old/new declarative JSON diffs and a clear statement when a proposal changes cost or permissions.

- [ ] **Step 5: Run focused and full test suites**

Run: `$env:PYTHONPATH='services/api'; python -m unittest discover -s services/api/tests -v; pnpm --filter @creation-engine/web test; pnpm typecheck`

Expected: all tests and typecheck pass.

- [ ] **Step 6: Commit**

Commit: `feat: expose agent learning controls`

### Task 12: Configuration, launcher, documentation, and fake end-to-end regression

**Files:**
- Modify: `.env.example`
- Modify: `README.md`
- Modify: `scripts/Start-CreationEngine.ps1`
- Modify: `scripts/Test-LauncherLifecycle.ps1`
- Create: `scripts/Test-AgentWorkflow.ps1`
- Create: `scripts/Test-ArkAgentAcceptance.ps1`

**Interfaces:**
- Launcher passes user-level `ARK_API_KEY`, `ARK_AGENT_MODEL`, `ARK_IMAGE_MODEL`, and data directory settings only to the backend process; it never writes or echoes values.
- `Test-AgentWorkflow.ps1` exercises a fake-provider two-turn generation/edit flow with persistence.
- `Test-ArkAgentAcceptance.ps1 -AllowPaidCall` performs the single authorized real acceptance flow and refuses to run without the switch.

- [ ] **Step 1: Write launcher/config tests that initially fail**

Extend launcher verification to assert capability configuration is visible as booleans/model IDs only, `.data` survives normal stop/start, secrets do not appear in state/logs, and the real acceptance script requires `-AllowPaidCall`.

- [ ] **Step 2: Implement environment propagation and documentation**

Document the five-step Agent workflow, model variables, local data/backup location, cost behavior, approval boundary, Learning Center, and the difference between fake regression and paid acceptance. Do not document raw key values.

- [ ] **Step 3: Implement fake end-to-end workflow script**

Start a dedicated test API subprocess with `CREATION_ENGINE_TEST_MODE=1`, create a session, upload the sample product image, submit a generation request, wait for completion, submit a follow-up edit, verify version linkage, restart the test API, and verify the conversation/history remain. The normal desktop launcher never sets this variable.

- [ ] **Step 4: Run all non-paid verification**

Run:

`& .\scripts\Test-AgentWorkflow.ps1`

`& .\scripts\Test-LauncherLifecycle.ps1 -DesktopEnvironment`

`$env:PYTHONPATH='services/api'; python -m unittest discover -s services/api/tests -v`

`pnpm test; pnpm lint; pnpm typecheck; pnpm build`

Expected: every command exits 0; no Ark request occurs; no secret appears in tracked or runtime files.

- [ ] **Step 5: Commit**

Commit: `docs: finish image agent local workflow`

### Task 13: Authorized real Ark acceptance and handoff

**Files:**
- Modify only if a verified integration defect is found: provider/config/acceptance files owned by Tasks 3 and 12.

**Interfaces:**
- Consumes the user-level `ARK_API_KEY` already configured on this machine.
- Produces one persisted real conversation and one `1K` generated PNG under `.data/`, plus a redacted acceptance summary.

- [ ] **Step 1: Verify readiness without a paid call**

Run capability checks that report only key presence, Agent model, image model, data directory writability, and API endpoint reachability. Do not print the key.

- [ ] **Step 2: Run the explicitly authorized paid acceptance once**

Run: `& .\scripts\Test-ArkAgentAcceptance.ps1 -AllowPaidCall`

Expected: one natural-language user message causes a real `generate_product_image` tool call; one Seedream `1K` PNG is saved; refresh/reload preserves it; download and editor routes work. The script records request IDs, task ID, duration, and result path, never credentials.

- [ ] **Step 3: If the call fails, classify before changing code**

Distinguish implementation defects from external account/model permission, balance, quota, safety, or connectivity errors. Fix only verified implementation defects; never retry a paid image call automatically.

- [ ] **Step 4: Run final full verification after any defect fix**

Run all commands from Task 12 Step 4, then `git diff --check` and `git status --porcelain -uall`.

Expected: all non-paid verification passes and the worktree contains only intentional committed changes; the real generation remains in ignored `.data/`.

- [ ] **Step 5: Commit any verified defect fix separately**

Commit only if needed: `fix: complete ark image agent acceptance`

