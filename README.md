# OpenCode Widget

A compact, always-on-top Windows widget for monitoring active OpenCode sessions
and subagents in real time. It shows a session tree, animates busy states, and
can switch an existing OpenCode TUI to an exact child session.

![Python](https://img.shields.io/badge/Python-3.10%2B-blue)
![Platform](https://img.shields.io/badge/platform-Windows-0078D4)

## Features

- Discovers the OpenCode v2 background service and compatible standalone servers.
- Restores active sessions, running tools, pending permissions, and subagents.
- Follows `/api/event` through SSE and reconnects automatically.
- Shows busy, permission/retry, idle, and error states with 52 px persistent
  cards and a 28 px animated status ring.
- Uses PySide6 with inline SVG icons; no emoji or color-only status indicators.
- Renders child sessions as a tree beneath their root session.
- Requests an acknowledged RPC route change so a click selects the exact child
  in the terminal that owns it.
- Plays local Windows notification sounds when a question is waiting and when
  work completes.
- Supports mute, hover feedback, click-to-focus, and drag-to-move.

## Pin окна

- Кнопка **Pin** прикрепляет окно к ближайшей из восьми опорных точек: четырём
  углам и четырём сторонам экрана.
- Целевой монитор определяется по центру окна. Используется его доступная
  рабочая область, поэтому панель задач не перекрывается.
- Поддерживаются вторичные мониторы и отрицательные виртуальные координаты.
- Закрепление сохраняется при изменении геометрии экрана или рабочей области:
  закреплённое окно повторно прикрепляется к ближайшей точке.
- Повторное нажатие **Pin** снимает закрепление и оставляет окно на текущем
  месте. Обычное ручное перетаскивание не снимает закрепление автоматически.
- Плагин, сессии и терминалы не меняют поведения из-за Pin.
- Маршрутизация и точный переход не меняются из-за Pin.

## Requirements

- Windows 10 or Windows 11.
- Python 3.10+ for the installer. The widget itself runs in its own virtual
  environment with `PySide6>=6.8,<7`.
- Node.js 22.18+ for the local OpenCode plugin package.
- OpenCode v2. The implementation is validated against OpenCode `2.4.2`.
- A running OpenCode background service. Current OpenCode starts this
  automatically; its default Windows address is typically
  `http://127.0.0.1:28894`.

Check the local setup:

```powershell
opencode --version
opencode service status
python --version
node --version
```

## Install

Run the installer from a copy of this repository:

```powershell
powershell -ExecutionPolicy Bypass -File .\Install-Widget.ps1
```

The installer:

1. copies `widget.py`, `start_widget.bat`, `requirements.txt`, `assets`, and
   `plugin` into `%USERPROFILE%\.config\opencode\widget`;
2. creates a private `.venv` and installs the pinned-compatible PySide6
   requirement into it;
3. adds that installed `plugin` directory to the global OpenCode `plugins`
   array without removing any existing plugin entries;
4. keeps a timestamped backup (`opencode.json.bak.<timestamp>` or
   `opencode.jsonc.bak.<timestamp>`) whenever it edits configuration;
5. restarts the OpenCode service when the `opencode` CLI is available;
6. is safe to run again: existing plugins stay intact and the local plugin is
   not duplicated.

The batch launcher uses the private environment's `pythonw.exe`; if that
environment is missing, it falls back to an installed GUI Python launcher. No
console window is left open.

### One-time TUI restart

The service restart loads the server half of the plugin. Each already-open TUI
also needs **one restart** to load the TUI half and register itself. Restart each existing TUI once after installation; new TUIs pick the plugin up automatically.

## Exact-switch fallback

Clicking a card targets the TUI that owns that card: the widget asks the
`aurora-navigation` RPC for an acknowledged route change in that specific
`tuiInstanceID` and then focuses the same terminal process. When the plugin is
not loaded, that TUI has gone, or the RPC is refused, the widget deliberately
does **not** guess: it may focus the terminal by the last known PID, but shows
the neutral `Точный переход недоступен` and never claims a child was selected.
An acknowledged exact switch shows `Точный переход выполнен`. If window
activation itself fails, the same neutral failure message is shown without the
internal error text.

## Открытые чаты, вопросы и звуки

- Открытые чаты строятся только по текущим сессиям живых зарегистрированных
  TUI (`listTuis`, отдельный опрос каждые 5 с): каждая валидная строка
  `openSessionIDs` становится корневой карточкой, включая текущую вкладку.
  Если режим session tabs отключён, `openSessionIDs` содержит только
  `currentSessionID` (совместимый fallback). Активные сессии без TUI не
  становятся верхнеуровневыми карточками. Карточка открытой idle-сессии
  остаётся видимой; закрытая idle-сессия удаляется сразу, а закрытая
  busy/waiting-сессия сохраняется до первого idle и затем удаляется. Часовой
  retention, история и список недавних чатов не используются. Статусы
  подключения хранятся отдельно для каждого сервера. Если сервер исчез, его
  воркеры, клиент, sticky-статус и корневые карточки удаляются; запоздавшие
  события этого сервера игнорируются. Каждая активация получает непрозрачный
  generation-токен: события предыдущей генерации того же URL отбрасываются
  даже после повторного обнаружения, а новые воркеры получают новый токен.
- `currentSessionID` отмечает выбранную вкладку и используется для точного
  маршрута, но не ограничивает список карточек. Вторая, не текущая, открытая
  вкладка также видима как корневая карточка.
- Раскрывающийся список показывает только активных и ожидающих
  (active/waiting) субагентов: работа, вопрос, permission/retry и сессии,
  открытые в TUI. Завершённые idle-записи скрываются.
- Символ `?` означает ожидающий вопрос; карточка показывает «ожидает ответа» и таймер ожидания. Приоритет статусов: `question`, `permission`, `retry`, `busy`, `error`, `idle`; текст вопроса и ответы не сохраняются.
- `question.wav` играет при появлении вопроса, `completed.wav` — один раз после
  завершения реальной работы, то есть перехода `busy` → `idle`. Звуки относятся
  только к открытым чатам.
- Звук подавляется при `mute`; фокус окна виджета звук не подавляет. Повторные
  события подавляются debounce 750 мс отдельно для каждой пары «сессия/тип
  звука». Пути к WAV-файлам не попадают в диагностику.
- Сначала применяются события и обновляются карточки, состояние и иконки, затем на
  следующем цикле Qt воспроизводятся оба звука (`question.wav` и
  `completed.wav`); визуал всегда виден раньше звука.
- Каждый уже открытый TUI требует однократного перезапуска после установки
  плагина; новые TUI подхватывают плагин автоматически.

Клик по карточке использует только быстрый Win32-поиск окна: он не запускает
PowerShell, `subprocess`, CIM/WMI и не создаёт новый терминал. Двойной клик по
заголовку ничего не делает и не перемещает окно; обычное перетаскивание за
заголовок, логотип или header по-прежнему работает.

## Privacy

- Basic-auth credentials stay in memory. The widget never logs them, never
  reads them from disk for display, and the installer does not print
  configuration contents.
- SSE events are reduced immediately to routing and status metadata needed for
  display/navigation; prompts, tool payloads, and permission resources are
  dropped before they reach the queue.
- Responses, environment variables, and conversation content are never logged
  or stored.
- The plugin keeps only in-memory routing metadata: TUI instance ID, process
  ID, location directory, current session ID, and heartbeat time.
- `--probe` and `--dump-state` print only service and routing diagnostics, not
  conversation content.

## Run and diagnose

Launch the widget:

```powershell
& "$HOME\.config\opencode\widget\start_widget.bat"
```

Probe authenticated OpenCode servers:

```powershell
"$HOME\.config\opencode\widget\.venv\Scripts\python.exe" "$HOME\.config\opencode\widget\widget.py" --probe
```

Print a privacy-safe state snapshot:

```powershell
"$HOME\.config\opencode\widget\.venv\Scripts\python.exe" "$HOME\.config\opencode\widget\widget.py" --dump-state
```

The snapshot contains only routing/status fields, plus two privacy-safe fields:
`question` (a question is pending) and `tui_count` (registered TUIs on that
session). It never includes full paths, conversation content, credentials, or
answers.

Check the plugin RPC from a running service:

```powershell
opencode service status
```

A missing exact switch usually means the TUI half has not been restarted; see
[One-time TUI restart](#one-time-tui-restart).

### Headless tests

Set `QT_QPA_PLATFORM=offscreen` first so Qt tests can run without a display:

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
python -m unittest discover -s tests -v
python -m py_compile widget.py
npm test --prefix plugin
```

## Recommended OpenCode launcher

OpenCode v2 already exposes its background service, so no special port flag is needed. For more reliable click-to-focus matching, add this function to
your PowerShell profile:

```powershell
function ocw {
    param(
        [Parameter(ValueFromRemainingArguments = $true)]
        [string[]] $OpenCodeArgs
    )

    $directory = (Get-Location).Path
    $previousTitle = $Host.UI.RawUI.WindowTitle
    $Host.UI.RawUI.WindowTitle = "OpenCode | $directory"
    try {
        & opencode $directory @OpenCodeArgs
    }
    finally {
        $Host.UI.RawUI.WindowTitle = $previousTitle
    }
}
```

Then run `ocw` instead of `opencode`. Passing the absolute directory in the TUI
process command line gives the widget a deterministic project-to-process match.
Without this launcher the widget falls back to process ancestry and window-title
matching.

### Windows Terminal tabs

The Win32 API can reliably restore and focus the containing Windows Terminal
window. Windows Terminal does not expose a stable Win32 API for selecting an
arbitrary tab by its OpenCode session, so a specific tab cannot always be
selected. Separate terminal windows provide the most reliable behavior; exact
navigation still requires the plugin described above.

## Uninstall

1. Close the widget.
2. Remove the local plugin entry from your OpenCode `plugins` configuration. To
   revert the whole edit, restore the newest timestamped backup
   (`opencode.json.bak.*` or `opencode.jsonc.bak.*`) over the configuration file.
3. Delete `%USERPROFILE%\.config\opencode\widget`.
4. Restart the OpenCode service with `opencode service restart` and restart any
   open TUI once.

## API notes for OpenCode 2.4.2

The widget uses the authenticated v2 routes:

- `GET /api/info`
- `GET /api/session/active`
- `GET /api/session/:id`
- `GET /api/session/:id/message`
- `GET /api/session/:id/permission`
- `GET /api/event`
- `POST /api/rpc/aurora-navigation/:method`

HTTP Basic authentication always uses the username `opencode`; the local
service password comes from `~/.config/opencode/service.json`.

Legacy routes such as `/global/health`, `/session`, and `/session/status` are
not used.

## License

MIT
