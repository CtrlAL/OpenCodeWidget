# Aurora Compact and Exact Subagent Navigation Design

## Goal

Replace the prototype Tk UI with the approved Aurora Compact PySide6 design,
show active child/subagent sessions as a hierarchy, and let a click navigate the
already-running OpenCode TUI to the exact child session without starting a new
terminal.

## Runtime architecture

The solution has three cooperating processes:

1. `widget.py` is a PySide6 desktop client. It discovers OpenCode servers,
   consumes privacy-reduced REST/SSE state, renders session trees, and calls the
   widget plugin RPC.
2. `plugin/src/index.ts` is the server half of an OpenCode plugin. It tracks
   live TUI registrations and brokers targeted navigation requests.
3. `plugin/src/tui.ts` is the TUI half. It registers a unique TUI instance,
   subscribes to targeted selection events, calls
   `context.ui.router.navigate({ type: "session", sessionID })`, and
   acknowledges the completed route change.

The plugin is required for exact switching. If it is unavailable, the widget
may focus the parent terminal but must not claim that it selected the child
session.

## TUI identity and navigation protocol

Each TUI generates a persistent random `tuiInstanceID` in TUI-local plugin
storage. It reports:

- `tuiInstanceID`
- TUI process PID
- current location directory
- current session ID, when the route is a session
- heartbeat timestamp

The server plugin keeps only this in-memory routing metadata and expires a TUI
after 10 seconds without a heartbeat.

RPC `selectSession` accepts:

```json
{
  "targetTuiID": "tui_...",
  "sessionID": "ses_...",
  "requestID": "req_..."
}
```

The server validates that the target is live and that the requested session is
in the target TUI's location. It emits a targeted `select` event. Every TUI
receives plugin events, but only the matching `targetTuiID` acts. The TUI calls
`router.navigate`, verifies `router.current()`, and sends `ackSelection`.
`selectSession` returns success only after that acknowledgement or returns a
typed timeout/target/session error.

## Session tree

The widget bootstraps with `/api/session/active`, fetches each active session,
and recursively fetches `parentID`. It renders:

```text
Root project session
├─ child agent · current tool · elapsed
└─ child agent · permission required · elapsed
```

Children remain visible for two minutes after becoming idle. Clicking a child
selects the TUI registered for its root/location. If exactly one matching TUI
exists it is chosen automatically. If several exist, the widget uses the TUI
whose reported current/root session matches; unresolved ambiguity is shown to
the user and no random TUI is changed.

## Aurora Compact UI

- PySide6 with a 390 px frameless, topmost window.
- 52 px persistent cards with 28 px custom-painted status rings.
- Acrylic backdrop on supported Windows builds; opaque Aurora fallback.
- Restrained violet and teal glow layers over `#13131A`.
- Lucide-derived inline SVG assets rendered by `QSvgRenderer`.
- Busy ring: linear 1.1 second orbit plus 1.8 second `InOutSine` opacity pulse.
- Idle, permission, and error indicators include SVG glyphs so state never
  depends on color alone.
- Qt animations repaint only the indicator. Session cards are reconciled by
  `(server URL, session ID)` and are not rebuilt on animation frames.
- Drag threshold remains greater than 4 px; a short click navigates.

## Privacy and security

- Basic-auth credentials stay in memory and are never logged.
- SSE is reduced immediately to IDs, status, tool name, and timestamps.
- Prompts, responses, tool input/output, permission resources, environment
  variables, and full paths never enter diagnostic output.
- RPC accepts loopback requests through OpenCode's authenticated API only.
- The server validates location before emitting navigation.
- The plugin stores no conversation content.

## Installation

`Install-Widget.ps1`:

1. copies runtime files to `~/.config/opencode/widget`;
2. creates a private `.venv`;
3. installs pinned-compatible PySide6;
4. copies the plugin package to `~/.config/opencode/widget/plugin`;
5. adds that local package path to OpenCode's plugin configuration without
   removing existing entries;
6. keeps timestamped backups of modified configuration;
7. restarts the OpenCode service and tells the user that existing TUI clients
   must be restarted once to load the TUI plugin.

`start_widget.bat` uses the private venv's `pythonw.exe`.

## Verification

- Python unit tests cover event reduction, tree grouping, TUI selection,
  navigation RPC errors, and persistent-card reconciliation.
- Qt tests run headlessly with `QT_QPA_PLATFORM=offscreen`.
- Node tests cover schema rejection, TUI expiry, target filtering, location
  validation, acknowledgement, and timeout.
- Live verification uses OpenCode 2.4.2, confirms plugin registration, starts a
  real child session, invokes `selectSession`, and verifies the existing TUI's
  reported current route changed to that exact child ID.
- A GPT reviewer checks requirements, privacy, tests, and live evidence before
  completion.
