# Open TUI Tabs, Fast Navigation, and Notification Ordering Plan

> **Статус:** продолжение плана `2026-12-01-tui-idle-visibility-and-header-drag.md`.
> Tasks 1–2 исходного плана завершены в коммитах до `f7c40a0`. Этот документ
> заменяет его Tasks 3–5 и исполняется последовательно через
> Subagent-Driven Development с отдельными spec- и quality-review.

**Goal:** показывать все открытые session tabs зарегистрированных TUI, сохранять
закрытую busy-сессию до idle, обновлять визуал раньше звука и убрать PowerShell
из click-to-focus пути.

**Source of truth:** `docs/superpowers/specs/2026-11-30-aurora-open-chats-design.md`
в редакции коммита `1f57cb7`.

**Privacy:** в registry, RPC, тестовые fixtures, diagnostics и verification
попадают только routing metadata и агрегаты. Не записывать prompts, responses,
tool payloads, secrets, environment values, реальные ID/PID и полные пути.

---

## Task 3: Расширить plugin contract полем `openSessionIDs`

**Files:**
- `plugin/src/tui.ts`
- `plugin/src/registry.ts`
- `plugin/src/rpc.ts`
- `plugin/src/index.ts`
- `plugin/test/registry.test.ts`
- `plugin/test/rpc-contract.test.ts`
- при необходимости новый чистый helper и его test

1. Сначала добавить RED-тесты:
   - registration и heartbeat принимают `openSessionIDs`;
   - schema требует массив непустых строк, запрещает лишние/content-поля;
   - список дедуплицируется, копируется и не отдаёт mutable registry state;
   - tabs-enabled использует `context.ui.tabs.list()`, включая текущую вкладку;
   - tabs-disabled fallback содержит только `currentSessionID`;
   - пустой route даёт пустой список;
   - закрытие вкладки отражается в следующем heartbeat.
2. Реализовать routing-only поле `readonly openSessionIDs: readonly string[]`.
   Нормализовать список в одном чистом helper: отфильтровать пустые значения,
   добавить current session, убрать дубликаты с устойчивым порядком.
3. `register` и каждый `heartbeat` должны отправлять актуальный снимок tabs.
   Не кешировать закрытые вкладки в plugin registry.
4. Не менять точный `selectSession`, directory validation, ACK и TTL.
5. Проверки:

   ```powershell
   npm test --prefix plugin
   git diff --check
   ```

6. Commit: `feat: report open TUI session tabs`.
7. Отдельно выполнить spec-review, затем quality-review; замечания исправлять
   новыми коммитами и повторять соответствующий gate.

## Task 4: Строить карточки по открытым вкладкам

**Files:**
- `widget.py`
- `tests/test_widget.py`
- `tests/test_qt_ui.py`

1. RED-тесты parser/store:
   - `OpenCodeClient.list_tuis()` читает `openSessionIDs`, безопасно обрабатывает
     старый plugin без поля как `[currentSessionID]`;
   - две вкладки одного TUI дают две top-level карточки;
   - одна вкладка в двух TUI даёт одну карточку и `tui_count == 2`;
   - открытая idle-вкладка остаётся;
   - закрытая idle-вкладка удаляется сразу;
   - закрытая busy/waiting-вкладка остаётся до первого idle и затем удаляется;
   - active session, никогда не входившая в `openSessionIDs`, не становится root;
   - новая вкладка до REST metadata получает нейтральный placeholder без ID/пути
     в title;
   - временный `tuis_error` не удаляет последний валидный снимок.
2. Добавить immutable `open_session_ids` в Python `TuiRegistration`.
   Сохранить fallback совместимости только для старого ответа plugin.
3. Централизовать ownership:
   - roots = union `(server, open_session_ids)`;
   - owner count считается по TUI, содержащим session ID;
   - navigation выбирает TUI-владельца вкладки, предпочитая владельца с
     `current_session_id == target`;
   - fallback остаётся ограничен тем же server/normalized directory.
4. Для закрытой busy/waiting-сессии хранить только ephemeral retention marker.
   Он создаётся только для ранее открытого root, удаляется на idle и не
   переживает restart. Не вводить часовую/историческую retention.
5. `ensure_tui_roots()` создаёт placeholder для каждого open ID. Full directory
   допустим только во внутреннем routing state, но не в card title/snapshot.
6. Qt-тест подтверждает сохранение объекта карточки через busy→idle для открытой
   вкладки и lifecycle закрытой busy-вкладки.
7. Проверки:

   ```powershell
   $env:QT_QPA_PLATFORM = "offscreen"
   $HOME\.config\opencode\widget\.venv\Scripts\python.exe -m unittest -v tests.test_widget tests.test_qt_ui
   $HOME\.config\opencode\widget\.venv\Scripts\python.exe -m compileall -q widget.py tests
   git diff --check
   ```

8. Commit: `feat: show every open TUI session tab`.
9. Spec-review, затем quality-review.

## Task 5: Убрать subprocess из click-to-focus пути

**Files:**
- `widget.py`
- `tests/test_widget.py`

1. RED-тесты должны доказать:
   - `_perform_navigation()`/его resolver не вызывает `_run_hidden`,
     PowerShell, CIM или WMI;
   - быстрый snapshot всё ещё находит terminal ancestor по PID/PPID/name;
   - route rejection не фокусирует окно и не сообщает ложный успех;
   - maximized/fullscreen сохраняется;
   - discovery, которому действительно нужна command line, не сломан.
2. Разделить process APIs:
   - fast Toolhelp metadata: PID, parent PID, executable name;
   - optional command-line enrichment только для service discovery.
3. Navigation resolver использует только fast snapshot + `list_windows()`.
   Не добавлять постоянный HWND cache и не фокусировать до подтверждённого
   `selectSession`.
4. Добавить privacy-safe benchmark/probe, проверяющий отсутствие subprocess;
   timing не должен быть жёстким unit-test assertion.
5. Проверки: navigation test classes, полный Python suite, compileall,
   `git diff --check`.
6. Commit: `perf: remove PowerShell from widget navigation`.
7. Spec-review, затем quality-review.

## Task 6: Рисовать новое состояние раньше звука

**Files:**
- `widget.py`
- `tests/test_widget.py`
- `tests/test_qt_ui.py`

1. RED-тесты для question и completed отдельно:
   - `_drain_events()` применяет событие и вызывает `_render()` до scheduling;
   - звук ещё не сыгран при возврате из drain;
   - callback следующего Qt turn играет ровно один ожидаемый звук;
   - порядок нескольких сигналов детерминирован;
   - bootstrap/reconnect/duplicate по-прежнему молчат;
   - mute и per-`(session, kind)` debounce 750 ms сохраняются.
2. Во время drain собирать ordered notification intents без вызова
   `SoundPlayer.play()`.
3. После единственного `_render()` поставить один callback через
   `QTimer.singleShot(0, ...)`; callback воспроизводит собранные intents.
   Не захватывать content payloads и не логировать IDs/пути.
4. Предотвратить потерю/дублирование intents при нескольких drain до callback.
5. Проверки: `SoundWiringTests`, `SoundPlayerTests`, релевантные Qt tests,
   полный Python suite, compileall, diff check.
6. Commit: `fix: render widget state before notification sounds`.
7. Spec-review, затем quality-review.

## Task 7: Документация, полная проверка и deployment

**Files:**
- `README.md`
- `tests/test_install_script.py`
- `docs/verification/live-2.4.2.md`
- runtime/plugin copies через `Install-Widget.ps1`

1. TDD documentation contract:
   - README описывает `openSessionIDs`, tabs-disabled fallback, closed-busy
     retention до idle, отсутствие истории;
   - focus не suppresses sound, visual precedes both sounds;
   - click navigation не запускает PowerShell и не создаёт terminal;
   - старые формулировки «только текущая сессия» отвергаются.
2. Исправить устаревшие historical verification references к focus-suppression
   tests, не переписывая прошлые результаты как будто они были новыми.
3. Полная automated verification:

   ```powershell
   $env:QT_QPA_PLATFORM = "offscreen"
   $HOME\.config\opencode\widget\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
   npm test --prefix plugin
   $HOME\.config\opencode\widget\.venv\Scripts\python.exe -m compileall -q widget.py tests
   git diff --check
   git status --short
   ```

4. Финальный review диапазона `c04cd65..HEAD` против актуальной spec.
5. Установить reviewed widget и обе plugin halves штатным installer flow.
   Перезагрузить plugin в живых TUI без создания новых терминалов.
6. Live acceptance без записи идентификаторов:
   - минимум две tabs одного TUI дают две карточки;
   - общая tab двух TUI дедуплицируется счётчиком;
   - open idle остаётся, closed idle исчезает, closed busy остаётся до idle;
   - question/completed icon виден раньше звука;
   - click focus не запускает subprocess и заметная ~0.45 s задержка исчезла;
   - route точный, PID неизменён, maximized/fullscreen сохранён;
   - dropdown содержит только active/waiting descendants;
   - double-click не двигает окно, ordinary drag работает.
7. В verification записывать только boolean outcomes, test counts и
   агрегированные timings. Commit: `docs: verify open TUI tab behavior`.
8. Push commits в существующий Draft PR, после всех PASS перевести PR из draft
   в ready-for-review и предоставить пользователю финальную ссылку.
