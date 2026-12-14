# Desktop Shortcuts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Provide Windows desktop shortcuts that start the complete local platform, open it in a browser, and safely stop only the processes started for this project.

**Architecture:** Versioned PowerShell scripts own process lifecycle and persist runtime state under `.runtime`. A separate installer creates two Windows `.lnk` files whose targets remain the project scripts; the application code and deployment configuration remain unchanged.

**Tech Stack:** Windows PowerShell 5.1+, WScript.Shell COM shortcuts, FastAPI/Uvicorn, pnpm/Next.js

**Spec:** `docs/superpowers/specs/2026-11-16-desktop-shortcuts-design.md`

## Global Constraints

- Service windows remain hidden and the successful start opens `http://localhost:3000`.
- Runtime state and logs live only under `.runtime`, which Git ignores.
- Stop behavior terminates only process IDs recorded by this project's launcher.
- Repeated starts reuse healthy services instead of spawning duplicates.
- No credentials are written to shortcut arguments, runtime state, or logs.

## Review Focus

- An already-running platform must not receive duplicate API or web processes.
- A stale or corrupt runtime-state file must be replaced safely without killing unrelated processes.
- A failed dependency or startup must produce a readable log/error and avoid opening a broken page.
- Stop must remove runtime state and terminate both recorded process trees.
- Shortcut paths containing spaces or Chinese characters must remain correctly quoted.

---

### Task 1: Hidden application lifecycle

**Files:**
- Create: `scripts/Start-CreationEngine.ps1`
- Create: `scripts/Stop-CreationEngine.ps1`
- Modify: `.gitignore`

**Interfaces:**
- Consumes: existing `pnpm --filter @creation-engine/web dev` and `python -m uvicorn app.main:app --app-dir services/api` commands.
- Produces: `Start-CreationEngine.ps1 -NoBrowser -TimeoutSeconds <int>` and `Stop-CreationEngine.ps1`; `.runtime/processes.json` containing `apiPid` and `webPid`.

- [ ] **Step 1: Add a failing launcher verification**

Parse both planned scripts with PowerShell's AST parser and assert zero syntax errors; after launch with `-NoBrowser`, assert `/health` and `/` return success and `.runtime/processes.json` contains two positive PIDs; after stop, assert the state file is absent.

- [ ] **Step 2: Run verification and confirm the scripts are missing**

Run the PowerShell verification commands from the repository root. Expected: FAIL because the lifecycle scripts do not exist.

- [ ] **Step 3: Implement the start script**

Resolve the repository from `$PSScriptRoot`, validate `python` and `pnpm.cmd`, reuse healthy endpoints, replace stale state, start Uvicorn and Next.js with `Start-Process -WindowStyle Hidden`, redirect logs under `.runtime`, poll both endpoints until `TimeoutSeconds`, persist PIDs, and open the browser unless `-NoBrowser` is set.

- [ ] **Step 4: Implement the stop script**

Read `.runtime/processes.json`, validate each PID is a positive integer, terminate each recorded process tree with `taskkill /PID <pid> /T /F`, tolerate already-exited processes, and remove only the state file.

- [ ] **Step 5: Run lifecycle verification**

Expected: scripts parse, both endpoints become healthy, two PIDs are recorded, stop removes the state file, and no launcher-started services remain.

- [ ] **Step 6: Commit**

Commit the lifecycle scripts and `.gitignore` change with message `feat: add one-click app lifecycle`.

### Task 2: Desktop shortcut installation

**Files:**
- Create: `scripts/Install-DesktopShortcuts.ps1`
- Modify: `README.md`

**Interfaces:**
- Consumes: lifecycle entry points from Task 1.
- Produces: desktop shortcuts `造物引擎.lnk` and `停止造物引擎.lnk`.

- [ ] **Step 1: Add a failing shortcut verification**

Assert the installer script parses, then run it and load both shortcuts with `WScript.Shell`; verify their target is `powershell.exe`, arguments contain the corresponding absolute script path with quotes, and working directory equals the repository root.

- [ ] **Step 2: Run verification and confirm the installer is missing**

Expected: FAIL because `scripts/Install-DesktopShortcuts.ps1` does not exist.

- [ ] **Step 3: Implement shortcut creation**

Use `[Environment]::GetFolderPath('Desktop')`, create both `.lnk` files through `WScript.Shell`, set quoted `-NoProfile -ExecutionPolicy Bypass -File` arguments, project working directory, and clear Chinese descriptions.

- [ ] **Step 4: Document the one-click workflow**

Put desktop launch/stop instructions before command-line instructions in `README.md`, and state that moving the project requires reinstalling shortcuts.

- [ ] **Step 5: Run shortcut and regression verification**

Expected: both shortcuts resolve correctly; launching the start shortcut reaches the web app; launching stop closes it; frontend 17 tests and backend 13 tests remain green.

- [ ] **Step 6: Commit**

Commit installer and documentation with message `feat: install desktop launch shortcuts`.

