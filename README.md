# OpenCode Widget

A compact, always-on-top Windows widget for monitoring active OpenCode sessions
and subagents in real time.

![Python](https://img.shields.io/badge/Python-3.10%2B-blue)
![Platform](https://img.shields.io/badge/platform-Windows-0078D4)

## Features

- Discovers the OpenCode v2 background service and compatible standalone servers.
- Restores active sessions, running tools, pending permissions, and subagents.
- Follows `/api/event` through SSE and reconnects automatically.
- Shows busy, permission/retry, idle, and error states with run timers.
- Uses flicker-free persistent cards and a circular animated busy indicator.
- Plays a Windows notification sound when work completes or needs permission.
- Supports mute, hover feedback, click-to-focus, and drag-to-move.
- Uses only the Python standard library (`tkinter`, `urllib`, `ctypes`,
  `subprocess`, and `winsound`). `psutil` is not required.
- Does not retain prompts, responses, tool arguments, tool output, environment
  variables, or secrets.

## Requirements

- Windows 10 or Windows 11.
- Python 3.10+ with `tkinter`.
- OpenCode v2. The implementation is validated against OpenCode `2.4.2`.
- A running OpenCode background service. Current OpenCode starts this
  automatically; its default Windows address is typically
  `http://127.0.0.1:28894`.

Check the local setup:

```powershell
opencode --version
opencode service status
python -c "import tkinter; print(tkinter.TkVersion)"
```

## Install

```powershell
$destination = Join-Path $HOME ".config\opencode\widget"
New-Item -ItemType Directory -Force $destination | Out-Null
Copy-Item .\widget.py, .\start_widget.bat $destination -Force
& (Join-Path $destination "start_widget.bat")
```

The batch file uses `pyw.exe` or `pythonw.exe`, so no extra console window is
left open.

## Run and diagnose

Launch the widget:

```powershell
& "$HOME\.config\opencode\widget\start_widget.bat"
```

Probe authenticated OpenCode servers:

```powershell
python "$HOME\.config\opencode\widget\widget.py" --probe
```

Print a privacy-safe state snapshot:

```powershell
python "$HOME\.config\opencode\widget\widget.py" --dump-state
```

The snapshot contains only server port, session ID, project basename, state,
tool name, and parent session ID.

## Recommended OpenCode launcher

OpenCode v2 already exposes its background service, so no special “open port”
flag is needed. For more reliable click-to-focus matching, add this function to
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
matching. If several indistinguishable OpenCode clients exist, it deliberately
does not focus a random terminal.

### Windows Terminal tabs

The Win32 API can reliably restore and focus the containing Windows Terminal
window. Windows Terminal does not expose a stable Win32 API for selecting an
arbitrary tab by its OpenCode session, so a specific tab cannot always be
selected. Separate terminal windows provide the most reliable behavior.

## Tests

```powershell
python -m unittest discover -s tests -v
python -m py_compile widget.py
python widget.py --probe
python widget.py --dump-state
```

## API notes for OpenCode 2.4.2

The widget uses the authenticated v2 routes:

- `GET /api/info`
- `GET /api/session/active`
- `GET /api/session/:id`
- `GET /api/session/:id/message`
- `GET /api/session/:id/permission`
- `GET /api/event`

HTTP Basic authentication always uses the username `opencode`; the local
service password comes from `~/.config/opencode/service.json`.

Legacy routes such as `/global/health`, `/session`, and `/session/status` are
not used.

## License

MIT
