# Дизайн: Pin для Aurora Widget

Дата: 2026-12-03

## Цель

Добавить кнопку `Pin`, которая прикрепляет виджет к ближайшей из восьми
опорных точек текущего монитора: четырём углам и четырём центрам сторон.
Закрепление должно корректно работать на нескольких мониторах, включая
мониторы с отрицательными координатами.

## Пользовательский контракт

- В header появляется кнопка `Pin`.
- При нажатии виджет:
  1. определяет монитор, содержащий центр окна;
  2. получает его `QScreen.availableGeometry()`;
  3. вычисляет 8 anchors с учётом размеров окна;
  4. выбирает ближайшую anchor к текущей позиции окна;
  5. перемещается к ней и включает pinned mode.
- Anchors:
  - верхний левый угол;
  - верхний центр;
  - верхний правый угол;
  - правый центр;
  - нижний правый угол;
  - нижний центр;
  - нижний левый угол;
  - левый центр.
- При равном расстоянии используется детерминированный порядок anchors.
- Повторное нажатие кнопки снимает pinned mode и оставляет окно на текущей
  позиции.
- Ручной drag не снимает pinned mode автоматически.

## Multi-monitor behavior

- Целевой монитор определяется по центру окна.
- Если центр находится ровно на границе экранов, сохраняется текущий экран,
  если он всё ещё доступен; иначе используется детерминированный выбор.
- Используется `QScreen.availableGeometry()`, поэтому taskbar и dock area не
  перекрываются.
- Поддерживаются virtual-desktop координаты, включая отрицательные X/Y.
- При изменении `availableGeometry`, добавлении или удалении экрана pinned
  виджет повторно snap’ается к ближайшей anchor целевого доступного экрана.
- Если исходный экран исчез, выбирается экран, содержащий текущий центр;
  fallback — primary screen.
- Никакие новые терминалы, TUI routes или plugin metadata не создаются.

## Runtime architecture

- `pinned` — локальное состояние `AuroraWindow`; plugin и OpenCode API не
  меняются.
- Anchor calculation — чистая функция, принимающая window size, screen
  geometry и current top-left, возвращающая выбранную geometry.
- Screen signal connections принадлежат окну и отключаются при закрытии.
- Pin button — обычный header button; он не является drag target и не вызывает
  navigation.
- Pinned repositioning не конфликтует с:
  - active drag gesture;
  - обычным ручным drag;
  - double-click cancellation;
  - сохранением maximized/fullscreen;
  - card click/dropdown behavior;
  - notification sounds and render ordering.
- Во время активного drag автоматический snap временно не выполняется.

## Privacy

Фича не добавляет логи, диагностику или snapshot-поля. Не сохраняются и не
выводятся prompts, responses, tool payloads, secrets, environment values,
session/TUI IDs, PIDs или полные пути.

## Testing

### Pure geometry tests

- Один монитор и все 8 anchors.
- Разные размеры виджета и рабочей области.
- Taskbar через `availableGeometry`.
- Второй монитор с отрицательными координатами.
- Окно, пересекающее два монитора: выбор по центру.
- Равные расстояния: стабильный tie-break.
- Исчезнувший целевой экран и fallback.

### Qt tests

- Pin сразу перемещает окно к ближайшей anchor.
- Повторный Pin снимает режим.
- Изменение screen available geometry повторно прикрепляет окно.
- Добавление/удаление screen не вызывает crash и выбирает fallback.
- Обычный drag сохраняется.
- Double-click не двигает окно.
- Pin button не запускает navigation и не двигает окно через drag tracker.
- Active drag блокирует автоматический snap до завершения gesture.

### Verification

- Targeted geometry/Qt tests.
- Полный Python suite с `QT_QPA_PLATFORM=offscreen`.
- `compileall` и `git diff --check`.
- Live acceptance на одном и двух мониторах без записи идентификаторов и
  путей.
