# TUI Idle Visibility and Header Drag Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep every live TUI session visible through idle, make both notification sounds independent of widget focus, and prevent header double-clicks from moving the widget.

**Architecture:** Preserve `listTuis` as the sole source of top-level card ownership. Add placeholder `SessionState` records as soon as valid TUI registrations arrive, then let REST/SSE enrich them without changing card identity. Treat header dragging as an explicit press/move/release state machine, and simplify `SoundPlayer` so only mute and debounce suppress playback.

**Tech Stack:** Python 3.13, PySide6/Qt event filters, Win32 `winsound`, `unittest`, Node plugin tests, PowerShell runtime deployment.

---

## File map

- Modify `widget.py`: drag gesture lifecycle, TUI-root placeholder creation, and sound suppression policy.
- Modify `tests/test_qt_ui.py`: double-click regression and ordinary-drag preservation.
- Modify `tests/test_widget.py`: TUI-root/idle lifecycle, placeholder cards, and focused-window sound behavior.
- Modify `tests/test_install_script.py`: README contract no longer claims focus suppression.
- Modify `README.md`: document exact TUI/idle ownership and the new sound policy.
- Modify `docs/verification/live-2.4.2.md`: append automated and live verification without identifiers, paths, prompts, or payloads.

### Task 1: Make header dragging an explicit gesture

**Files:**
- Modify: `widget.py:252-275`
- Modify: `widget.py:2174-2218`
- Test: `tests/test_qt_ui.py:84-127`
- Test: `tests/test_qt_ui.py:540-713`

- [ ] **Step 1: Add a double-click event helper and failing regression test**

Add this helper beside the existing mouse helpers:

```python
@staticmethod
def mouse_double_click(x: int, y: int) -> QMouseEvent:
    return QMouseEvent(
        QEvent.MouseButtonDblClick,
        QPointF(x, y),
        QPointF(x, y),
        Qt.LeftButton,
        Qt.LeftButton,
        Qt.NoModifier,
    )
```

Add this behavior test to `CardClickStabilityTests`:

```python
def test_header_double_click_cancels_stale_drag_origin(self) -> None:
    window = widget.AuroraWindow(autostart=False)

    with mock.patch.object(window, "move") as move:
        window.eventFilter(window.header, self.mouse_press(100, 100))
        window.eventFilter(window.header, self.mouse_release())
        window.eventFilter(window.header, self.mouse_double_click(102, 102))
        window.eventFilter(window.header, self.mouse_move(105, 103))

    move.assert_not_called()
    window.close()
```

- [ ] **Step 2: Run the targeted test and verify RED**

Run:

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
$HOME\.config\opencode\widget\.venv\Scripts\python.exe -m unittest -v tests.test_qt_ui.CardClickStabilityTests.test_header_double_click_cancels_stale_drag_origin
```

Expected: FAIL because the move is calculated from the first click's stale `(100, 100)` origin.

- [ ] **Step 3: Track whether a drag gesture is active**

Extend `DragTracker` without changing the four-pixel threshold:

```python
class DragTracker:
    def __init__(self, threshold: int = 4) -> None:
        self.threshold = threshold
        self.start_pointer = (0, 0)
        self.start_window = (0, 0)
        self.dragged = False
        self.active = False

    def press(self, pointer_x: int, pointer_y: int, window_x: int, window_y: int) -> None:
        self.start_pointer = (pointer_x, pointer_y)
        self.start_window = (window_x, window_y)
        self.dragged = False
        self.active = True

    def cancel(self) -> None:
        self.active = False
        self.dragged = False

    def move(self, pointer_x: int, pointer_y: int) -> bool:
        if not self.active:
            return False
        dx = pointer_x - self.start_pointer[0]
        dy = pointer_y - self.start_pointer[1]
        self.dragged = self.dragged or abs(dx) > self.threshold or abs(dy) > self.threshold
        return self.dragged
```

Preserve the existing `window_position()` implementation.

- [ ] **Step 4: Cancel stale gestures in the header event branch**

Update the `card is None` branch of `AuroraWindow.eventFilter()`:

```python
if card is None:
    if kind == QEvent.MouseButtonDblClick:
        self.drag.cancel()
        return True
    if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
        x, y = _global_position(event)
        self.drag.press(x, y, self.x(), self.y())
        return True
    if kind == QEvent.MouseMove and event.buttons() & Qt.LeftButton:
        x, y = _global_position(event)
        if self.drag.move(x, y):
            left, top = self.drag.window_position(x, y)
            self.move(left, top)
        return True
    if kind in {QEvent.MouseButtonRelease, QEvent.Leave}:
        self.drag.cancel()
        return True
    return super().eventFilter(obj, event)
```

- [ ] **Step 5: Run drag tests and verify GREEN**

Run:

```powershell
$HOME\.config\opencode\widget\.venv\Scripts\python.exe -m unittest -v tests.test_qt_ui.CardClickStabilityTests tests.test_widget.PresentationTests.test_drag_tracker_requires_more_than_four_pixels
```

Expected: all tests PASS; ordinary header drag still crosses the threshold and calls `move()`.

- [ ] **Step 6: Commit the isolated drag fix**

```powershell
git add widget.py tests/test_qt_ui.py tests/test_widget.py
git commit -m "fix: cancel header drag on double click"
```

### Task 2: Play sounds regardless of widget focus

**Files:**
- Modify: `widget.py:1664-1712`
- Modify: `widget.py:2011-2020`
- Test: `tests/test_widget.py:2826-3208`
- Modify: `tests/test_install_script.py:383-430`
- Modify: `README.md:94-107`

- [ ] **Step 1: Replace the focus-suppression tests with the approved behavior**

Replace `test_muted_and_active_window_suppress_real_play_sound` with two tests:

```python
def test_mute_suppresses_real_play_sound(self) -> None:
    app = self.make_app()
    app.tui_roots = self._root()
    app.muted = True
    with mock.patch.object(app, "_render"):
        app.events.put(self._question_event())
        app._drain_events()
    self.winsound.PlaySound.assert_not_called()

def test_active_widget_does_not_suppress_question_or_completed(self) -> None:
    with mock.patch.object(widget.AuroraWindow, "isActiveWindow", return_value=True):
        app = self.make_app()
    app.tui_roots = self._root()
    app.events.put(self._question_event())
    app.events.put(
        ("event", self.server, {
            "type": "session.status",
            "data": {"sessionID": "ses_1", "status": "busy"},
        })
    )
    app.events.put(
        ("event", self.server, {
            "type": "session.status",
            "data": {"sessionID": "ses_1", "status": "idle"},
        })
    )
    with mock.patch.object(app, "_render"):
        app._drain_events()
    self.assertEqual(self.winsound.PlaySound.call_count, 2)
```

In `SoundPlayerTests`, replace `test_mute_and_focus_suppress_sound` with a mute-only test and remove `focused=` from every constructor call.

- [ ] **Step 2: Run sound tests and verify RED**

Run:

```powershell
$HOME\.config\opencode\widget\.venv\Scripts\python.exe -m unittest -v tests.test_widget.SoundWiringTests tests.test_widget.SoundPlayerTests
```

Expected: the focused-window test FAILS because `SoundPlayer.play()` returns before `PlaySound`.

- [ ] **Step 3: Remove focus from the `SoundPlayer` contract**

Change the constructor and guard:

```python
def __init__(
    self,
    paths: dict[str, str],
    muted: Callable[[], bool],
    winsound_module: Any = _UNSET,
    cooldown: float = 0.75,
) -> None:
    self.paths = paths
    self.muted = muted
    self.winsound = winsound if winsound_module is _UNSET else winsound_module
    self.cooldown = cooldown
    self.last_played: dict[tuple[str, str], float] = {}

def play(self, kind: str, session_id: str, now: float | None = None) -> bool:
    if self.winsound is None or kind not in self.paths:
        return False
    path = self.paths[kind]
    if not Path(path).is_file() or self.muted():
        return False
    # Keep the existing debounce and PlaySound error handling unchanged.
```

Construct it in `AuroraWindow.__init__()` without `self.isActiveWindow`:

```python
self.sounds = SoundPlayer(
    {
        "question": str(sound_dir / "question.wav"),
        "completed": str(sound_dir / "completed.wav"),
    },
    lambda: self.muted,
)
```

- [ ] **Step 4: Update the documentation contract test first**

In `test_readme_documents_open_chats_questions_and_sounds`, replace the focus-suppression requirement with:

```python
"focus does not suppress sound": (
    r"(?:фокус|активн(?:ое|ый) окно)[^.\n]{0,120}"
    r"(?:не подавляет|звук[^.\n]{0,40}(?:играет|звучит))"
)
```

Update the README sound bullets to say:

```markdown
- `question.wav` играет при появлении вопроса, `completed.wav` — один раз при
  реальном переходе busy → idle.
- Звук подавляется при `mute`, но не из-за фокуса окна виджета. Повторные
  события подавляются debounce; пути к WAV-файлам не выводятся.
```

- [ ] **Step 5: Run sound and documentation tests and verify GREEN**

Run:

```powershell
$HOME\.config\opencode\widget\.venv\Scripts\python.exe -m unittest -v tests.test_widget.SoundWiringTests tests.test_widget.SoundPlayerTests tests.test_install_script.InstallerSourceTests.test_readme_documents_open_chats_questions_and_sounds
```

Expected: all tests PASS.

- [ ] **Step 6: Commit the sound policy**

```powershell
git add widget.py tests/test_widget.py tests/test_install_script.py README.md
git commit -m "fix: play widget sounds regardless of focus"
```

### Task 3: Guarantee a card for every valid live TUI root

**Files:**
- Modify: `widget.py:374-458`
- Modify: `widget.py:2351-2376`
- Test: `tests/test_widget.py:204-425`
- Test: `tests/test_widget.py:1340-1493`
- Test: `tests/test_qt_ui.py:629-683`

- [ ] **Step 1: Add store-level characterization tests for idle and deduplication**

Add to `SessionStoreTests`:

```python
def test_idle_tui_root_stays_visible_until_last_registration_leaves(self) -> None:
    self.store.bootstrap(self.server, [self.session], {"ses_root"}, {}, {})
    roots = [
        widget.TuiRegistration("tui_a", 10, "C:/p", "ses_root", self.server),
        widget.TuiRegistration("tui_b", 11, "C:/p", "ses_root", self.server),
    ]
    self.store.apply_event(
        self.server,
        {"type": "session.status", "data": {
            "sessionID": "ses_root", "status": "idle",
        }},
    )
    self.assertEqual(
        [row.session_id for row in self.store.visible_rows(roots)],
        ["ses_root"],
    )
    self.assertEqual(self.store.visible_rows([]), [])

def test_distinct_tui_roots_are_distinct_rows_but_duplicates_share_one_row(self) -> None:
    sessions = [
        {"id": "ses_a", "title": "A"},
        {"id": "ses_b", "title": "B"},
    ]
    self.store.bootstrap(self.server, sessions, set(), {}, {})
    roots = [
        widget.TuiRegistration("tui_a1", 10, "C:/p", "ses_a", self.server),
        widget.TuiRegistration("tui_a2", 11, "C:/p", "ses_a", self.server),
        widget.TuiRegistration("tui_b", 12, "C:/p", "ses_b", self.server),
    ]
    self.assertEqual(
        {row.session_id for row in self.store.visible_rows(roots)},
        {"ses_a", "ses_b"},
    )
```

Run these two tests immediately. Expected: PASS, confirming the existing store-level root filter already follows the approved design. The RED test for the missing behavior is Step 2.

- [ ] **Step 2: Add a failing poll-before-bootstrap placeholder test**

Add to `NavigationThreadingTests`:

```python
def test_tui_poll_creates_neutral_root_before_metadata_bootstrap(self) -> None:
    registration = widget.TuiRegistration(
        "tui_a", 10, r"F:\Projects\Alpha", "ses_new", self.server
    )
    self.window.events.put(
        ("tuis", self.server, widget.TuiPollObservation((registration,), 1.0))
    )

    self.window._drain_events()

    state = self.window.store.get(self.server, "ses_new")
    self.assertEqual(state.title, "OpenCode session")
    self.assertEqual(state.directory, r"F:\Projects\Alpha")
    self.assertEqual(state.status, "idle")
    self.assertEqual(self.window.card_order, ((self.server, "ses_new"),))
```

Expected RED: `SessionStore.get()` raises because a TUI poll currently updates registrations but does not create session state.

- [ ] **Step 3: Add a focused root-ensuring method**

Add to `SessionStore`:

```python
def ensure_tui_roots(
    self,
    server_url: str,
    registrations: Iterable[TuiRegistration],
) -> None:
    for registration in registrations:
        if not registration.current_session_id:
            continue
        resolved_server = registration.server_url or server_url
        state = self._ensure(resolved_server, registration.current_session_id)
        if not state.directory:
            state.directory = registration.directory
```

The existing `SessionState.title == "OpenCode session"` supplies the privacy-safe placeholder. Do not copy IDs, full paths, window titles, or command lines into the title.

- [ ] **Step 4: Ensure roots immediately after applying a valid TUI observation**

After replacing this server's registrations in `_drain_events()`:

```python
self.tui_roots = [
    registration
    for registration in self.tui_roots
    if registration.server_url
    and registration.server_url != server_url
] + incoming
self.store.ensure_tui_roots(server_url, incoming)
```

Keep `tuis_error` behavior unchanged so known cards survive reconnects.

- [ ] **Step 5: Add a Qt lifecycle test for busy → idle → route removal**

Build one root card, apply busy then idle, and assert the same `SessionCard` object remains with idle status. Then apply an empty authoritative TUI observation and assert the card is removed:

```python
card_before = window.cards[(server, "ses_root")]
window.events.put(("event", server, {
    "type": "session.status",
    "data": {"sessionID": "ses_root", "status": "idle"},
}))
window._drain_events()
self.assertIs(window.cards[(server, "ses_root")], card_before)
self.assertEqual(card_before.row.state.status, "idle")

window.events.put(("tuis", server, widget.TuiPollObservation((), 2.0)))
window._drain_events()
self.assertNotIn((server, "ses_root"), window.cards)
```

- [ ] **Step 6: Run root/card lifecycle tests and verify GREEN**

Run:

```powershell
$HOME\.config\opencode\widget\.venv\Scripts\python.exe -m unittest -v tests.test_widget.SessionStoreTests tests.test_widget.NavigationThreadingTests tests.test_qt_ui
```

Expected: all tests PASS, including pre-existing stale-generation and ACK/poll-ordering tests.

- [ ] **Step 7: Commit TUI-root completeness**

```powershell
git add widget.py tests/test_widget.py tests/test_qt_ui.py
git commit -m "fix: retain every live TUI session card"
```

### Task 4: Align documentation and run complete automated verification

**Files:**
- Modify: `README.md`
- Modify: `docs/verification/live-2.4.2.md`
- Test: all Python and plugin suites

- [ ] **Step 1: Update README open-chat rules**

Document these exact points in the existing Russian section:

```markdown
- Одна верхнеуровневая карточка создаётся на уникальную текущую сессию живых
  TUI; несколько TUI одной сессии объединяются счётчиком.
- Переход busy → idle не удаляет карточку, пока хотя бы один TUI остаётся на
  этой сессии. После ухода последнего TUI карточка скрывается сразу; история и
  часовая ретенция не ведутся.
- Drop-down содержит только active/waiting субагентов.
```

- [ ] **Step 2: Run the complete Python suite**

Run:

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
$HOME\.config\opencode\widget\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
```

Expected: all tests PASS; the count is greater than the current 204-test baseline.

- [ ] **Step 3: Run plugin, compilation, and diff checks**

Run:

```powershell
npm test --prefix plugin
$HOME\.config\opencode\widget\.venv\Scripts\python.exe -m compileall -q widget.py tests
git diff --check
git status --short
```

Expected: plugin `23/23` PASS; compilation and diff check exit 0; status lists only intentional files.

- [ ] **Step 4: Append privacy-safe automated evidence**

Add a dated subsection to `docs/verification/live-2.4.2.md` containing only:

- Python and plugin test counts;
- double-click regression result;
- busy → idle card-retention result;
- distinct-root/deduplication result;
- focused-widget sound result;
- confirmation that no IDs, PIDs, paths, prompts, answers, tool payloads, environment values, or credentials were recorded.

- [ ] **Step 5: Commit documentation and verification**

```powershell
git add README.md docs/verification/live-2.4.2.md tests/test_install_script.py
git commit -m "docs: verify TUI idle card behavior"
```

### Task 5: Review, deploy, and perform live acceptance

**Files:**
- Runtime copy only: installed `widget.py`, README-independent assets, and launcher files
- No tracked source changes unless review finds a defect

- [ ] **Step 1: Review the implementation against the approved spec**

Review the range from `c04cd65` to HEAD. Reject the implementation if any of these are false:

- every valid unique TUI root has a card before metadata arrives;
- busy → idle preserves the card while the root remains;
- removing the last root removes the card immediately;
- active descendants alone control the chevron;
- both sounds ignore focus but obey mute/debounce;
- double-click cannot move the window, while a fresh ordinary drag can;
- no process or terminal is created during navigation;
- privacy constraints remain intact.

- [ ] **Step 2: Re-run verification after review fixes**

Run the complete commands from Task 4 again. Expected: identical green results and a clean worktree after commits.

- [ ] **Step 3: Deploy only the widget runtime**

Stop only Python processes whose command line points to the installed widget. Back up the installed `widget.py`, copy the reviewed `widget.py`, launcher, requirements, and `assets` from the worktree, compile the installed copy, then start it with the installed virtual environment's `pythonw.exe`.

Expected:

- installed and worktree `widget.py` SHA-256 hashes match;
- `chevron-up.svg`, both WAV files, and the launcher exist;
- installed `widget.py` compiles;
- the widget process is running;
- OpenCode services and TUI processes were not restarted.

- [ ] **Step 4: Perform live acceptance without recording identifiers**

Manually verify:

1. Two TUI registrations on one session produce one card with `2 TUI`.
2. Two distinct current TUI sessions produce two cards.
3. Completing real work changes the card to idle, plays one completion sound even while the widget is focused, and leaves the card visible.
4. Switching the final TUI away removes the old idle card on the next poll.
5. Starting an active subagent shows `▼`; expanding shows the child; idle removes the child and hides the button.
6. A question plays one question sound even while the widget is focused.
7. Double-click plus micro-movement does not move the widget; a fresh ordinary drag does.

- [ ] **Step 5: Record live evidence and commit**

Append only boolean outcomes and aggregate counts to `docs/verification/live-2.4.2.md`, then run:

```powershell
git add docs/verification/live-2.4.2.md
git commit -m "docs: record live TUI idle verification"
git status --short
```

Expected: commit succeeds, worktree is clean, and no push is performed.
