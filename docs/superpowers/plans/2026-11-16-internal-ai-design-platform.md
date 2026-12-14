# Internal AI Design Platform Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a runnable first production slice of the internal AI commercial design platform with a polished dashboard, editor, skill registry, task workflow, review flow, and provider-routing contracts.

**Architecture:** A pnpm monorepo contains a Next.js web app, a FastAPI domain/API service, and shared JSON contracts. The first slice uses an in-memory repository behind explicit interfaces so it runs locally without infrastructure, while preserving boundaries for PostgreSQL, Temporal, object storage, WeCom, and cloud providers.

**Tech Stack:** Next.js, React, TypeScript, Vitest, Testing Library, FastAPI, Pydantic, unittest, Fabric.js-compatible scene documents.

**Spec:** `docs/superpowers/specs/2026-11-16-internal-ai-design-platform-design.md`

## Global Constraints

- All visible interface copy is Chinese and all UI controls are code-native.
- Video artifacts require provider provenance and may never be represented by a static-image animation fallback.
- Provider credentials remain server-side and are never committed.
- The UI must match the two concept images and remain usable at 1440px and 390px widths.

## Review Focus

- An invalid task transition must be rejected without changing state.
- A retryable primary-provider failure must select the configured fallback exactly once.
- A duplicate provider callback must not create a duplicate artifact.
- A creator must not approve their own work unless they also hold the reviewer role.
- A video artifact without cloud-provider provenance must be rejected.

---

### Task 1: Domain contracts and workflow

**Files:** `services/api/app/domain.py`, `services/api/tests/test_domain.py`, `packages/contracts/src/index.ts`

- [ ] Write failing tests for skill manifests, task transitions, provider fallback, callback idempotency, review authorization, and video provenance.
- [ ] Run tests and confirm missing-domain failures.
- [ ] Implement the minimal domain model and in-memory service.
- [ ] Run the Python suite and commit.

### Task 2: API surface and seed data

**Files:** `services/api/app/main.py`, `services/api/app/seed.py`, `services/api/tests/test_api.py`

- [ ] Write failing API tests for skills, dashboard, task creation, transition, review, and design version endpoints.
- [ ] Implement the FastAPI routes and 12 versioned seed Skills.
- [ ] Run the Python suite and commit.

### Task 3: Frontend application shell and dashboard

**Files:** `apps/web/app/page.tsx`, `apps/web/components/dashboard/*`, `apps/web/tests/dashboard.test.tsx`

- [ ] Write failing interaction tests for navigation, skill selection, task creation, filtering, and review actions.
- [ ] Implement the responsive shell and dashboard matching the concept.
- [ ] Run frontend tests and commit.

### Task 4: Lightweight editor and review flow

**Files:** `apps/web/app/editor/[id]/page.tsx`, `apps/web/components/editor/*`, `apps/web/tests/editor.test.tsx`

- [ ] Write failing tests for layer selection, visibility, lock, property editing, version saving, review submission, and export.
- [ ] Implement the responsive editor matching the concept and persist local versions.
- [ ] Run frontend tests and commit.

### Task 5: Integration, documentation, and visual verification

**Files:** `README.md`, `docker-compose.yml`, `work/qa/fidelity-ledger.md`

- [ ] Wire the web data client to the API with a deterministic local fallback.
- [ ] Add setup documentation and production adapter boundaries.
- [ ] Run Python tests, frontend tests, lint, typecheck, and production build.
- [ ] Verify desktop and mobile core flows in the browser and compare screenshots to both concepts.
- [ ] Commit the verified implementation.

