"""Minimal Windows desktop widget for monitoring OpenCode sessions.

The runtime intentionally depends only on the Python standard library.  Event
payloads are reduced to identifiers, statuses and tool names as soon as they
enter the process; prompts, tool arguments and tool output are never retained.
"""

from __future__ import annotations

import argparse
import base64
import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time
from typing import Any, Iterable
import urllib.error
import urllib.parse
import urllib.request

try:
    import tkinter as tk
    from tkinter import font as tkfont
except ImportError:  # pragma: no cover - Windows Python normally includes Tk
    tk = None
    tkfont = None

try:
    import winsound
except ImportError:  # pragma: no cover - keeps non-Windows test imports useful
    winsound = None


APP_NAME = "OpenCode Widget"
BACKGROUND = "#161618"
PANEL = "#1d1d20"
BORDER = "#34343a"
TEXT = "#ececf1"
MUTED_TEXT = "#92929c"
HOVER = "#29292f"
FLASH = "#3a3521"
STATUS_COLORS = {
    "busy": "#56d77a",
    "permission": "#e7b955",
    "retry": "#e7b955",
    "idle": "#7189ad",
    "error": "#e56868",
}
TERMINAL_NAMES = {
    "windowsterminal.exe",
    "pwsh.exe",
    "powershell.exe",
    "cmd.exe",
    "code.exe",
    "cursor.exe",
}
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
}


def parse_service_status(output: str) -> str | None:
    """Return a safe loopback service URL from ``opencode service status``."""
    match = re.search(r"http://(?:127\.0\.0\.1|localhost|\[::1\]):\d+", output)
    return match.group(0).rstrip("/") if match else None


def basic_auth_header(password: str) -> str:
    token = base64.b64encode(f"opencode:{password}".encode("utf-8")).decode("ascii")
    return f"Basic {token}"


def parse_sse_line(line: str) -> dict[str, Any] | None:
    if not line.startswith("data:"):
        return None
    try:
        value = json.loads(line[5:].strip())
    except (ValueError, TypeError):
        return None
    if not isinstance(value, dict) or not isinstance(value.get("type"), str):
        return None
    return value


def reduce_event(event: dict[str, Any]) -> dict[str, Any] | None:
    """Drop content-bearing fields before an SSE event enters the app queue."""
    event_type = event.get("type")
    data = event.get("data")
    if event_type not in ALLOWED_EVENTS or not isinstance(data, dict):
        return None
    allowed_fields = {
        "session.status": {"sessionID", "status"},
        "session.created": {"id", "sessionID", "title", "parentID", "location"},
        "session.updated": {"id", "sessionID", "title", "parentID", "location"},
        "session.error": {"sessionID"},
        "permission.asked": {"id", "requestID", "sessionID"},
        "permission.replied": {"id", "requestID", "sessionID", "reply"},
        "session.tool.input.started": {"sessionID", "id", "name"},
        "session.tool.success": {"sessionID", "id"},
        "session.tool.failed": {"sessionID", "id"},
    }
    reduced = {
        key: value
        for key, value in data.items()
        if key in allowed_fields[event_type]
    }
    return {"type": event_type, "data": reduced}


def format_duration(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


@dataclass(frozen=True)
class IndicatorVisual:
    color: str
    symbol: str
    animated: bool


def indicator_visual(status: str) -> IndicatorVisual:
    symbols = {
        "idle": "✓",
        "permission": "!",
        "retry": "!",
        "error": "×",
    }
    return IndicatorVisual(
        STATUS_COLORS.get(status, MUTED_TEXT),
        symbols.get(status, ""),
        status == "busy",
    )


@dataclass(frozen=True)
class KeyReconciliation:
    reused: tuple[Any, ...]
    added: tuple[Any, ...]
    removed: tuple[Any, ...]


def reconcile_keys(
    existing: Iterable[Any], requested: Iterable[Any]
) -> KeyReconciliation:
    existing_tuple = tuple(existing)
    requested_tuple = tuple(requested)
    existing_set = set(existing_tuple)
    requested_set = set(requested_tuple)
    return KeyReconciliation(
        reused=tuple(key for key in requested_tuple if key in existing_set),
        added=tuple(key for key in requested_tuple if key not in existing_set),
        removed=tuple(key for key in existing_tuple if key not in requested_set),
    )


class DragTracker:
    def __init__(self, threshold: int = 4) -> None:
        self.threshold = threshold
        self.start_pointer = (0, 0)
        self.start_window = (0, 0)
        self.dragged = False

    def press(self, pointer_x: int, pointer_y: int, window_x: int, window_y: int) -> None:
        self.start_pointer = (pointer_x, pointer_y)
        self.start_window = (window_x, window_y)
        self.dragged = False

    def move(self, pointer_x: int, pointer_y: int) -> bool:
        dx = pointer_x - self.start_pointer[0]
        dy = pointer_y - self.start_pointer[1]
        if max(abs(dx), abs(dy)) > self.threshold:
            self.dragged = True
        return self.dragged

    def window_position(self, pointer_x: int, pointer_y: int) -> tuple[int, int]:
        return (
            self.start_window[0] + pointer_x - self.start_pointer[0],
            self.start_window[1] + pointer_y - self.start_pointer[1],
        )


@dataclass(frozen=True)
class ProcessInfo:
    pid: int
    parent_pid: int
    name: str
    command_line: str = ""


def _normalized_windows_path(value: str) -> str:
    return os.path.normcase(os.path.normpath(value)).rstrip("\\/")


def choose_tui_process(
    processes: Iterable[ProcessInfo], directory: str
) -> ProcessInfo | None:
    candidates = [
        process
        for process in processes
        if process.name.lower() == "opencode.exe"
        and "serve --service" not in process.command_line.lower()
        and " serve " not in f" {process.command_line.lower()} "
    ]
    wanted = _normalized_windows_path(directory)
    exact = [
        process
        for process in candidates
        if wanted and wanted in _normalized_windows_path(process.command_line)
    ]
    if len(exact) == 1:
        return exact[0]
    if len(candidates) == 1:
        return candidates[0]
    return None


@dataclass
class SessionState:
    server_url: str
    session_id: str
    title: str = "OpenCode session"
    directory: str = ""
    parent_id: str | None = None
    active: bool = False
    retrying: bool = False
    error: bool = False
    run_started: float | None = None
    last_active: float = 0.0
    highlight_until: float = 0.0
    pending_permissions: set[str] = field(default_factory=set)
    tools: dict[str, tuple[str, float]] = field(default_factory=dict)

    @property
    def status(self) -> str:
        if self.error:
            return "error"
        if self.pending_permissions:
            return "permission"
        if self.retrying:
            return "retry"
        if self.active or self.tools:
            return "busy"
        return "idle"

    @property
    def tool_name(self) -> str | None:
        if not self.tools:
            return None
        return max(self.tools.values(), key=lambda value: value[1])[0]


@dataclass(frozen=True)
class DisplayRow:
    state: SessionState
    depth: int

    @property
    def session_id(self) -> str:
        return self.state.session_id


def _milliseconds_to_seconds(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number / 1000.0


class SessionStore:
    """UI-thread-owned state reduced from REST snapshots and whitelisted events."""

    def __init__(self, retention_seconds: int = 120) -> None:
        self.retention_seconds = retention_seconds
        self._sessions: dict[tuple[str, str], SessionState] = {}

    def get(self, server_url: str, session_id: str) -> SessionState:
        return self._sessions[(server_url, session_id)]

    def _ensure(self, server_url: str, session_id: str) -> SessionState:
        key = (server_url, session_id)
        if key not in self._sessions:
            self._sessions[key] = SessionState(server_url, session_id)
        return self._sessions[key]

    def bootstrap(
        self,
        server_url: str,
        sessions: list[dict[str, Any]],
        active_ids: set[str],
        messages: dict[str, list[dict[str, Any]]],
        permissions: dict[str, list[dict[str, Any]]],
    ) -> None:
        now = time.time()
        seen: set[str] = set()
        for raw in sessions:
            session_id = str(raw.get("id", ""))
            if not session_id:
                continue
            seen.add(session_id)
            state = self._ensure(server_url, session_id)
            state.title = str(raw.get("title") or state.title)
            location = raw.get("location") or {}
            if isinstance(location, dict):
                state.directory = str(location.get("directory") or state.directory)
            parent_id = raw.get("parentID")
            state.parent_id = str(parent_id) if parent_id else None
            was_active = state.active
            state.active = session_id in active_ids
            state.retrying = False
            if state.active:
                state.error = False
                busy = _milliseconds_to_seconds((raw.get("time") or {}).get("busy"))
                state.run_started = busy or state.run_started or now
                state.last_active = now
            elif was_active:
                state.last_active = now

            state.tools.clear()
            for message in messages.get(session_id, []):
                content = message.get("content") or []
                if not isinstance(content, list):
                    continue
                for part in content:
                    if not isinstance(part, dict) or part.get("type") != "tool":
                        continue
                    tool_state = part.get("state") or {}
                    if tool_state.get("status") != "running":
                        continue
                    call_id = str(part.get("id") or "")
                    name = str(part.get("name") or "tool")
                    timing = part.get("time") or {}
                    started = (
                        _milliseconds_to_seconds(timing.get("ran"))
                        or _milliseconds_to_seconds(timing.get("created"))
                        or now
                    )
                    if call_id:
                        state.tools[call_id] = (name, started)

            state.pending_permissions = {
                str(item.get("id"))
                for item in permissions.get(session_id, [])
                if isinstance(item, dict) and item.get("id")
            }

        for (url, session_id), state in self._sessions.items():
            if url == server_url and session_id not in seen and state.active:
                state.active = False
                state.last_active = now

    def apply_event(self, server_url: str, event: dict[str, Any]) -> set[str]:
        event_type = event.get("type")
        if event_type not in ALLOWED_EVENTS:
            return set()
        data = event.get("data")
        if not isinstance(data, dict):
            return set()
        session_id = data.get("sessionID") or data.get("id")
        if not session_id or (
            event_type in {"session.created", "session.updated"} and "sessionID" not in data
        ):
            session_id = data.get("id")
        if not session_id:
            return set()
        state = self._ensure(server_url, str(session_id))
        now = time.time()
        signals: set[str] = set()

        if event_type in {"session.created", "session.updated"}:
            state.title = str(data.get("title") or state.title)
            parent_id = data.get("parentID")
            if parent_id:
                state.parent_id = str(parent_id)
            location = data.get("location") or event.get("location") or {}
            if isinstance(location, dict):
                state.directory = str(location.get("directory") or state.directory)
            return signals

        if event_type == "session.status":
            raw_status = data.get("status") or {}
            status = raw_status.get("type") if isinstance(raw_status, dict) else raw_status
            was_busy = state.status == "busy"
            if status == "busy":
                state.active = True
                state.retrying = False
                state.error = False
                state.run_started = state.run_started or now
                state.last_active = now
            elif status == "idle":
                state.active = False
                state.retrying = False
                state.tools.clear()
                state.last_active = now
                if was_busy:
                    state.highlight_until = now + 2.0
                    signals.add("completed")
            elif status == "retry":
                state.active = True
                state.retrying = True
                state.last_active = now
            return signals

        if event_type == "permission.asked":
            request_id = data.get("id") or data.get("requestID")
            if request_id and str(request_id) not in state.pending_permissions:
                state.pending_permissions.add(str(request_id))
                state.highlight_until = now + 2.0
                signals.add("permission")
            state.last_active = now
        elif event_type == "permission.replied":
            request_id = data.get("requestID") or data.get("id")
            if request_id:
                state.pending_permissions.discard(str(request_id))
        elif event_type == "session.tool.input.started":
            call_id = data.get("id")
            if call_id:
                state.tools[str(call_id)] = (str(data.get("name") or "tool"), now)
            state.active = True
            state.error = False
            state.last_active = now
            state.run_started = state.run_started or now
        elif event_type in {"session.tool.success", "session.tool.failed"}:
            call_id = data.get("id")
            if call_id:
                state.tools.pop(str(call_id), None)
            if event_type == "session.tool.failed":
                state.error = True
                state.highlight_until = now + 2.0
        elif event_type == "session.error":
            state.error = True
            state.active = False
            state.highlight_until = now + 2.0
        return signals

    def visible_rows(self, now: float | None = None) -> list[DisplayRow]:
        now = time.time() if now is None else now
        visible: set[tuple[str, str]] = set()
        for key, state in self._sessions.items():
            if (
                state.status != "idle"
                or (state.last_active and now - state.last_active <= self.retention_seconds)
            ):
                visible.add(key)
                parent_id = state.parent_id
                while parent_id:
                    parent_key = (state.server_url, parent_id)
                    parent = self._sessions.get(parent_key)
                    if not parent:
                        break
                    visible.add(parent_key)
                    parent_id = parent.parent_id

        children: dict[tuple[str, str], list[SessionState]] = {}
        roots: list[SessionState] = []
        for key in visible:
            state = self._sessions[key]
            parent_key = (state.server_url, state.parent_id or "")
            if state.parent_id and parent_key in visible:
                children.setdefault(parent_key, []).append(state)
            else:
                roots.append(state)

        rows: list[DisplayRow] = []

        def add(state: SessionState, depth: int) -> None:
            rows.append(DisplayRow(state, depth))
            key = (state.server_url, state.session_id)
            for child in sorted(children.get(key, []), key=lambda item: item.title.lower()):
                add(child, depth + 1)

        for root in sorted(roots, key=lambda item: (Path(item.directory).name.lower(), item.title.lower())):
            add(root, 0)
        return rows

    def safe_snapshot(self) -> list[dict[str, Any]]:
        result = []
        for row in self.visible_rows():
            state = row.state
            result.append(
                {
                    "server": urllib.parse.urlsplit(state.server_url).port,
                    "session": state.session_id,
                    "project": Path(state.directory).name if state.directory else "",
                    "status": state.status,
                    "tool": state.tool_name,
                    "parent": state.parent_id,
                }
            )
        return result


@dataclass(frozen=True)
class ServiceEndpoint:
    url: str
    password: str
    pid: int = 0
    version: str = ""


class OpenCodeClient:
    def __init__(self, endpoint: ServiceEndpoint) -> None:
        self.endpoint = endpoint

    def request(self, path: str, timeout: float = 5.0) -> urllib.response.addinfourl:
        request = urllib.request.Request(
            self.endpoint.url + path,
            headers={
                "Authorization": basic_auth_header(self.endpoint.password),
                "Accept": "application/json",
                "User-Agent": "OpenCodeWidget/1",
            },
        )
        return urllib.request.urlopen(request, timeout=timeout)

    def get_json(self, path: str, timeout: float = 5.0) -> dict[str, Any]:
        with self.request(path, timeout) as response:
            value = json.load(response)
        if not isinstance(value, dict):
            raise ValueError(f"Unexpected response from {path}")
        return value

    def bootstrap(self) -> tuple[
        list[dict[str, Any]],
        set[str],
        dict[str, list[dict[str, Any]]],
        dict[str, list[dict[str, Any]]],
    ]:
        active_response = self.get_json("/api/session/active")
        active_data = active_response.get("data") or {}
        active_ids = set(active_data) if isinstance(active_data, dict) else set()
        sessions: dict[str, dict[str, Any]] = {}

        def fetch_session(session_id: str) -> None:
            if session_id in sessions:
                return
            response = self.get_json(f"/api/session/{urllib.parse.quote(session_id)}")
            raw = response.get("data")
            if not isinstance(raw, dict):
                return
            sessions[session_id] = raw
            parent_id = raw.get("parentID")
            if parent_id:
                fetch_session(str(parent_id))

        for session_id in active_ids:
            fetch_session(session_id)

        messages: dict[str, list[dict[str, Any]]] = {}
        permissions: dict[str, list[dict[str, Any]]] = {}
        for session_id in list(sessions):
            encoded = urllib.parse.quote(session_id)
            message_response = self.get_json(
                f"/api/session/{encoded}/message?limit=3&order=desc"
            )
            raw_messages = message_response.get("data")
            messages[session_id] = (
                raw_messages if isinstance(raw_messages, list) else []
            )
            permission_response = self.get_json(
                f"/api/session/{encoded}/permission"
            )
            raw_permissions = permission_response.get("data")
            permissions[session_id] = (
                raw_permissions if isinstance(raw_permissions, list) else []
            )
        return list(sessions.values()), active_ids, messages, permissions


def _service_password() -> str:
    path = Path.home() / ".config" / "opencode" / "service.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        password = value.get("password")
        return str(password) if password else ""
    except (OSError, ValueError, TypeError):
        return ""


def _run_hidden(command: list[str], timeout: float = 8.0) -> subprocess.CompletedProcess[str]:
    startupinfo = None
    creationflags = 0
    if os.name == "nt":
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        creationflags = subprocess.CREATE_NO_WINDOW
    return subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        startupinfo=startupinfo,
        creationflags=creationflags,
        check=False,
    )


def discover_services() -> list[ServiceEndpoint]:
    password = _service_password()
    if not password:
        return []
    urls: set[str] = set()
    try:
        result = _run_hidden(["opencode", "service", "status"])
        url = parse_service_status(result.stdout)
        if url:
            urls.add(url)
    except (OSError, subprocess.SubprocessError):
        pass

    # A shared service is the normal v2 setup.  Listening opencode ports are
    # added as best-effort standalone candidates that happen to use the same
    # configured password.
    if os.name == "nt":
        try:
            result = _run_hidden(["netstat", "-ano", "-p", "tcp"])
            opencode_pids = {
                process.pid
                for process in list_processes()
                if process.name.lower() == "opencode.exe"
            }
            for line in result.stdout.splitlines():
                if "LISTENING" not in line:
                    continue
                parts = line.split()
                if len(parts) < 5:
                    continue
                try:
                    pid = int(parts[-1])
                    port = int(parts[1].rsplit(":", 1)[1])
                except (ValueError, IndexError):
                    continue
                if pid in opencode_pids:
                    urls.add(f"http://127.0.0.1:{port}")
        except (OSError, subprocess.SubprocessError):
            pass

    endpoints: list[ServiceEndpoint] = []
    for url in sorted(urls):
        candidate = ServiceEndpoint(url, password)
        try:
            info = OpenCodeClient(candidate).get_json("/api/info", timeout=2.0)
            endpoints.append(
                ServiceEndpoint(
                    url,
                    password,
                    int(info.get("pid") or 0),
                    str(info.get("version") or ""),
                )
            )
        except (OSError, ValueError, urllib.error.URLError):
            continue
    return endpoints


def list_processes() -> list[ProcessInfo]:
    """Return process identities and OpenCode command lines on Windows."""
    if os.name != "nt":
        return []
    command_lines: dict[int, str] = {}
    script = (
        "Get-CimInstance Win32_Process | "
        "Where-Object {$_.Name -eq 'opencode.exe'} | "
        "Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress"
    )
    try:
        result = _run_hidden(["powershell", "-NoProfile", "-Command", script])
        if result.stdout.strip():
            raw = json.loads(result.stdout)
            for item in raw if isinstance(raw, list) else [raw]:
                command_lines[int(item["ProcessId"])] = str(item.get("CommandLine") or "")
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        pass

    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.windll.kernel32
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(PROCESSENTRY32W),
    ]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(PROCESSENTRY32W),
    ]
    kernel32.Process32NextW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot == INVALID_HANDLE_VALUE:
        return []
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(entry)
    result: list[ProcessInfo] = []
    try:
        success = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while success:
            result.append(
                ProcessInfo(
                    int(entry.th32ProcessID),
                    int(entry.th32ParentProcessID),
                    entry.szExeFile,
                    command_lines.get(int(entry.th32ProcessID), ""),
                )
            )
            success = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return result


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    pid: int
    title: str


def choose_terminal_window(
    processes: Iterable[ProcessInfo],
    windows: Iterable[WindowInfo],
    tui_pid: int,
) -> WindowInfo | None:
    process_by_pid = {process.pid: process for process in processes}
    windows_by_pid: dict[int, list[WindowInfo]] = {}
    for window in windows:
        windows_by_pid.setdefault(window.pid, []).append(window)
    chain: list[ProcessInfo] = []
    current = process_by_pid.get(tui_pid)
    visited: set[int] = set()
    while current and current.pid not in visited:
        visited.add(current.pid)
        chain.append(current)
        current = process_by_pid.get(current.parent_pid)

    # A shell may expose a helper HWND, but the visible terminal host is the
    # window users expect. Prefer it even when it is higher in the process tree.
    for process in chain:
        if process.name.lower() in {"windowsterminal.exe", "code.exe", "cursor.exe"}:
            matches = windows_by_pid.get(process.pid, [])
            if matches:
                return matches[0]
    for process in chain:
        matches = windows_by_pid.get(process.pid, [])
        if matches:
            return matches[0]
    return None


def list_windows() -> list[WindowInfo]:
    if os.name != "nt":
        return []
    user32 = ctypes.windll.user32
    windows: list[WindowInfo] = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    @callback_type
    def callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        title_buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title_buffer, length + 1)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        windows.append(WindowInfo(int(hwnd), int(pid.value), title_buffer.value))
        return True

    user32.EnumWindows(callback, 0)
    return windows


def resolve_terminal_window(directory: str, title: str = "") -> WindowInfo | None:
    processes = list_processes()
    tui = choose_tui_process(processes, directory)
    windows = list_windows()

    if tui:
        terminal = choose_terminal_window(processes, windows, tui.pid)
        if terminal:
            return terminal

    needles = [
        value.lower()
        for value in (Path(directory).name if directory else "", title)
        if value and len(value) >= 3
    ]
    matching = [
        window
        for window in windows
        if any(needle in window.title.lower() for needle in needles)
    ]
    return matching[0] if len(matching) == 1 else None


def activate_window(hwnd: int) -> bool:
    if os.name != "nt":
        return False
    user32 = ctypes.windll.user32
    SW_RESTORE = 9
    VK_MENU = 0x12
    KEYEVENTF_KEYUP = 0x0002
    user32.ShowWindow(hwnd, SW_RESTORE)
    foreground = user32.GetForegroundWindow()
    current_thread = ctypes.windll.kernel32.GetCurrentThreadId()
    target_thread = user32.GetWindowThreadProcessId(hwnd, None)
    foreground_thread = (
        user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
    )
    attached_target = bool(
        target_thread
        and target_thread != current_thread
        and user32.AttachThreadInput(current_thread, target_thread, True)
    )
    attached_foreground = bool(
        foreground_thread
        and foreground_thread != current_thread
        and foreground_thread != target_thread
        and user32.AttachThreadInput(current_thread, foreground_thread, True)
    )
    try:
        user32.BringWindowToTop(hwnd)
        success = bool(user32.SetForegroundWindow(hwnd))
        if not success:
            user32.keybd_event(VK_MENU, 0, 0, 0)
            user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
            success = bool(user32.SetForegroundWindow(hwnd))
        user32.SetFocus(hwnd)
        return success
    finally:
        if attached_foreground:
            user32.AttachThreadInput(current_thread, foreground_thread, False)
        if attached_target:
            user32.AttachThreadInput(current_thread, target_thread, False)


class EventWorker(threading.Thread):
    def __init__(
        self,
        endpoint: ServiceEndpoint,
        output: queue.Queue[tuple[str, str, Any]],
        stop_event: threading.Event,
    ) -> None:
        super().__init__(daemon=True, name=f"OpenCodeEvents-{endpoint.url}")
        self.endpoint = endpoint
        self.output = output
        self.stop_event = stop_event

    def run(self) -> None:
        client = OpenCodeClient(self.endpoint)
        delay = 1
        while not self.stop_event.is_set():
            try:
                snapshot = client.bootstrap()
                self.output.put(("bootstrap", self.endpoint.url, snapshot))
                with client.request("/api/event", timeout=65) as response:
                    delay = 1
                    while not self.stop_event.is_set():
                        raw = response.readline()
                        if not raw:
                            raise ConnectionError("SSE stream closed")
                        event = parse_sse_line(raw.decode("utf-8", errors="replace").rstrip())
                        reduced = reduce_event(event) if event else None
                        if reduced:
                            if reduced["type"] == "session.status":
                                session_id = reduced["data"].get("sessionID")
                                if session_id:
                                    try:
                                        details = client.get_json(
                                            "/api/session/"
                                            + urllib.parse.quote(str(session_id))
                                        ).get("data")
                                        if isinstance(details, dict):
                                            metadata = reduce_event(
                                                {
                                                    "type": "session.updated",
                                                    "data": details,
                                                }
                                            )
                                            if metadata:
                                                self.output.put(
                                                    (
                                                        "event",
                                                        self.endpoint.url,
                                                        metadata,
                                                    )
                                                )
                                    except (
                                        OSError,
                                        ValueError,
                                        urllib.error.URLError,
                                    ):
                                        pass
                            self.output.put(("event", self.endpoint.url, reduced))
            except Exception as error:  # network thread must survive reconnects
                self.output.put(("connection", self.endpoint.url, type(error).__name__))
                self.stop_event.wait(delay)
                delay = min(delay * 2, 10)


def get_work_area() -> tuple[int, int, int, int]:
    if os.name != "nt":
        return (0, 0, 1280, 720)
    rect = wintypes.RECT()
    SPI_GETWORKAREA = 0x0030
    ctypes.windll.user32.SystemParametersInfoW(
        SPI_GETWORKAREA, 0, ctypes.byref(rect), 0
    )
    return rect.left, rect.top, rect.right, rect.bottom


class StatusIndicator:
    SIZE = 30

    def __init__(self, parent, background: str, font) -> None:
        self.canvas = tk.Canvas(
            parent,
            width=self.SIZE,
            height=self.SIZE,
            bg=background,
            bd=0,
            highlightthickness=0,
        )
        self.track = self.canvas.create_oval(
            5,
            5,
            25,
            25,
            outline=BORDER,
            width=2,
        )
        self.arc = self.canvas.create_arc(
            5,
            5,
            25,
            25,
            start=0,
            extent=112,
            style="arc",
            outline=STATUS_COLORS["busy"],
            width=3,
            state="hidden",
        )
        self.symbol = self.canvas.create_text(
            15,
            15,
            text="",
            fill=MUTED_TEXT,
            font=font,
        )

    def update(self, status: str, angle: int, background: str) -> None:
        visual = indicator_visual(status)
        self.canvas.configure(bg=background)
        self.canvas.itemconfigure(
            self.track,
            outline="#303039" if visual.animated else visual.color,
        )
        self.canvas.itemconfigure(
            self.arc,
            start=angle,
            outline=visual.color,
            state="normal" if visual.animated else "hidden",
        )
        self.canvas.itemconfigure(
            self.symbol,
            text=visual.symbol,
            fill=visual.color,
        )


class SessionCard:
    def __init__(self, app: "WidgetApp", row: DisplayRow) -> None:
        self.app = app
        self.row = row
        self.key = (row.state.server_url, row.session_id)
        self.frame = tk.Frame(
            app.rows_frame,
            bg=PANEL,
            height=app.ROW_HEIGHT,
            cursor="hand2",
            highlightbackground=BORDER,
            highlightthickness=0,
        )
        self.frame.pack_propagate(False)
        self.indicator = StatusIndicator(self.frame, PANEL, app.small_font)
        self.indicator.canvas.pack(side="left", padx=(6 + row.depth * 14, 2))
        self.text_frame = tk.Frame(self.frame, bg=PANEL)
        self.text_frame.pack(side="left", fill="both", expand=True, pady=5)
        self.name_label = tk.Label(
            self.text_frame,
            bg=PANEL,
            fg=TEXT,
            font=app.font,
            anchor="w",
        )
        self.name_label.pack(fill="x")
        self.detail_label = tk.Label(
            self.text_frame,
            bg=PANEL,
            fg=MUTED_TEXT,
            font=app.small_font,
            anchor="w",
        )
        self.detail_label.pack(fill="x")
        self.timer_label = tk.Label(
            self.frame,
            bg=PANEL,
            fg=MUTED_TEXT,
            font=app.small_font,
            width=7,
        )
        self.timer_label.pack(side="right", padx=(4, 8))
        self.widgets = (
            self.frame,
            self.indicator.canvas,
            self.text_frame,
            self.name_label,
            self.detail_label,
            self.timer_label,
        )
        for widget in self.widgets:
            widget.bind("<Enter>", self._enter)
            widget.bind("<Leave>", self._leave)
            app._bind_drag(widget, row.state)

    def _enter(self, _event) -> None:
        self.app._hover(self.key)

    def _leave(self, _event) -> None:
        self.app._unhover(self.key)

    def update(self, row: DisplayRow, now: float, angle: int) -> None:
        self.row = row
        state = row.state
        background = PANEL
        if state.highlight_until > now:
            background = FLASH
        elif self.app.hover_key == self.key:
            background = HOVER
        self.frame.configure(bg=background)
        self.text_frame.configure(bg=background)
        self.name_label.configure(bg=background)
        self.detail_label.configure(bg=background)
        self.timer_label.configure(bg=background)
        self.indicator.update(state.status, angle, background)
        self.indicator.canvas.pack_configure(padx=(6 + row.depth * 14, 2))

        project = Path(state.directory).name if state.directory else "OpenCode"
        primary = state.title if row.depth else project
        secondary = state.tool_name or (
            "permission required"
            if state.status == "permission"
            else state.title if not row.depth and state.title != project else state.status
        )
        self.name_label.configure(text=primary)
        self.detail_label.configure(text=secondary)
        timer = ""
        if state.status in {"busy", "permission", "retry"} and state.run_started:
            timer = format_duration(now - state.run_started)
        self.timer_label.configure(text=timer)

    def destroy(self) -> None:
        self.frame.destroy()


class WidgetApp:
    WIDTH = 390
    HEADER_HEIGHT = 38
    ROW_HEIGHT = 46

    def __init__(self) -> None:
        if tk is None:
            raise RuntimeError("tkinter is required")
        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.88)
        self.root.configure(bg=BORDER)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.store = SessionStore()
        self.events: queue.Queue[tuple[str, str, Any]] = queue.Queue()
        self.stop_event = threading.Event()
        self.workers: dict[str, EventWorker] = {}
        self.muted = False
        self.drag = DragTracker()
        self.hover_key: tuple[str, str] | None = None
        self.positioned = False
        self.connection_message = "Discovering OpenCode…"
        self.indicator_angle = 0
        self.cards: dict[tuple[str, str], SessionCard] = {}
        self.card_order: tuple[tuple[str, str], ...] = ()
        self.last_row_count = -1
        self.font = self._choose_font(10)
        self.small_font = self._choose_font(9)
        self.icon_font = self._choose_icon_font(10)

        self.container = tk.Frame(self.root, bg=BACKGROUND, bd=0)
        self.container.pack(fill="both", expand=True, padx=1, pady=1)
        self.header = tk.Frame(self.container, bg=BACKGROUND, height=self.HEADER_HEIGHT)
        self.header.pack(fill="x")
        self.header.pack_propagate(False)
        self.title_label = tk.Label(
            self.header,
            text="  ◈ OpenCode",
            bg=BACKGROUND,
            fg=TEXT,
            font=self.font,
            anchor="w",
        )
        self.title_label.pack(side="left", fill="both", expand=True)
        self.mute_button = self._header_button("🔔", self.toggle_mute, width=4)
        self.close_button = self._header_button("×", self.close, width=3)
        self.rows_frame = tk.Frame(self.container, bg=BACKGROUND)
        self.rows_frame.pack(fill="both", expand=True)
        self.status_label = tk.Label(
            self.rows_frame,
            text=self.connection_message,
            bg=BACKGROUND,
            fg=MUTED_TEXT,
            font=self.small_font,
            padx=12,
            pady=10,
        )
        self.status_label.pack(fill="x")
        for widget in (self.header, self.title_label):
            self._bind_drag(widget, None)

        threading.Thread(target=self._discover, daemon=True).start()
        self.root.after(80, self._drain_events)
        self.root.after(250, self._tick)
        self.root.after(15000, self._schedule_discovery)

    def _choose_font(self, size: int):
        families = set(tkfont.families(self.root))
        family = "Cascadia Mono" if "Cascadia Mono" in families else "Segoe UI"
        return (family, size)

    def _choose_icon_font(self, size: int):
        families = set(tkfont.families(self.root))
        family = "Segoe UI Emoji" if "Segoe UI Emoji" in families else "Segoe UI Symbol"
        return (family, size)

    def _header_button(self, text: str, command, width: int):
        button = tk.Button(
            self.header,
            text=text,
            command=command,
            bg=BACKGROUND,
            fg=MUTED_TEXT,
            activebackground=HOVER,
            activeforeground=TEXT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=self.icon_font,
            width=width,
            cursor="hand2",
        )
        button.pack(side="left", fill="y")
        return button

    def _discover(self) -> None:
        endpoints = discover_services()
        self.events.put(("services", "", endpoints))

    def _schedule_discovery(self) -> None:
        if self.stop_event.is_set():
            return
        threading.Thread(target=self._discover, daemon=True).start()
        self.root.after(15000, self._schedule_discovery)

    def _start_worker(self, endpoint: ServiceEndpoint) -> None:
        if endpoint.url in self.workers:
            return
        worker = EventWorker(endpoint, self.events, self.stop_event)
        self.workers[endpoint.url] = worker
        worker.start()

    def _drain_events(self) -> None:
        try:
            while True:
                kind, server_url, payload = self.events.get_nowait()
                if kind == "services":
                    endpoints = payload
                    if not endpoints:
                        self.connection_message = "OpenCode service not found"
                    else:
                        self.connection_message = ""
                        for endpoint in endpoints:
                            self._start_worker(endpoint)
                elif kind == "bootstrap":
                    sessions, active_ids, messages, permissions = payload
                    self.store.bootstrap(
                        server_url, sessions, active_ids, messages, permissions
                    )
                    self.connection_message = ""
                elif kind == "event":
                    signals = self.store.apply_event(server_url, payload)
                    if signals:
                        self._notify()
                elif kind == "connection" and not self.store.visible_rows():
                    self.connection_message = "Reconnecting…"
        except queue.Empty:
            pass
        self._render()
        if not self.stop_event.is_set():
            self.root.after(80, self._drain_events)

    def _tick(self) -> None:
        self.indicator_angle = (self.indicator_angle - 24) % 360
        self._render()
        if not self.stop_event.is_set():
            self.root.after(250, self._tick)

    def _render(self) -> None:
        rows = self.store.visible_rows()
        requested = tuple(
            (row.state.server_url, row.session_id)
            for row in rows
        )
        reconciliation = reconcile_keys(self.card_order, requested)
        for key in reconciliation.removed:
            card = self.cards.pop(key, None)
            if card:
                card.destroy()
        rows_by_key = {
            (row.state.server_url, row.session_id): row
            for row in rows
        }
        for key in reconciliation.added:
            self.cards[key] = SessionCard(self, rows_by_key[key])

        if requested != self.card_order:
            for card in self.cards.values():
                card.frame.pack_forget()
            for key in requested:
                self.cards[key].frame.pack(fill="x", padx=4, pady=(0, 2))
            self.card_order = requested

        now = time.time()
        for key in requested:
            self.cards[key].update(rows_by_key[key], now, self.indicator_angle)

        if rows:
            self.status_label.pack_forget()
        else:
            self.status_label.configure(
                text=self.connection_message or "No active sessions"
            )
            if not self.status_label.winfo_manager():
                self.status_label.pack(fill="x")

        count = max(1, len(rows))
        height = self.HEADER_HEIGHT + min(count, 12) * self.ROW_HEIGHT + 2
        left, top, right, bottom = get_work_area()
        height = min(height, bottom - top - 16)
        if not self.positioned:
            x = right - self.WIDTH - 12
            y = bottom - height - 12
            self.root.geometry(f"{self.WIDTH}x{height}+{x}+{y}")
            self.positioned = True
        elif len(rows) != self.last_row_count:
            self.root.geometry(f"{self.WIDTH}x{height}")
        self.last_row_count = len(rows)

    def _hover(self, key: tuple[str, str]) -> None:
        self.hover_key = key
        card = self.cards.get(key)
        if card:
            card.update(card.row, time.time(), self.indicator_angle)

    def _unhover(self, key: tuple[str, str]) -> None:
        if self.hover_key == key:
            self.hover_key = None
            card = self.cards.get(key)
            if card:
                card.update(card.row, time.time(), self.indicator_angle)

    def _bind_drag(self, widget, state: SessionState | None) -> None:
        widget.bind(
            "<ButtonPress-1>",
            lambda event: self.drag.press(
                event.x_root, event.y_root, self.root.winfo_x(), self.root.winfo_y()
            ),
        )

        def motion(event) -> None:
            if self.drag.move(event.x_root, event.y_root):
                x, y = self.drag.window_position(event.x_root, event.y_root)
                self.root.geometry(f"+{x}+{y}")

        def release(_event) -> None:
            if not self.drag.dragged and state is not None:
                self.focus_session(state)

        widget.bind("<B1-Motion>", motion)
        widget.bind("<ButtonRelease-1>", release)

    def focus_session(self, state: SessionState) -> None:
        window = resolve_terminal_window(state.directory, state.title)
        if window and activate_window(window.hwnd):
            return
        self.connection_message = "Terminal not uniquely identified"
        self.root.after(2200, self._clear_transient_message)

    def _clear_transient_message(self) -> None:
        if self.connection_message == "Terminal not uniquely identified":
            self.connection_message = ""

    def _notify(self) -> None:
        if not self.muted and winsound is not None:
            winsound.MessageBeep(winsound.MB_ICONASTERISK)

    def toggle_mute(self) -> None:
        self.muted = not self.muted
        self.mute_button.configure(text="🔕" if self.muted else "🔔")

    def close(self) -> None:
        self.stop_event.set()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def probe() -> int:
    endpoints = discover_services()
    if not endpoints:
        print("No authenticated OpenCode servers found")
        return 1
    for endpoint in endpoints:
        print(
            json.dumps(
                {
                    "url": endpoint.url,
                    "pid": endpoint.pid,
                    "version": endpoint.version,
                },
                ensure_ascii=False,
            )
        )
    return 0


def dump_state(seconds: float = 2.0) -> int:
    endpoints = discover_services()
    store = SessionStore()
    for endpoint in endpoints:
        try:
            store.bootstrap(endpoint.url, *OpenCodeClient(endpoint).bootstrap())
        except (OSError, ValueError, urllib.error.URLError):
            continue
    if seconds > 0:
        time.sleep(min(seconds, 5))
    print(json.dumps(store.safe_snapshot(), ensure_ascii=False, indent=2))
    return 0 if endpoints else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--probe", action="store_true", help="probe OpenCode servers")
    parser.add_argument(
        "--dump-state",
        action="store_true",
        help="print a privacy-safe session snapshot and exit",
    )
    args = parser.parse_args(argv)
    if args.probe:
        return probe()
    if args.dump_state:
        return dump_state()
    WidgetApp().run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
