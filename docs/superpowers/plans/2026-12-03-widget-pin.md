# Widget Pin Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans (recommended). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a persistent Pin button that snaps the widget to the nearest of eight anchors on the monitor containing the widget center and remains correct across multi-monitor geometry changes.

**Architecture:** Keep Pin entirely local to `AuroraWindow`; do not change the OpenCode plugin, TUI contract, or session state. Implement anchor selection as a pure geometry helper over `QRect` values, then connect it to a header button and `QGuiApplication.screenAdded/screenRemoved` plus each screen's `availableGeometryChanged`. Preserve the existing `positioned`, `user_positioned`, active-drag, and double-click state rules.

**Tech Stack:** Python 3.13, PySide6 Qt geometry/screen APIs, `unittest`, offscreen Qt tests, Windows runtime deployment.

---

## File map

- Modify `widget.py` imports, geometry helpers, `AuroraWindow` state/header/screen lifecycle, and close cleanup.
- Modify `tests/test_widget.py` for pure anchor and monitor-selection tests if the existing non-Qt test module is suitable.
- Modify `tests/test_qt_ui.py` for button, screen-signal, drag, and geometry integration tests.
- Modify `README.md` and `tests/test_install_script.py` for the user-facing Pin contract.
- Modify `docs/verification/live-2.4.2.md` only after live acceptance, using aggregate outcomes.
- Do not modify `plugin/`, routing metadata, session reducers, notification code, or the existing drag fixes except where a test exposes an actual Pin interaction defect.

## Task 1: Add pure eight-anchor geometry

**Files:**
- Modify: `widget.py` near `get_work_area()` and geometry helpers.
- Test: `tests/test_widget.py`.

- [ ] **Step 1: Add RED tests for the pure helper**

Define the intended pure interface in tests before implementation:

```python
screen = QRect(0, 0, 1920, 1080)
window_size = QSize(390, 206)

anchors = widget.pin_anchors(screen, window_size)

self.assertEqual(anchors["top-left"], QPoint(0, 0))
self.assertEqual(anchors["top"], QPoint(765, 0))
self.assertEqual(anchors["top-right"], QPoint(1530, 0))
self.assertEqual(anchors["right"], QPoint(1530, 437))
self.assertEqual(anchors["bottom-right"], QPoint(1530, 874))
self.assertEqual(anchors["bottom"], QPoint(765, 874))
self.assertEqual(anchors["bottom-left"], QPoint(0, 874))
self.assertEqual(anchors["left"], QPoint(0, 437))
```

Add tests for:

- a screen with negative origin, e.g. `QRect(-1920, 0, 1920, 1080)`;
- a work area smaller than the widget, clamping the usable top-left to the
  screen origin;
- nearest-anchor selection from positions near each of the eight anchors;
- equal-distance tie-break using the documented clockwise order;
- a window center on a boundary between two screen geometries selecting the
  current screen when it remains available;
- a missing current screen falling back deterministically to the screen
  containing the center, then the primary screen.

- [ ] **Step 2: Run the RED tests**

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
$HOME\.config\opencode\widget\.venv\Scripts\python.exe -m unittest -v tests.test_widget.PinGeometryTests
```

Expected: FAIL because `pin_anchors`, nearest-anchor selection, and screen
selection do not exist.

- [ ] **Step 3: Implement the pure helpers**

Implement:

```python
def pin_anchors(screen: QRect, size: QSize) -> dict[str, QPoint]:
    # Clamp width/height to the available work area before calculating points.
    # Return the eight stable names in clockwise order.

def nearest_pin_anchor(
    current_top_left: QPoint,
    anchors: Mapping[str, QPoint],
) -> tuple[str, QPoint]:
    # Compare squared distances; preserve insertion order for ties.
```

The helper must not call Win32 APIs, inspect session state, log values, or
mutate Qt objects. Use virtual-desktop coordinates unchanged, including
negative values.

- [ ] **Step 4: Run GREEN geometry tests**

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
$HOME\.config\opencode\widget\.venv\Scripts\python.exe -m unittest -v tests.test_widget.PinGeometryTests
```

Expected: all geometry tests pass.

- [ ] **Step 5: Commit**

```powershell
git add widget.py tests/test_widget.py
git commit -m "feat: add multi-monitor pin geometry"
```

## Task 2: Add Pin button and persistent screen behavior

**Files:**
- Modify: `widget.py` imports and `AuroraWindow`.
- Test: `tests/test_qt_ui.py`.

- [ ] **Step 1: Add RED Qt tests**

Add tests that construct `AuroraWindow(autostart=False)` and assert:

```python
self.assertFalse(window.pinned)
self.assertIn(window.pin_button, window.button_targets)
```

Add behavioral tests for:

- clicking `pin_button` selects the nearest anchor for a mocked current screen
  and calls `move()` once;
- the second click sets `pinned` false and does not snap again;
- Pin is not registered in `drag_targets`, does not call `focus_session`, and
  does not alter `DragTracker`;
- an active gesture prevents screen-change repositioning until release;
- a pinned window re-snaps on `availableGeometryChanged`;
- `screenRemoved` chooses the screen containing the current center, then the
  primary screen fallback;
- initial `positioned=False` placement still uses the existing bottom/right
  placement before Pin is used;
- ordinary drag and double-click tests remain green.

Use fake `QScreen`-like objects or a small screen-provider seam rather than
constructing platform screens in offscreen tests. Keep each test's window
cleanup in `addCleanup`.

- [ ] **Step 2: Run RED Qt tests**

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
$HOME\.config\opencode\widget\.venv\Scripts\python.exe -m unittest -v tests.test_qt_ui.PinTests
```

Expected: FAIL because the button, pinned state, screen connections, and
snap/re-snap behavior do not exist.

- [ ] **Step 3: Add the button without changing drag semantics**

Import `QGuiApplication`/screen-related Qt types as needed. Create a pin icon
and button beside the existing mute/close buttons:

```python
self.pin_icon = SvgIcon("pin", AURORA_MUTED, 16, self.header)
self.pin_button = self._header_button(self.pin_icon)
header_layout.addWidget(self.pin_button)
self.button_targets[self.pin_button] = self.toggle_pin
```

The button must remain a `button_targets` entry only. It must not be added to
`drag_targets`, and its icon must not be treated as an allowed drag surface.
Add a local pin icon asset if the repository has no suitable existing asset;
keep the asset static and content-free.

- [ ] **Step 4: Add local Pin state and screen wiring**

Add:

```python
self.pinned = False
self._pinned_screen = None
self._screen_connections = []
```

Implement `toggle_pin()`:

```python
def toggle_pin(self) -> None:
    self.pinned = not self.pinned
    self._update_pin_icon()
    if self.pinned and not self.drag.active:
        self._snap_to_nearest_anchor()
```

Implement `_screen_for_window_center()` using `QGuiApplication.screens()` and
the window center. Preserve the current screen on exact boundary ties when it
is still in the list. Implement `_snap_to_nearest_anchor()` using the pure
helpers from Task 1 and call `move()` only when not actively dragging.

Connect `QGuiApplication.screenAdded`, `screenRemoved`, and each screen's
`availableGeometryChanged` to a guarded `_resnap_pinned_window()` callback.
The callback must no-op when `pinned` is false, `drag.active` is true, or the
window is closing. Disconnect all connections in `close()`.

- [ ] **Step 5: Integrate Pin with existing resize positioning**

Update `_resize_for_cards()` so its precedence is:

1. initial placement when `positioned` is false;
2. no automatic move during active drag;
3. pinned re-snap when geometry changed;
4. preserve `user_positioned` top and clamp when manually positioned;
5. preserve existing bottom-anchor behavior only for an unmanually-positioned
   window.

Do not reset `user_positioned` when Pin toggles. Unpinning leaves the window at
the current snapped position and returns control to ordinary drag/resize rules.

- [ ] **Step 6: Run GREEN Qt tests**

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
$HOME\.config\opencode\widget\.venv\Scripts\python.exe -m unittest -v tests.test_qt_ui.PinTests tests.test_qt_ui.CardClickStabilityTests
```

Expected: Pin tests and existing drag/double-click/card tests pass.

- [ ] **Step 7: Commit**

```powershell
git add widget.py tests/test_qt_ui.py assets/icons/pin.svg
git commit -m "feat: add persistent multi-monitor pin"
```

If no new icon asset is required, omit it from the command.

## Task 3: Documentation and contract verification

**Files:**
- Modify: `README.md`.
- Test: `tests/test_install_script.py`.

- [ ] **Step 1: Add RED documentation assertions**

Require the README to state:

- Pin chooses the nearest of eight anchors;
- all four edges and four corners are supported;
- monitor selection uses the window center;
- Pin persists through display/work-area changes;
- repeat Pin unpins;
- manual drag does not silently unpin;
- no new terminal/session/plugin behavior is involved.

Reject wording that limits Pin to left/right edges or the primary monitor.

- [ ] **Step 2: Update the Russian README section**

Document the exact user contract without exposing paths or implementation
details. Mention that `availableGeometry` avoids the taskbar and supports
negative coordinates on a secondary monitor.

- [ ] **Step 3: Run documentation tests**

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
$HOME\.config\opencode\widget\.venv\Scripts\python.exe -m unittest -v tests.test_install_script
```

Expected: the Pin contract tests pass and existing installer/privacy contracts
remain green.

- [ ] **Step 4: Commit**

```powershell
git add README.md tests/test_install_script.py
git commit -m "docs: document widget pin behavior"
```

## Task 4: Full verification, deployment, and live acceptance

**Files:**
- Modify: `docs/verification/live-2.4.2.md` only after live checks.
- Runtime: install reviewed `widget.py`, assets, and launcher from the branch.

- [ ] **Step 1: Run complete automated verification**

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
$HOME\.config\opencode\widget\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
npm test --prefix plugin
$HOME\.config\opencode\widget\.venv\Scripts\python.exe -m compileall -q widget.py tests
git diff --check
git status --short
```

Expected: Python and plugin suites pass, compile/diff checks pass, and only
intentional files are modified.

- [ ] **Step 2: Run spec and quality reviews**

Review the cumulative diff against
`docs/superpowers/specs/2026-12-03-widget-pin-design.md`. Reject it if:

- any anchor or monitor case is missing;
- Pin changes routing/session behavior;
- active drag is interrupted;
- screen changes move an unpinned window;
- button/card/double-click behavior regresses;
- privacy boundaries change.

- [ ] **Step 3: Deploy only after both reviews PASS**

Run the approved installer with service restart disabled, verify source and
installed `widget.py` hashes, verify the pin asset and installed compilation,
stop only the installed widget process, and start the branch runtime with
`pythonw.exe`. Do not restart OpenCode services or create a terminal.

- [ ] **Step 4: Perform live acceptance on one monitor**

Verify:

1. Pin from the center snaps to the nearest anchor.
2. Pin near each corner snaps to that corner.
3. Pin near top/bottom/left/right snaps to the corresponding side center.
4. Repeat Pin unpins without moving the window unexpectedly.
5. Manual drag while unpinned remains smooth.
6. Pinned mode survives card height/status updates.

- [ ] **Step 5: Perform live acceptance on two monitors**

Verify:

1. A window centered on monitor 1 pins within monitor 1.
2. A window centered on monitor 2 pins within monitor 2.
3. A monitor with negative X coordinates works.
4. A window straddling monitors selects the monitor containing its center.
5. Changing taskbar/work area keeps the pinned widget visible.
6. Removing the target monitor falls back safely.

- [ ] **Step 6: Record privacy-safe evidence**

Append only aggregate booleans and counts to
`docs/verification/live-2.4.2.md`. Do not record monitor names, coordinates,
IDs, PIDs, paths, prompts, responses, tool payloads, environment values, or
screen contents.

- [ ] **Step 7: Commit final evidence**

```powershell
git add docs/verification/live-2.4.2.md
git commit -m "docs: verify widget pin behavior"
git diff --check
git status --short
```
