# Flicker-Free Status Indicator Design

## Goal

Remove visible UI flicker and make active OpenCode work immediately recognizable
without adding external image or UI dependencies.

## Root cause

`WidgetApp._tick()` currently forces `_render()` every 250 milliseconds.
`_render()` destroys every child of `rows_frame` and reconstructs all labels and
frames. The operating system therefore repeatedly erases and repaints the whole
widget, producing the reported flicker.

## Design

Each session receives one persistent `SessionCard`. Cards are created only when a
session appears, moved only when ordering changes, and destroyed only when the
session leaves the visible set. Normal ticks update existing widget properties in
place.

The status indicator becomes a small `Canvas`:

- `busy`: a thin green arc rotates around a subdued circular track;
- `idle`: a blue-gray ring with a check mark;
- `permission` or `retry`: an amber ring with an exclamation mark;
- `error`: a red ring with a cross.

The animation updates only the busy indicator canvas. Text and cards are not
reconstructed during animation. Header controls use `◈ OpenCode`, `🔔`/`🔕`, and
`×`; all symbols have text fallbacks through the existing system font.

Hover and completion highlighting update card colors in place. Drag and click
bindings remain attached to each persistent card.

## Verification

- Unit-test status-to-indicator presentation data.
- Unit-test that card reconciliation reuses existing keys and identifies only
  additions/removals.
- Run the full state-machine suite.
- Run a timed GUI smoke test against the live OpenCode service.
- Verify that `_tick()` does not destroy row widgets.
