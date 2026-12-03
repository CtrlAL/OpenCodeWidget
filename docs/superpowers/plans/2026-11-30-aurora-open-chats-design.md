# Aurora Open Chats Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Показать в Aurora Compact открытые в TUI чаты, раскрывать активных/ожидающих субагентов, отмечать вопросы и воспроизводить разные звуки для вопроса и завершения работы.

**Architecture:** Источник открытых чатов — существующий RPC `listTuis`. Статусы и дерево формируются из `SessionStore`, вопросы приходят из разрешённых SSE-форм. Плагинный контракт не меняется; звуки воспроизводятся локально из WAV-файлов.

**Tech Stack:** Python 3.10+, PySide6, `unittest`, `winsound`, SVG assets, PowerShell installer.

---

## File Structure

- `widget.py` — протокол, состояние, звук, TUI-корни и Qt-представление. Один файл уже существует и остаётся основным.
- `tests/test_widget.py` — протокол/состояние/навигация/звук.
- `tests/test_qt_ui.py` — карточки, раскрытие, иконки.
- `tests/test_install_script.py` — копирование звуковых файлов.
- `assets/icons/question-mark.svg`, `assets/icons/chevron-down.svg` — новые иконки.
- `assets/sounds/question.wav`, `assets/sounds/completed.wav` — короткие сигналы.
- `Install-Widget.ps1` — копирование WAV-файлов.
- `README.md` — описание нового поведения.

---

### Task 1: Вопросы в протоколе и статусе

**Files:**
- Modify: `widget.py:97-155`, `widget.py:281-307`, `widget.py:175-196`
- Modify: `tests/test_widget.py:15-73`, `tests/test_widget.py:102-160`
- Create: `assets/icons/question-mark.svg`

- [ ] **Step 1: Write the failing tests**

Add to `ProtocolTests` in `tests/test_widget.py`:

```python
    def test_reduce_event_keeps_only_question_form_metadata(self):
        event = {
            "type": "form.created",
            "data": {
                "form": {
                    "id": "form_1",
                    "sessionID": "ses_1",
                    "metadata": {"kind": "question"},
                    "prompt": "must never be kept",
                }
            },
        }
        self.assertEqual(
            reduce_event(event),
            {
                "type": "form.created",
                "data": {"id": "form_1", "sessionID": "ses_1", "kind": "question"},
            },
        )

    def test_reduce_event_drops_permission_reply_payload(self):
        event = {
            "type": "permission.replied",
            "data": {"id": "perm_1", "sessionID": "ses_1", "reply": "secret"},
        }
        self.assertEqual(
            reduce_event(event),
            {
                "type": "permission.replied",
                "data": {"id": "perm_1", "sessionID": "ses_1"},
            },
        )
```

Add to `SessionStoreTests`:

```python
    def test_question_status_has_priority_over_busy(self):
        state = SessionState("http://127.0.0.1:1", "ses_1", active=True)
        state.pending_questions.add("form_1")
        self.assertEqual(state.status, "question")

    def test_question_indicator_uses_question_icon(self):
        visual = indicator_visual("question")
        self.assertEqual(visual.icon, "question-mark")
        self.assertFalse(visual.animated)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `$env:QT_QPA_PLATFORM="offscreen"; python -m unittest discover -s tests -p test_widget.py`
Expected: FAIL with `reduce_event` dropping form events and `SessionState` lacking `pending_questions`.

- [ ] **Step 3: Implement protocol and state**

In `widget.py`, replace `ALLOWED_EVENTS` with:

```python
ALLOWED_EVENTS = {
    "session.status",
    "session.created",
    "session.updated",
    "session.error",
    "permission.asked",
    "permission.replied",
    "session.tool.input.started",
    "session.tool.success",
    "session.tool.failed",
    "form.created",
    "form.replied",
    "form.cancelled",
}
```

Replace the `allowed_fields` block inside `reduce_event` with:

```python
    allowed_fields = {
        "session.status": {"sessionID", "status"},
        "session.created": {"id", "sessionID", "title", "parentID", "location"},
        "session.updated": {"id", "sessionID", "title", "parentID", "location"},
        "session.error": {"sessionID"},
        "permission.asked": {"id", "requestID", "sessionID"},
        "permission.replied": {"id", "requestID", "sessionID"},
        "session.tool.input.started": {"sessionID", "id", "name"},
        "session.tool.success": {"sessionID", "id"},
        "session.tool.failed": {"sessionID", "id"},
        "form.created": {"id", "sessionID", "kind"},
        "form.replied": {"id", "sessionID"},
        "form.cancelled": {"id", "sessionID"},
    }
    if event_type == "form.created" and isinstance(data.get("form"), dict):
        form = data["form"]
        metadata = form.get("metadata") if isinstance(form.get("metadata"), dict) else {}
        data = {
            "id": form.get("id"),
            "sessionID": form.get("sessionID"),
            "kind": metadata.get("kind"),
        }
    reduced = {
        key: value
        for key, value in data.items()
        if key in allowed_fields[event_type] and value is not None
    }
```

In `SessionState`, add the field and priority:

```python
    pending_questions: set[str] = field(default_factory=set)

    @property
    def status(self) -> str:
        if self.pending_questions:
            return "question"
        if self.error:
            return "error"
        if self.pending_permissions:
            return "permission"
        if self.retrying:
            return "retry"
        if self.active or self.tools:
            return "busy"
        return "idle"
```

In `indicator_visual`, add:

```python
        "question": "?",
```

and:

```python
        "question": "question-mark",
```

Create `assets/icons/question-mark.svg` with a 24×24 amber question mark path using `currentColor`-compatible fill `#E7B955`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `$env:QT_QPA_PLATFORM="offscreen"; python -m unittest discover -s tests -p test_widget.py`
Expected: all `tests/test_widget.py` tests PASS.

- [ ] **Step 5: Commit**

```bash
git add widget.py tests/test_widget.py assets/icons/question-mark.svg
git commit -m "feat: reduce question form events into widget state"
```

---

### Task 2: Question transitions in SessionStore

**Files:**
- Modify: `widget.py:419-501`
- Modify: `tests/test_widget.py:102-236`

- [ ] **Step 1: Write the failing tests**

Add to `SessionStoreTests`:

```python
    def test_form_created_emits_question_signal_once(self):
        store = SessionStore()
        first = store.apply_event(
            "http://127.0.0.1:1",
            {
                "type": "form.created",
                "data": {"id": "form_1", "sessionID": "ses_1", "kind": "question"},
            },
        )
        second = store.apply_event(
            "http://127.0.0.1:1",
            {
                "type": "form.created",
                "data": {"id": "form_1", "sessionID": "ses_1", "kind": "question"},
            },
        )
        self.assertEqual(first, {"question"})
        self.assertEqual(second, set())

    def test_form_replied_clears_question_without_keeping_answer(self):
        store = SessionStore()
        store.apply_event(
            "http://127.0.0.1:1",
            {
                "type": "form.created",
                "data": {"id": "form_1", "sessionID": "ses_1", "kind": "question"},
            },
        )
        store.apply_event(
            "http://127.0.0.1:1",
            {"type": "form.replied", "data": {"id": "form_1", "sessionID": "ses_1"}},
        )
        state = store.get("http://127.0.0.1:1", "ses_1")
        self.assertEqual(state.pending_questions, set())
        self.assertNotIn("secret", store.safe_snapshot().__str__())
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `$env:QT_QPA_PLATFORM="offscreen"; python -m unittest discover -s tests -p test_widget.py -k SessionStoreTests`
Expected: FAIL because `apply_event` ignores form events.

- [ ] **Step 3: Implement transitions**

Insert before the `return signals` at the end of `SessionStore.apply_event`:

```python
        if event_type == "form.created":
            form_id = data.get("id")
            if data.get("kind") == "question" and form_id:
                key = str(form_id)
                if key not in state.pending_questions:
                    state.pending_questions.add(key)
                    state.highlight_until = now + 2.0
                    signals.add("question")
                state.last_active = now
            return signals

        if event_type in {"form.replied", "form.cancelled"}:
            form_id = data.get("id")
            if form_id:
                state.pending_questions.discard(str(form_id))
            return signals
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `$env:QT_QPA_PLATFORM="offscreen"; python -m unittest discover -s tests -p test_widget.py -k SessionStoreTests`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add widget.py tests/test_widget.py
git commit -m "feat: track question lifecycle in session store"
```

---

### Task 3: Sound assets and SoundPlayer

**Files:**
- Create: `assets/sounds/question.wav`, `assets/sounds/completed.wav`
- Modify: `widget.py:28-60`, before `class SessionCard`
- Modify: `tests/test_widget.py`
- Modify: `Install-Widget.ps1`, `tests/test_install_script.py`

- [ ] **Step 1: Generate WAV fixtures**

Run this exact script from the repository root:

```bash
python -c "import wave,math,struct,pathlib; p=pathlib.Path('assets/sounds'); p.mkdir(parents=True,exist_ok=True); specs={'question.wav':(620,780,0.16),'completed.wav':(780,520,0.20)}; [(lambda w: (w.writeframes(b''.join(struct.pack('<h',int(9000*math.sin(2*math.pi*(a+(b-a)*i/(rate*d))*i/rate))) for i in range(int(rate*d)))), w.close()))(wave.open(str(p/n),'wb')) for n,(a,b,d) in specs.items() for rate in [22050]]"
```

Expected: two files exist, each under 10 KB.

- [ ] **Step 2: Write the failing SoundPlayer tests**

Add a new `SoundPlayerTests` class:

```python
class SoundPlayerTests(unittest.TestCase):
    def test_plays_each_kind_once_per_session_within_cooldown(self):
        from unittest import mock

        player = SoundPlayer(
            {"question": "question.wav", "completed": "completed.wav"},
            lambda: False,
            lambda: False,
            winsound_module=mock.Mock(),
        )
        self.assertTrue(player.play("question", "ses_1", now=100.0))
        self.assertFalse(player.play("question", "ses_1", now=100.5))
        self.assertTrue(player.play("question", "ses_2", now=100.5))

    def test_mute_and_focus_suppress_sound(self):
        from unittest import mock

        winsound = mock.Mock()
        muted_player = SoundPlayer(
            {"question": "q.wav"},
            lambda: True,
            lambda: False,
            winsound_module=winsound,
        )
        focused_player = SoundPlayer(
            {"question": "q.wav"},
            lambda: False,
            lambda: True,
            winsound_module=winsound,
        )
        self.assertFalse(muted_player.play("question", "ses_1", now=1.0))
        self.assertFalse(focused_player.play("question", "ses_1", now=1.0))
        winsound.PlaySound.assert_not_called()
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `$env:QT_QPA_PLATFORM="offscreen"; python -m unittest discover -s tests -p test_widget.py -k SoundPlayerTests`
Expected: FAIL with `NameError: SoundPlayer`.

- [ ] **Step 4: Implement SoundPlayer**

Insert before `class SessionCard`:

```python
class SoundPlayer:
    def __init__(
        self,
        paths: dict[str, str],
        muted: Callable[[], bool],
        focused: Callable[[], bool],
        winsound_module: Any = None,
        cooldown: float = 0.75,
    ) -> None:
        self.paths = paths
        self.muted = muted
        self.focused = focused
        self.winsound = winsound_module if winsound_module is not None else winsound
        self.cooldown = cooldown
        self.last_played: dict[tuple[str, str], float] = {}

    def play(self, kind: str, session_id: str, now: float | None = None) -> bool:
        if self.winsound is None or kind not in self.paths:
            return False
        if self.muted() or self.focused():
            return False
        current = time.time() if now is None else now
        key = (session_id, kind)
        if current - self.last_played.get(key, -999.0) < self.cooldown:
            return False
        self.last_played[key] = current
        self.winsound.PlaySound(
            self.paths[kind],
            self.winsound.SND_FILENAME | self.winsound.SND_ASYNC,
        )
        return True
```

Add `from typing import Callable` to the existing typing import line in `widget.py`.

- [ ] **Step 5: Verify SoundPlayer tests pass**

Run: `$env:QT_QPA_PLATFORM="offscreen"; python -m unittest discover -s tests -p test_widget.py -k SoundPlayerTests`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add assets/sounds widget.py tests/test_widget.py
git commit -m "feat: add bundled notification sounds and debounced player"
```

---

### Task 4: TUI-based open chats

**Files:**
- Modify: `widget.py:766-810`, `widget.py:353-418`, `widget.py:503-541`, `widget.py:1100-1161`, `widget.py:1477-1524`, `widget.py:1647-1684`
- Modify: `tests/test_widget.py:102-236`

- [ ] **Step 1: Write the failing tests**

Add to `SessionStoreTests`:

```python
    def test_visible_rows_use_tui_current_sessions_as_roots(self):
        store = SessionStore()
        store.bootstrap(
            "http://127.0.0.1:1",
            [
                {"id": "ses_open", "title": "Open", "location": {"directory": "C:/p"}},
                {"id": "ses_child", "parentID": "ses_open", "title": "Child"},
                {"id": "ses_active", "title": "Active elsewhere"},
            ],
            {"ses_active"},
            {},
            {},
        )
        tuis = [
            TuiRegistration("tui_1", 10, "C:/p", "ses_open"),
            TuiRegistration("tui_2", 11, "C:/p", "ses_open"),
        ]
        ids = [row.session_id for row in store.visible_rows(tuis)]
        self.assertEqual(ids, ["ses_open", "ses_child"])
```

Add to `NavigationTests`:

```python
    def test_bootstrap_fetches_tui_roots_even_when_idle(self):
        client = OpenCodeClient(ServiceEndpoint("http://127.0.0.1:1", "pw"))
        with mock.patch.object(client, "get_json") as get_json:
            get_json.side_effect = lambda path: (
                {"data": {"ses_open": {"type": "running"}}}
                if path == "/api/session/active"
                else {"data": {"id": path.rsplit("/", 1)[-1], "location": {"directory": "C:/p"}}}
            )
            sessions, _, _, _ = client.bootstrap(root_ids=["ses_open"])
        self.assertEqual({item["id"] for item in sessions}, {"ses_open"})
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `$env:QT_QPA_PLATFORM="offscreen"; python -m unittest discover -s tests -p test_widget.py`
Expected: FAIL because `visible_rows` takes no TUI roots and `bootstrap` takes no `root_ids`.

- [ ] **Step 3: Implement TUI roots**

Change `OpenCodeClient.bootstrap` signature and root selection:

```python
    def bootstrap(
        self,
        root_ids: Iterable[str] | None = None,
    ) -> tuple[
        list[dict[str, Any]],
        set[str],
        dict[str, list[dict[str, Any]]],
        dict[str, list[dict[str, Any]]],
    ]:
        active_response = self.get_json("/api/session/active")
        active_data = active_response.get("data") or {}
        active_ids = set(active_data) if isinstance(active_data, dict) else set()
        wanted = active_ids | set(root_ids or ())
```

Replace `for session_id in active_ids:` with `for session_id in wanted:`.

Add to `SessionStore`:

```python
    def visible_rows(
        self,
        tui_roots: Iterable[TuiRegistration] = (),
        now: float | None = None,
    ) -> list[DisplayRow]:
        now = time.time() if now is None else now
        root_ids = {
            registration.currentSessionID
            for registration in tui_roots
            if registration.currentSessionID
        }
        visible: set[tuple[str, str]] = set()
        for key, state in self._sessions.items():
            is_open_root = state.session_id in root_ids and not state.parent_id
            is_descendant = any(
                state.session_id == candidate.session_id
                and self._has_open_ancestor(state, root_ids)
                for candidate in self._sessions.values()
                if candidate.session_id == state.session_id
            )
            if (
                is_open_root
                or is_descendant
                or state.status != "idle"
                or (state.last_active and now - state.last_active <= self.retention_seconds)
            ):
                visible.add(key)
```

Add helper:

```python
    def _has_open_ancestor(self, state: SessionState, root_ids: set[str]) -> bool:
        seen = {state.session_id}
        parent_id = state.parent_id
        while parent_id and parent_id not in seen:
            if parent_id in root_ids:
                return True
            seen.add(parent_id)
            parent = self.find(state.server_url, parent_id)
            parent_id = parent.parent_id if parent else None
        return False
```

Replace the root sort line with:

```python
        for root in sorted(
            [item for item in roots if item.session_id in root_ids or self._has_open_ancestor(item, root_ids)],
            key=lambda item: (Path(item.directory).name.lower(), item.title.lower()),
        ):
```

In `AuroraWindow.__init__`, add:

```python
        self.tui_roots: list[TuiRegistration] = []
```

In `_drain_events`, add before `elif kind == "bootstrap"`:

```python
                elif kind == "tuis":
                    self.tui_roots = list(payload)
                    self.connection_message = "" if payload else "Plugin not loaded in any TUI"
```

In `_render`, replace the call with:

```python
        self.sync_rows(self.store.visible_rows(self.tui_roots))
```

In `EventWorker.run`, replace the bootstrap call block with:

```python
                    tuis = client.list_tuis()
                    self.output.put(("tuis", self.endpoint.url, tuis))
                    snapshot = client.bootstrap(
                        root_ids=[tui.currentSessionID for tui in tuis if tui.currentSessionID]
                    )
                    self.output.put(("bootstrap", self.endpoint.url, snapshot))
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `$env:QT_QPA_PLATFORM="offscreen"; python -m unittest discover -s tests -p test_widget.py`
Expected: PASS, including existing session tree tests.

- [ ] **Step 5: Commit**

```bash
git add widget.py tests/test_widget.py
git commit -m "feat: use live TUI routes as open chat roots"
```

---

### Task 5: Drop-down rows and exact child navigation

**Files:**
- Modify: `widget.py:560-585`, `widget.py:1379-1476`, `widget.py:1739-1859`
- Modify: `tests/test_qt_ui.py`
- Create: `assets/icons/chevron-down.svg`

- [ ] **Step 1: Write the failing Qt tests**

Add to `tests/test_qt_ui.py`:

```python
    def test_card_expands_only_active_descendants(self):
        app = AuroraWindow(autostart=False)
        store = app.store
        store.bootstrap(
            "http://127.0.0.1:1",
            [
                {"id": "root", "title": "Root", "location": {"directory": "C:/p"}},
                {"id": "child_busy", "parentID": "root", "title": "Busy"},
                {"id": "child_idle", "parentID": "root", "title": "Idle"},
            ],
            {"child_busy"},
            {},
            {},
        )
        app.tui_roots = [TuiRegistration("tui_1", 10, "C:/p", "root")]
        rows = app.dropdown_rows(store.get("http://127.0.0.1:1", "root"))
        self.assertEqual([row.session_id for row in rows], ["child_busy"])
```

```python
    def test_card_height_expands_by_dropdown_row_height(self):
        app = AuroraWindow(autostart=False)
        app.expanded_keys.add(("http://127.0.0.1:1", "root"))
        card = SessionCard(app, DisplayRow(SessionState("http://127.0.0.1:1", "root"), 0))
        card.update_children([DisplayRow(SessionState("http://127.0.0.1:1", "child"), 1)])
        self.assertEqual(card.height(), CARD_HEIGHT + DROPDOWN_ROW_HEIGHT)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `$env:QT_QPA_PLATFORM="offscreen"; python -m unittest discover -s tests -p test_qt_ui.py`
Expected: FAIL because `dropdown_rows`, `expanded_keys`, `CARD_HEIGHT` expansion and `update_children` do not exist.

- [ ] **Step 3: Implement dropdown data and UI**

Add constants near `CARD_HEIGHT`:

```python
DROPDOWN_ROW_HEIGHT = 34
```

Add to `SessionStore`:

```python
    def active_descendants(self, root: SessionState) -> list[DisplayRow]:
        result: list[DisplayRow] = []
        for row in self.visible_rows():
            if row.state.session_id == root.session_id:
                continue
            if self._has_open_ancestor(row.state, {root.session_id}):
                result.append(row)
        return [row for row in result if row.state.status != "idle"]
```

Add to `AuroraWindow.__init__`:

```python
        self.expanded_keys: set[tuple[str, str]] = set()
```

Add method:

```python
    def dropdown_rows(self, state: SessionState) -> list[DisplayRow]:
        return self.store.active_descendants(state)
```

In `SessionCard.__init__`, remove `self.setFixedHeight(CARD_HEIGHT)` and add:

```python
        self.setFixedHeight(CARD_HEIGHT)
        self.child_widgets: list[QFrame] = []
        self.chevron = SvgIcon("chevron-down", AURORA_MUTED, 14, self)
        layout.addWidget(self.chevron, 0)
```

Add method:

```python
    def update_children(self, rows: list[DisplayRow]) -> None:
        for widget in self.child_widgets:
            self.layout().removeWidget(widget)
            widget.setParent(None)
            widget.deleteLater()
        self.child_widgets = []
        for row in rows:
            child = QFrame(self)
            child.setFixedHeight(DROPDOWN_ROW_HEIGHT)
            child_layout = QHBoxLayout(child)
            child_layout.setContentsMargins(30, 4, 8, 4)
            icon = SvgIcon(indicator_visual(row.state.status).icon or "check", AURORA_MUTED, 18, child)
            label = QLabel(row.state.title, child)
            child_layout.addWidget(icon)
            child_layout.addWidget(label, 1)
            self.layout().addWidget(child)
            self.child_widgets.append(child)
            self.app.register_card_target(child, SessionChildCard(self.app, child, row, self.key))
        self.setFixedHeight(CARD_HEIGHT + len(rows) * DROPDOWN_ROW_HEIGHT)
```

Add minimal `SessionChildCard` dataclass-like class holding `app`, `widget`, `row`, and `parent_key`; register it as a drag target so the existing click handler can call `focus_session(child.row.state, parent_tui_id)`.

Create `assets/icons/chevron-down.svg` as a 24×24 down chevron in `#8A93A8`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `$env:QT_QPA_PLATFORM="offscreen"; python -m unittest discover -s tests -p test_qt_ui.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add widget.py tests/test_qt_ui.py assets/icons/chevron-down.svg
git commit -m "feat: expand active subagents inside session cards"
```

---

### Task 6: Route navigation through the card's own TUI

**Spec-aligned additions (spec lines 33-36, 43, 64, 72):**

- Одна карточка на уникальный `currentSessionID`, но она показывает счётчик живых TUI, если одну сессию открывают несколько регистраций.
- Клик по телу карточки использует её собственный `tuiInstanceID`. Если все registration этой карточки уже показывают её сессию, `selectSession` не вызывается — только фокусируется один живой терминал.
- Клик по строке субагента использует `tuiInstanceID` родительской карточки и `sessionID` субагента.
- Если нужный TUI исчез, показывается transient «Точный переход недоступен» и фокусируется терминал по последнему известному PID; успех не утверждается.
- `safe_snapshot()` расширяется полями `question` и `tui_count` без путей и содержимого.
- Сообщение об ошибке `listTuis` — «Переподключение…» (spec line 64).

**Files:**
- Modify: `widget.py:560-585`, `widget.py:1739-1859`
- Modify: `tests/test_widget.py:414-578`, `tests/test_qt_ui.py`

- [ ] **Step 1: Write the failing tests**

Add to `NavigationThreadingTests`:

```python
    def test_snapshot_uses_explicit_tui_id_from_clicked_card(self):
        app = self.make_app()
        app.clients["http://127.0.0.1:1"] = mock.Mock()
        app.focus_session(
            SessionState("http://127.0.0.1:1", "child"),
            tui_id="tui_exact",
        )
        worker = self.wait_for_worker(app)
        self.assertEqual(worker.snapshot.tui_instance_id, "tui_exact")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `$env:QT_QPA_PLATFORM="offscreen"; python -m unittest discover -s tests -p test_widget.py -k NavigationThreadingTests`
Expected: FAIL because `focus_session` does not accept `tui_id`.

- [ ] **Step 3: Implement explicit TUI routing**

Add `tui_instance_id: str` to `NavigationSnapshot`.

Replace `focus_session` with:

```python
    def focus_session(
        self,
        state: SessionState,
        tui_id: str | None = None,
    ) -> None:
        client = self.clients.get(state.server_url)
        if client is None:
            return
        if tui_id is None:
            matches = [
                registration
                for registration in self.tui_roots
                if registration.currentSessionID == state.session_id
            ]
            if len(matches) != 1:
                tui_id = ""
            else:
                tui_id = matches[0].tuiInstanceID
        root = self._root_session(state)
        snapshot = NavigationSnapshot(
            client=client,
            server_url=state.server_url,
            session_id=state.session_id,
            directory=state.directory,
            root_session_id=root.session_id,
            root_directory=root.directory,
            title=state.title,
            request_id=uuid.uuid4().hex,
            tui_instance_id=tui_id,
        )
        threading.Thread(
            target=self._navigate_to_session, args=(snapshot,), daemon=True
        ).start()
```

In the worker, replace the `choose_tui_registration(...)` call with:

```python
            registration = next(
                (
                    item
                    for item in snapshot.client.list_tuis()
                    if item.tuiInstanceID == snapshot.tui_instance_id
                ),
                None,
            )
```

Existing fallback behavior remains: if `registration` is missing or `select_session` fails, queue the fallback message and never claim exact navigation.

- [ ] **Step 4: Run tests to verify they pass**

Run: `$env:QT_QPA_PLATFORM="offscreen"; python -m unittest discover -s tests -p test_widget.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add widget.py tests/test_widget.py
git commit -m "feat: navigate through the clicked card's own TUI"
```

---

### Task 7: Подключение звуков к потоку событий

**Files:**
- Modify: `widget.py` (`AuroraWindow.__init__`, `AuroraWindow._drain_events`, `AuroraWindow._notify`)
- Modify: `tests/test_widget.py`

- [ ] **Step 1: Write the failing tests**

Добавь в `tests/test_widget.py` класс `SoundWiringTests`. Используй существующий helper создания `AuroraWindow(autostart=False)` из тестов навигации:

```python
    def test_event_signal_plays_matching_sound_for_session(self):
        app = self.make_app()
        app.sounds = mock.Mock()
        url = "http://127.0.0.1:1"
        app.events.put(
            (
                "event",
                url,
                {
                    "type": "form.created",
                    "data": {
                        "id": "form_1",
                        "sessionID": "ses_1",
                        "kind": "question",
                    },
                },
            )
        )
        app._drain_events()
        app.sounds.play.assert_called_once()
        self.assertEqual(app.sounds.play.call_args.args[:2], ("question", "ses_1"))

    def test_bootstrap_and_services_emit_no_sound(self):
        app = self.make_app()
        app.sounds = mock.Mock()
        app.events.put(("bootstrap", "http://127.0.0.1:1", ([], set(), {}, {})))
        app.events.put(("services", "", []))
        app._drain_events()
        app.sounds.play.assert_not_called()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `$env:QT_QPA_PLATFORM="offscreen"; python -m unittest discover -s tests -p test_widget.py -k SoundWiringTests -v`

Expected: FAIL, because `AuroraWindow` has no `sounds` player and the event branch only calls `_notify()`.

- [ ] **Step 3: Wire sounds into the event loop**

In `AuroraWindow.__init__`, create the player from the bundled assets next to `widget.py`:

```python
        sound_dir = Path(__file__).resolve().parent / "assets" / "sounds"
        self.sounds = SoundPlayer(
            {
                "question": str(sound_dir / "question.wav"),
                "completed": str(sound_dir / "completed.wav"),
            },
            lambda: self.muted,
            self.isActiveWindow,
        )
```

In the `elif kind == "event"` branch of `_drain_events`, replace `self._notify()` with signal-driven playback:

```python
                    signals = self.store.apply_event(server_url, payload)
                    if signals:
                        data = payload.get("data") or {}
                        session_id = str(
                            data.get("sessionID") or data.get("id") or ""
                        )
                        for signal in signals:
                            sound_kind = (
                                "question" if signal == "question" else "completed"
                            )
                            self.sounds.play(sound_kind, session_id)
```

Delete the old `_notify()` method and its call: `winsound.MessageBeep` must no longer be used. `SoundPlayer` already suppresses playback when muted or focused and debounces duplicates. Bootstrap and services messages never call `play`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `$env:QT_QPA_PLATFORM="offscreen"; python -m unittest discover -s tests -p "test_*.py" -v`

Expected: all Python tests PASS.

- [ ] **Step 5: Commit**

```bash
git add widget.py tests/test_widget.py
git commit -m "feat: play question and completion sounds from widget events"
```

---

### Task 8: Installer, docs, and final verification

**Files:**
- Verify: `Install-Widget.ps1` (already copies `assets` recursively); Modify: `tests/test_install_script.py`, `README.md`
- Modify: `docs/verification/live-2.4.2.md`

- [ ] **Step 1: Write the failing installer test**

Add to `tests/test_install_script.py`:

```python
    def test_runtime_sounds_are_copied(self):
        with tempfile.TemporaryDirectory() as source, tempfile.TemporaryDirectory() as target:
            sounds = pathlib.Path(source) / "assets" / "sounds"
            sounds.mkdir(parents=True)
            (sounds / "question.wav").write_bytes(b"RIFF")
            (sounds / "completed.wav").write_bytes(b"RIFF")
            self.run_installer(source, target)
            copied = pathlib.Path(target) / "assets" / "sounds"
            self.assertTrue((copied / "question.wav").exists())
            self.assertTrue((copied / "completed.wav").exists())
```

Use the existing `run_installer` helper or add one that invokes `Install-Widget.ps1` with `-Source` and `-ConfigRoot` pointing at temp directories.

- [ ] **Step 2: Run tests to verify they fail**

Run: `$env:QT_QPA_PLATFORM="offscreen"; python -m unittest discover -s tests -p test_install_script.py`
Expected: PASS already, because `Copy-Runtime` in `Install-Widget.ps1` copies the whole `assets` directory recursively, which includes `assets/sounds/*.wav`. If this test fails for an unrelated reason, fix the test rather than the installer.

- [ ] **Step 3: Verify the existing installer path**

Do not add a second WAV copy rule. Read `Copy-Runtime` and confirm that `assets` is copied recursively to the runtime; change `Install-Widget.ps1` only if that recursive copy is absent. This avoids two sources of truth for asset deployment.

- [ ] **Step 4: Update README**

Add a short Russian section describing: open chats come from registered TUI sessions, drop-down shows only active/waiting subagents, `?` means question, two sounds, mute/focus suppression, and that each TUI needs one restart after plugin installation.

- [ ] **Step 5: Run full verification**

Run:

```bash
$env:QT_QPA_PLATFORM="offscreen"; python -m unittest discover -s tests
npm test --prefix plugin
python -m py_compile widget.py
git diff --check
```

Expected: all Python tests PASS, plugin tests PASS, py_compile clean, diff check clean.

- [ ] **Step 6: Commit**

```bash
git add Install-Widget.ps1 tests/test_install_script.py README.md docs/verification/live-2.4.2.md
git commit -m "docs: verify open chats questions and sounds"
```

---

## Self-Review Checklist (agent uses, not committed steps)

1. Spec coverage: open chats from TUI → Task 4; drop-down → Task 5; question icon → Tasks 1–2; sounds → Tasks 3, 7 and 8; privacy → Tasks 1, 3, 7, 8; installer → Task 8.
2. Placeholder scan: no unfilled markers, deferred work, or copied-step references remain.
3. Type consistency: `NavigationSnapshot.tui_instance_id`, `SessionStore.visible_rows(tui_roots)`, `SoundPlayer.play(kind, session_id, now)` are used with the same names in every task.
