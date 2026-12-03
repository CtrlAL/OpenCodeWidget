# Aurora Compact Subagent Navigation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship a polished PySide6 Aurora widget that monitors root and child OpenCode sessions and switches an existing TUI to an exact child through a targeted plugin RPC bridge.

**Architecture:** Preserve the tested REST/SSE state reducer in `widget.py`, replace only its Tk presentation with persistent Qt widgets, and add a separately tested OpenCode plugin package. The Python client discovers registered TUIs through authenticated plugin RPC and requests an acknowledged route change before focusing the existing terminal.

**Tech Stack:** Python 3.10+, PySide6/QtSvg, Python unittest, TypeScript, `@opencode/plugin` 2.4.2 API, Node test runner, Win32 ctypes.

---

### Task 1: Targeted OpenCode plugin RPC

**Files:**
- Create: `plugin/package.json`
- Create: `plugin/src/rpc.ts`
- Create: `plugin/src/registry.ts`
- Create: `plugin/src/index.ts`
- Create: `plugin/src/tui.ts`
- Create: `plugin/test/registry.test.ts`
- Create: `plugin/test/rpc-contract.test.ts`

- [ ] Write failing Node tests for registration, heartbeat expiry, unique-target
  event filtering, location mismatch, acknowledged selection, and timeout.
- [ ] Run `npm test --prefix plugin`; verify failures are caused by missing
  registry/RPC modules.
- [ ] Define RPC JSON schemas with `additionalProperties: false` for
  `registerTui`, `heartbeat`, `listTuis`, `selectSession`, and `ackSelection`.
- [ ] Implement an in-memory registry with an injected clock and 10-second TTL.
- [ ] Implement the server plugin using `ctx.rpc.register`.
- [ ] Implement the TUI plugin using `context.client.rpc`, a targeted event
  subscription, `context.ui.router.navigate`, and acknowledgement.
- [ ] Run `npm test --prefix plugin`; expect all plugin tests to pass.

The RPC contract must expose only routing metadata:

```ts
type TuiRegistration = {
  tuiInstanceID: string
  pid: number
  directory: string
  currentSessionID?: string
}

type SelectSessionInput = {
  targetTuiID: string
  sessionID: string
  requestID: string
}
```

### Task 2: Aurora SVG assets and Qt presentation primitives

**Files:**
- Create: `assets/icons/logo-flow.svg`
- Create: `assets/icons/volume-2.svg`
- Create: `assets/icons/volume-x.svg`
- Create: `assets/icons/x.svg`
- Create: `assets/icons/check.svg`
- Create: `assets/icons/triangle-alert.svg`
- Create: `assets/icons/terminal.svg`
- Create: `tests/test_qt_ui.py`
- Modify: `widget.py`

- [ ] Write failing offscreen Qt tests for SVG validity, status visual mapping,
  28 px indicator sizing, 52 px cards, and card reuse by session key.
- [ ] Run with `QT_QPA_PLATFORM=offscreen`; verify RED.
- [ ] Add currentColor-compatible 24×24 SVG assets with consistent
  `stroke-width="1.75"`.
- [ ] Implement `SvgIcon`, `StatusRing`, `SessionCard`, and `AuroraWindow`.
- [ ] Use `QVariantAnimation` for the 1.1-second orbit and 1.8-second opacity
  pulse; call `update()` only on the indicator.
- [ ] Reconcile persistent cards without recreating retained keys.
- [ ] Run Python tests; expect GREEN.

### Task 3: Python RPC client and exact child selection

**Files:**
- Modify: `widget.py`
- Modify: `tests/test_widget.py`

- [ ] Write failing tests for RPC Basic Auth requests, TUI matching precedence,
  ambiguous target rejection, successful acknowledged selection, and plugin
  unavailable fallback.
- [ ] Add `OpenCodeClient.rpc(rpc_id, method, input)` targeting
  `/api/rpc/{rpcID}/{method}` with `{ "input": input }`.
- [ ] Add a privacy-safe `TuiRegistrySnapshot`.
- [ ] Match by location first, current/root session second, and unique candidate
  last; never pick randomly.
- [ ] On child click, await successful RPC, then focus the terminal process whose
  PID was reported by that TUI.
- [ ] Preserve terminal-only fallback when the plugin is absent, while clearly
  reporting that exact navigation did not occur.
- [ ] Run all Python tests; expect GREEN.

### Task 4: Installation and documentation

**Files:**
- Create: `requirements.txt`
- Create: `Install-Widget.ps1`
- Modify: `start_widget.bat`
- Modify: `README.md`
- Create: `tests/test_install_script.py`

- [ ] Write failing tests that inspect installer behavior: private venv, file
  copy list, config backup, plugin merge without replacement, and service
  restart.
- [ ] Implement an idempotent installer and pinned-compatible
  `PySide6>=6.8,<7`.
- [ ] Point `start_widget.bat` only at
  `%USERPROFILE%\.config\opencode\widget\.venv\Scripts\pythonw.exe`.
- [ ] Document one-time TUI restart, diagnostics, uninstall, and exact-switch
  fallback.
- [ ] Run Python and plugin suites.

### Task 5: Live integration and GPT review

**Files:**
- Create: `scripts/verify_live.py`
- Create: `docs/verification/live-2.4.2.md`

- [ ] Install into `~/.config/opencode/widget`.
- [ ] Verify `/api/info` reports OpenCode 2.4.2 and the plugin RPC responds.
- [ ] Restart an existing TUI once so its plugin half registers.
- [ ] Create or identify a real active child session.
- [ ] Record the TUI instance, child ID, RPC acknowledgement, unchanged terminal
  PID, and changed current route without recording conversation content.
- [ ] Run:

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
python -m unittest discover -s tests -v
npm test --prefix plugin
python -m py_compile widget.py
python scripts/verify_live.py
git diff --check
```

- [ ] Ask a GPT reviewer to inspect the complete diff and verification evidence.
- [ ] Address every blocking review item and rerun the full verification.
