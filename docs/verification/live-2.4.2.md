# Verification against OpenCode 2.4.2/2.4.3 (2026-11-30)

## Completed evidence

- `widget.py --probe` discovers the running authenticated service. Before the
  service restart it reported 2.4.2; after the restart it reported 2.4.3.
- Python suite with headless Qt: 65 tests, all passing.
- Plugin suite: `npm test --prefix plugin`: 23 tests, all passing.
- `python -m py_compile widget.py` and `git diff --check`: clean.
- GPT review was unavailable due exhausted account quota; the user explicitly
  approved substituting Big Pickle. Final Big Pickle review: PASS, no blocking
  issues after the JSONC and threading fixes.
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
- A repeat-install defect left a stale top-level plugin and created a nested
  `plugin\plugin`. Fixed by removing each runtime directory before copying it;
  a TDD test asserts no nesting and no stale files. After reinstall, the
  installed `rpc.ts` contains `sessionDirectory`, not `locationDirectory`, and
  no nested plugin directory exists.
- Automatic plugin registration now skips `.jsonc` configs instead of stripping
  comments or failing to parse them; the user gets a manual-registration
  message and the config bytes are unchanged. Plain JSON merging remains
  idempotent with backups.
- Navigation now captures an immutable UI-thread snapshot, uses UUID4 request
  IDs, and performs process/window enumeration in the worker thread. The Qt
  thread only activates the resolved HWND and shows the transient message.

## Live exact-navigation evidence

With explicit user permission, the service was restarted once and a second TUI
was opened in the same project (the active TUI was left running). Only routing
metadata was read; no prompts, responses, tool payloads, full paths, secrets, or
environment values were captured.

1. `listTuis` returned two registrations. The verification TUI had PID 26588
   and a current session ending in `6yWSGU2U`.
2. A completed child session ending in `GXcpxidF` with a matching session
   directory was selected from `/api/session`.
3. `selectSession` returned `acknowledged: true`. `listTuis` then showed the
   same PID 26588 with `currentSessionID` exactly equal to that child, and the
   route verification succeeded.
4. `selectSession` was called again to restore the original session. It
   returned `acknowledged: true`, route verification succeeded, and the final
   `listTuis` showed PID 26588 back at the original session ending in
   `6yWSGU2U`. The pre-existing TUI also remained at that session.

This confirms exact child-session navigation in an already running TUI, with
acknowledgement and unchanged terminal PID.

After the threading/installer fixes, the runtime was reinstalled and the same
check was repeated from the installed venv: the selected child was acknowledged,
the route was exact, the TUI PID stayed 26588, and the original session was
restored with `session_exact: true`. Only routing metadata was recorded.
