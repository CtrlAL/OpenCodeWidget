# Verification against OpenCode 2.4.2/2.4.3 (2026-11-30)

## Completed evidence

- `widget.py --probe` discovers the running authenticated service. Before the
  service restart it reported 2.4.2; the installed-runtime probe after restart
  reported 2.4.3.
- Python suite with headless Qt: 57 tests, all passing.
- Plugin suite: `npm test --prefix plugin`: 23 tests, all passing.
- `python -m py_compile widget.py` and `git diff --check`: clean.
- Plugin dependency installed as `@opencode/plugin` 2.4.2; its exports
  (`@opencode/plugin/tui`, `@opencode/plugin/rpc`) and the v2.4.2 docs confirm
  the API shape used by the plugin halves.
- Installed runtime at `%USERPROFILE%\.config\opencode\widget` has its own venv
  with PySide6 6.12.0; `--probe` and privacy-safe `--dump-state` work from it.
- The local plugin path was added to OpenCode's `plugins` array and a
  timestamped config backup was kept.
- Strict review found that server-location validation was wrong for shared
  services. Fixed: validation now uses the requested session's own location;
  the emitted `select` event carries the target TUI's registered directory and
  the TUI filters on that. A regression test covers service location not equal
  to TUI directory.
- Python RPC error parsing now accepts OpenCode's tagged top-level
  `RpcError`/`RpcInternalError` shape as well as nested errors, and
  `select_session` requires explicit `acknowledged: true`.

## Blocked evidence

Live TUI route verification is still **not complete**. The isolated service on
port 28999 and the HTTP probe were cancelled by repeated harness server
restarts before a response was recorded. The main OpenCode service and the
user's existing TUI were deliberately not restarted, to avoid interrupting the
active session. GPT final review was attempted twice and both attempts failed
with `ChatGPT usage limit reached`; an independent Big Pickle review was used
instead.

## Required next action (stable shell)

1. Run `opencode service restart`, then restart one TUI once.
2. `POST /api/rpc/aurora-navigation/listTuis` and confirm one registration.
3. Identify an active child session with a `parentID`.
4. Call `selectSession` with that child ID and the registered `tuiInstanceID`.
5. Call `listTuis` again and confirm `currentSessionID` is exactly that child
   while the TUI PID is unchanged.

Capture only routing metadata; no prompts, tool output, or full paths.
