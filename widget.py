"""Aurora Compact desktop widget for monitoring OpenCode sessions.

The Qt presentation is intentionally separate from the privacy-reduced state
reducer.  Event payloads are reduced to identifiers, statuses and tool names as
soon as they enter the process; prompts, tool arguments and tool output are
never retained.
"""

from __future__ import annotations

import argparse
import base64
import ctypes
from ctypes import wintypes
import dataclasses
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
from typing import Any, Callable, Iterable, Mapping
import urllib.error
import urllib.parse
import urllib.request
import uuid

try:
    from PySide6.QtCore import (
        QByteArray,
        QEasingCurve,
        QEvent,
        QPoint,
        QRect,
        QRectF,
        QSize,
        Qt,
        QTimer,
        QVariantAnimation,
    )
    from PySide6.QtGui import (
        QBrush,
        QColor,
        QCursor,
        QGuiApplication,
        QPainter,
        QPen,
    )
    from PySide6.QtSvg import QSvgRenderer
    from PySide6.QtWidgets import (
        QApplication,
        QFrame,
        QHBoxLayout,
        QLabel,
        QVBoxLayout,
        QWidget,
    )
except ImportError as exc:  # pragma: no cover - requirements.txt installs PySide6
    raise RuntimeError("PySide6 is required; install requirements.txt") from exc

try:
    import winsound
except ImportError:  # pragma: no cover - keeps non-Windows test imports useful
    winsound = None


APP_NAME = "OpenCode Widget"
HEADER_TITLE = "OpenCode"
EXPAND_AGENTS_LABEL = "Развернуть активных агентов"
COLLAPSE_AGENTS_LABEL = "Свернуть активных агентов"
BACKGROUND = "#161618"
PANEL = "#1d1d20"
BORDER = "#34343a"
TEXT = "#ececf1"
MUTED_TEXT = "#92929c"
HOVER = "#29292f"
FLASH = "#3a3521"
AURORA_BACKGROUND = "#13131A"
AURORA_PANEL = "#1B1B25"
AURORA_BORDER = "#2E2E3D"
AURORA_TEXT = "#ECECF1"
AURORA_MUTED = "#9A9AAE"
AURORA_HOVER = "#252533"
AURORA_FLASH = "#20303A"
AURORA_VIOLET = "#8B7CF6"
AURORA_TEAL = "#4FD1C5"
ICON_DIR = Path(__file__).resolve().parent / "assets" / "icons"
ICON_SIZE = 24
RING_SIZE = 28
CARD_HEIGHT = 52
DROPDOWN_ROW_HEIGHT = 34
NAVIGATION_SUCCESS_MESSAGE = "Точный переход выполнен"
NAVIGATION_FAILURE_MESSAGE = "Точный переход недоступен"
TUI_POLL_INTERVAL = 5.0
QUESTION_WAIT_MESSAGE = "ожидает ответа"
CONNECTION_RECONNECT_MESSAGE = "Переподключение…"
NO_PLUGIN_MESSAGE = "Plugin not loaded in any TUI"
NO_SERVICE_MESSAGE = "OpenCode service not found"
ROUTING_EVENT_KINDS = frozenset(
    {"tuis", "tuis_error", "bootstrap", "event", "connection", "navigation"}
)
QueueEvent = tuple[str, str, Any, str] | tuple[str, str, Any]
STATUS_COLORS = {
    "busy": "#56d77a",
    "question": "#e7b955",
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
    "form.created",
    "form.replied",
    "form.cancelled",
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
        form_data = {}
        for key in ("id", "sessionID"):
            value = form.get(key) or data.get(key)
            if value is not None:
                form_data[key] = value
        if metadata.get("kind") == "question":
            form_data["kind"] = "question"
        data = form_data
    reduced = {
        key: value
        for key, value in data.items()
        if key in allowed_fields[event_type] and value is not None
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
    icon: str = ""


def indicator_visual(status: str) -> IndicatorVisual:
    # ``symbol`` is retained for callers that predate the Qt presentation.
    # Qt paints these states with SVG glyphs instead so they never depend on
    # color alone, and never uses emoji.
    symbols = {
        "idle": "✓",
        "question": "?",
        "permission": "!",
        "retry": "!",
        "error": "×",
    }
    icons = {
        "idle": "check",
        "question": "question-mark",
        "permission": "triangle-alert",
        "retry": "triangle-alert",
        "error": "x",
    }
    return IndicatorVisual(
        STATUS_COLORS.get(status, AURORA_MUTED),
        symbols.get(status, ""),
        status == "busy",
        icons.get(status, ""),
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
        self.active = False
        self.dragged = False

    def press(self, pointer_x: int, pointer_y: int, window_x: int, window_y: int) -> None:
        self.start_pointer = (pointer_x, pointer_y)
        self.start_window = (window_x, window_y)
        self.active = True
        self.dragged = False

    def cancel(self) -> None:
        self.active = False
        self.dragged = False

    def move(self, pointer_x: int, pointer_y: int) -> bool:
        if not self.active:
            return False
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
    pending_questions: set[str] = field(default_factory=set)
    question_started: float | None = None
    tools: dict[str, tuple[str, float]] = field(default_factory=dict)
    metadata_loaded: bool = False

    @property
    def status(self) -> str:
        if self.pending_questions:
            return "question"
        if self.pending_permissions:
            return "permission"
        if self.retrying:
            return "retry"
        if self.active or self.tools:
            return "busy"
        if self.error:
            return "error"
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
        self._open_root_keys: set[tuple[str, str]] = set()
        self._retained_closed_roots: set[tuple[str, str]] = set()
        self._idle_root_tombstones: set[tuple[str, str]] = set()

    def get(self, server_url: str, session_id: str) -> SessionState:
        return self._sessions[(server_url, session_id)]

    def find(self, server_url: str, session_id: str) -> SessionState | None:
        return self._sessions.get((server_url, session_id))

    def _ensure(self, server_url: str, session_id: str) -> SessionState:
        key = (server_url, session_id)
        if key not in self._sessions:
            self._sessions[key] = SessionState(server_url, session_id)
        return self._sessions[key]

    def ensure_tui_roots(self, tuis: Iterable[TuiRegistration]) -> None:
        """Create privacy-safe placeholders before REST metadata arrives."""

        for registration in tuis:
            if not registration.server_url:
                continue
            for session_id in registration.open_session_ids:
                self._ensure(registration.server_url, session_id)

    def _current_root_keys(
        self, tuis: Iterable[TuiRegistration]
    ) -> set[tuple[str, str]]:
        keys: set[tuple[str, str]] = set()
        for registration in tuis:
            for session_id in registration.open_session_ids:
                if registration.server_url:
                    keys.add((registration.server_url, session_id))
                else:
                    keys.update(
                        key for key in self._sessions if key[1] == session_id
                    )
        return keys

    @property
    def visible_root_keys(self) -> set[tuple[str, str]]:
        return self._open_root_keys | self._retained_closed_roots

    def purge_server(self, server_url: str) -> None:
        """Forget all session lifecycle state owned by one retired endpoint."""

        self._sessions = {
            key: state
            for key, state in self._sessions.items()
            if key[0] != server_url
        }
        self._open_root_keys = {
            key for key in self._open_root_keys if key[0] != server_url
        }
        self._retained_closed_roots = {
            key for key in self._retained_closed_roots if key[0] != server_url
        }
        self._idle_root_tombstones = {
            key for key in self._idle_root_tombstones if key[0] != server_url
        }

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
            state.metadata_loaded = True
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
                self._idle_root_tombstones.discard((server_url, session_id))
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
        if event_type in {"form.created", "form.replied", "form.cancelled"} and not data.get(
            "sessionID"
        ):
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
            state.metadata_loaded = True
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
            was_busy = state.active or bool(state.tools)
            if status == "busy":
                self._idle_root_tombstones.discard(
                    (server_url, state.session_id)
                )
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
                self._retained_closed_roots.discard(
                    (server_url, state.session_id)
                )
                self._idle_root_tombstones.add(
                    (server_url, state.session_id)
                )
                if was_busy:
                    state.highlight_until = now + 2.0
                    signals.add("completed")
            elif status == "retry":
                self._idle_root_tombstones.discard(
                    (server_url, state.session_id)
                )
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
            self._idle_root_tombstones.discard(
                (server_url, state.session_id)
            )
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
        elif event_type == "form.created":
            form_id = data.get("id")
            if data.get("kind") == "question" and form_id:
                if str(form_id) not in state.pending_questions:
                    if not state.pending_questions:
                        state.question_started = now
                    state.pending_questions.add(str(form_id))
                    state.highlight_until = now + 2.0
                    signals.add("question")
                state.last_active = now
        elif event_type in {"form.replied", "form.cancelled"}:
            form_id = data.get("id")
            if form_id:
                state.pending_questions.discard(str(form_id))
                if not state.pending_questions:
                    state.question_started = None
        return signals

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

    def _descendant_depth(self, state: SessionState, root_id: str) -> int:
        seen = {state.session_id}
        parent_id = state.parent_id
        depth = 1
        while parent_id and parent_id not in seen:
            if parent_id == root_id:
                return depth
            seen.add(parent_id)
            parent = self.find(state.server_url, parent_id)
            parent_id = parent.parent_id if parent else None
            depth += 1
        return 0

    def active_descendants(
        self, root: SessionState, current_ids: Iterable[str] = ()
    ) -> list[DisplayRow]:
        """Return only descendants with an actionable working/waiting status."""
        del current_ids  # Retained for compatibility with existing callers.
        result: list[DisplayRow] = []
        for (server_url, _), state in self._sessions.items():
            if server_url != root.server_url or state.session_id == root.session_id:
                continue
            depth = self._descendant_depth(state, root.session_id)
            if not depth:
                continue
            if state.status not in {"busy", "question", "permission", "retry"}:
                continue
            result.append(DisplayRow(state, depth))
        result.sort(key=lambda row: (row.depth, row.session_id))
        return result

    def visible_rows(
        self, tuis: Iterable[TuiRegistration] | None = None, now: float | None = None
    ) -> list[DisplayRow]:
        """Return rows visible through TUI routing metadata.

        ``None`` intentionally keeps legacy retention for callers that omit
        ``tuis``; any explicit iterable, including an empty one, is a strict
        TUI scope. Roots are matched by ``(server_url, session_id)``; an empty
        registration server URL matches that session ID on any server.
        """
        now = time.time() if now is None else now
        legacy_scope = tuis is None
        tui_list = [] if legacy_scope else list(tuis)
        has_tuis = not legacy_scope
        if has_tuis:
            self.ensure_tui_roots(tui_list)
            current_root_keys = self._current_root_keys(tui_list)
            reopened_root_keys = current_root_keys - self._open_root_keys
            self._idle_root_tombstones.difference_update(reopened_root_keys)
            closed_root_keys = self._open_root_keys - current_root_keys
            for key in closed_root_keys:
                state = self._sessions.get(key)
                if (
                    state is not None
                    and state.status != "idle"
                    and key not in self._idle_root_tombstones
                ):
                    self._retained_closed_roots.add(key)
            self._idle_root_tombstones.difference_update(closed_root_keys)
            self._retained_closed_roots.difference_update(current_root_keys)
            self._open_root_keys = current_root_keys
            self._idle_root_tombstones = {
                key
                for key in self._idle_root_tombstones
                if key in current_root_keys
                and (state := self._sessions.get(key)) is not None
                and state.status != "idle"
            }
            self._retained_closed_roots = {
                key
                for key in self._retained_closed_roots
                if (state := self._sessions.get(key)) is not None
                and state.status != "idle"
            }
        root_keys = self.visible_root_keys
        visible: set[tuple[str, str]] = set()
        for key, state in self._sessions.items():
            if has_tuis:
                relevant_root_ids = {
                    session_id
                    for server_url, session_id in root_keys
                    if server_url == state.server_url
                }
                is_open_root = (state.server_url, state.session_id) in root_keys
                if not (
                    is_open_root or self._has_open_ancestor(state, relevant_root_ids)
                ):
                    continue
            elif not (
                state.status != "idle"
                or (state.last_active and now - state.last_active <= self.retention_seconds)
            ):
                continue
            visible.add(key)
            seen = {state.session_id}
            parent_id = state.parent_id
            while parent_id and parent_id not in seen:
                parent_key = (state.server_url, parent_id)
                parent = self._sessions.get(parent_key)
                if not parent:
                    break
                visible.add(parent_key)
                seen.add(parent_id)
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

    def safe_snapshot(
        self, tuis: Iterable[TuiRegistration] | None = None
    ) -> list[dict[str, Any]]:
        registrations = list(tuis or ())
        result = []
        for row in self.visible_rows(None if tuis is None else registrations):
            state = row.state
            result.append(
                {
                    "status": state.status,
                    "question": bool(state.pending_questions),
                    "tui_count": sum(
                        1
                        for registration in registrations
                        if state.session_id in registration.open_session_ids
                        and (
                            not registration.server_url
                            or registration.server_url == state.server_url
                        )
                    ),
                }
            )
        return result


@dataclass(frozen=True)
class ServiceEndpoint:
    url: str
    password: str
    pid: int = 0
    version: str = ""


@dataclass(frozen=True)
class TuiRegistration:
    """Routing metadata reported by one running TUI. Never conversation data."""

    tui_instance_id: str
    pid: int
    directory: str
    current_session_id: str | None = None
    server_url: str = ""
    open_session_ids: tuple[str, ...] = None  # type: ignore[assignment]
    _open_ids_legacy: bool = field(default=False, compare=False, repr=False)

    def __post_init__(self) -> None:
        # Direct construction without the new field mirrors a legacy plugin
        # registration. An explicitly supplied empty tuple remains empty.
        if self.open_session_ids is None:
            fallback = (
                (self.current_session_id,) if self.current_session_id else ()
            )
            object.__setattr__(self, "open_session_ids", fallback)
            object.__setattr__(self, "_open_ids_legacy", True)
            return

        normalized = tuple(
            dict.fromkeys(
                session_id
                for session_id in self.open_session_ids
                if isinstance(session_id, str) and session_id
            )
        )
        object.__setattr__(self, "open_session_ids", normalized)
        if self._open_ids_legacy:
            if (
                self.current_session_id
                and self.current_session_id in normalized
                and normalized != (self.current_session_id,)
            ):
                object.__setattr__(self, "_open_ids_legacy", False)
            else:
                fallback = (
                    (self.current_session_id,) if self.current_session_id else ()
                )
                object.__setattr__(self, "open_session_ids", fallback)


@dataclass(frozen=True)
class TuiPollObservation:
    """One routing poll snapshot tagged with its request-start observation time."""

    tuis: tuple[TuiRegistration, ...]
    started_at: float


@dataclass(frozen=True)
class NavigationChoice:
    registration: TuiRegistration | None
    reason: str


@dataclass(frozen=True)
class NavigationSnapshot:
    """UI-thread-owned routing facts passed to the navigation worker."""

    client: OpenCodeClient | None
    server_url: str
    session_id: str
    directory: str
    root_session_id: str
    root_directory: str
    title: str
    request_id: str
    tui_instance_id: str
    tui_pid: int | None = None
    # Private worker markers; never surfaced in snapshots, logs or docs.
    route_acked_at: float | None = None
    generation: str | None = None


@dataclass(frozen=True)
class RouteAckOverride:
    """Locally acknowledged route that wins over stale poll observations."""

    current_session_id: str
    pid: int
    acked_at: float


class RpcError(RuntimeError):
    """A typed plugin failure whose message never echoes server payload text."""

    def __init__(self, kind: str) -> None:
        super().__init__(f"OpenCode RPC failed: {kind}")
        self.kind = kind


def _rpc_error_kind(value: Any) -> str:
    if isinstance(value, dict):
        error = value.get("error")
        if isinstance(error, dict) and isinstance(error.get("type"), str):
            return error["type"]
        if isinstance(error, str) and error:
            return error
        # OpenCode v2 serializes plugin RPC failures as tagged top-level errors.
        if value.get("_tag") in {"RpcError", "RpcInternalError"}:
            kind = value.get("type")
            if isinstance(kind, str) and kind:
                return kind
    return "unknown_error"


def parse_tui_registrations(
    value: Any, server_url: str = ""
) -> list[TuiRegistration]:
    raw_items = value.get("tuis") if isinstance(value, dict) else value
    if not isinstance(raw_items, list):
        return []
    result: list[TuiRegistration] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        instance_id = item.get("tuiInstanceID")
        pid = item.get("pid")
        directory = item.get("directory")
        if not isinstance(instance_id, str) or not instance_id:
            continue
        if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
            continue
        if not isinstance(directory, str) or not directory:
            continue
        current = item.get("currentSessionID")
        if "openSessionIDs" in item:
            raw_open_ids = item.get("openSessionIDs")
            open_ids: tuple[str, ...] = ()
            if isinstance(raw_open_ids, list):
                open_ids = tuple(
                    dict.fromkeys(
                        session_id
                        for session_id in raw_open_ids
                        if isinstance(session_id, str) and session_id
                    )
                )
        else:
            open_ids = None
        result.append(
            TuiRegistration(
                tui_instance_id=instance_id,
                pid=pid,
                directory=directory,
                current_session_id=current if isinstance(current, str) and current else None,
                server_url=server_url,
                open_session_ids=open_ids,
            )
        )
    return result


def choose_tui_registration(
    registrations: Iterable[TuiRegistration],
    *,
    directory: str,
    root_session_id: str,
    session_id: str,
) -> NavigationChoice:
    """Pick one unambiguous TUI; never switch a random terminal."""

    normalized = _normalized_windows_path(directory) if directory else ""
    candidates = [
        registration
        for registration in registrations
        if normalized
        and _normalized_windows_path(registration.directory) == normalized
    ]
    if not candidates:
        return NavigationChoice(None, "no_tui")
    owners = [
        registration
        for registration in candidates
        if session_id in registration.open_session_ids
        or root_session_id in registration.open_session_ids
    ]
    current_owners = [
        registration
        for registration in owners
        if registration.current_session_id == session_id
    ]
    if current_owners:
        return NavigationChoice(
            min(current_owners, key=lambda item: (item.pid, item.tui_instance_id)),
            "ok",
        )
    if owners:
        return NavigationChoice(
            min(owners, key=lambda item: (item.pid, item.tui_instance_id)),
            "ok",
        )
    if len(candidates) == 1:
        return NavigationChoice(candidates[0], "ok")
    return NavigationChoice(None, "ambiguous")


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

    def rpc(
        self,
        rpc_id: str,
        method: str,
        payload: dict[str, Any],
        timeout: float = 6.0,
    ) -> dict[str, Any]:
        path = (
            f"/api/rpc/{urllib.parse.quote(rpc_id)}"
            f"/{urllib.parse.quote(method)}"
        )
        request = urllib.request.Request(
            self.endpoint.url + path,
            data=json.dumps({"input": payload}).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": basic_auth_header(self.endpoint.password),
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "OpenCodeWidget/1",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                value = json.load(response)
        except urllib.error.HTTPError as error:
            try:
                body = json.loads(error.read(4096).decode("utf-8", "replace"))
            except (ValueError, OSError):
                body = None
            raise RpcError(_rpc_error_kind(body)) from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise RpcError("unavailable") from None
        if not isinstance(value, dict):
            raise RpcError("invalid_response")
        if "error" in value:
            raise RpcError(_rpc_error_kind(value))
        output = value.get("output")
        return output if isinstance(output, dict) else {}

    def list_tuis(self) -> list[TuiRegistration]:
        return parse_tui_registrations(
            self.rpc("aurora-navigation", "listTuis", {}), self.endpoint.url
        )

    def select_session(
        self,
        target_tui_id: str,
        session_id: str,
        request_id: str,
    ) -> dict[str, Any]:
        output = self.rpc(
            "aurora-navigation",
            "selectSession",
            {
                "targetTuiID": target_tui_id,
                "sessionID": session_id,
                "requestID": request_id,
            },
        )
        if output.get("acknowledged") is not True:
            raise RpcError("selection_not_acknowledged")
        return output

    def bootstrap(
        self, root_ids: Iterable[str] | None = None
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

        for session_id in wanted:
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


def _list_processes_toolhelp() -> list[ProcessInfo]:
    """Return process ancestry metadata using only the Win32 Toolhelp API."""
    if os.name != "nt":
        return []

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
                )
            )
            success = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return result


def list_processes() -> list[ProcessInfo]:
    """Return fast PID, parent PID, and executable-name metadata."""
    return _list_processes_toolhelp()


def list_processes_with_command_lines() -> list[ProcessInfo]:
    """Optionally enrich the fast process snapshot for discovery decisions."""
    processes = list_processes()
    if os.name != "nt" or not processes:
        return processes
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
    return [
        dataclasses.replace(
            process,
            command_line=command_lines.get(process.pid, process.command_line),
        )
        for process in processes
    ]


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


WindowResolver = Callable[[int], "WindowInfo | None"]


def choose_focusable_registration(
    registrations: Iterable[TuiRegistration],
    resolve_window: WindowResolver,
    *,
    directory: str,
    server_url: str = "",
) -> tuple[TuiRegistration, WindowInfo] | None:
    """Pick the first focusable TUI in the same normalized project directory.

    The caller enumerates processes and windows once and supplies a cached
    resolver, so this only decides which already-known registration can be
    brought to the foreground. Window titles are never used as a fallback.
    """

    normalized = _normalized_windows_path(directory) if directory else ""
    candidates = [
        registration
        for registration in registrations
        if normalized
        and _normalized_windows_path(registration.directory) == normalized
        and (
            not registration.server_url
            or not server_url
            or registration.server_url == server_url
        )
    ]
    for registration in sorted(
        candidates, key=lambda item: (item.pid, item.tui_instance_id)
    ):
        window = resolve_window(registration.pid)
        if window is not None:
            return registration, window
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


def activate_window(hwnd: int) -> bool:
    if os.name != "nt":
        return False
    user32 = ctypes.windll.user32
    SW_RESTORE = 9
    VK_MENU = 0x12
    KEYEVENTF_KEYUP = 0x0002
    if user32.IsIconic(hwnd):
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


class TuiPollWorker(threading.Thread):
    """Poll TUI routing metadata without owning the SSE event stream."""

    def __init__(
        self,
        endpoint: ServiceEndpoint,
        output: queue.Queue[QueueEvent],
        stop_event: threading.Event,
        generation: str,
        interval: float = TUI_POLL_INTERVAL,
        clock: Callable[[], float] | None = None,
    ) -> None:
        super().__init__(daemon=True, name=f"OpenCodeTuis-{endpoint.url}")
        self.endpoint = endpoint
        self.output = output
        self.stop_event = stop_event
        self.generation = generation
        self.interval = interval
        self.clock = time.monotonic if clock is None else clock
        self._signature: (
            tuple[tuple[str, int, str | None, str, str, tuple[str, ...]], ...]
            | None
        ) = None

    def _emit(self, kind: str, payload: Any) -> None:
        self.output.put((kind, self.endpoint.url, payload, self.generation))

    @staticmethod
    def _routing_signature(
        tuis: Iterable[TuiRegistration],
    ) -> tuple[tuple[str, int, str | None, str, str, tuple[str, ...]], ...]:
        """Capture every field that can change navigation or root selection."""
        return tuple(
            sorted(
                (
                    (
                        registration.tui_instance_id,
                        registration.pid,
                        registration.current_session_id,
                        registration.directory,
                        registration.server_url,
                        registration.open_session_ids,
                    )
                    for registration in tuis
                ),
                key=lambda value: (value[4], value[1], value[0], value[2] or ""),
            )
        )

    def run(self) -> None:
        client = OpenCodeClient(self.endpoint)
        while not self.stop_event.is_set():
            started_at = self.clock()
            try:
                tuis = tuple(client.list_tuis())
            except Exception:
                # Keep the last known registrations; the next success re-bootstrap.
                self._signature = None
                self._emit("tuis_error", None)
            else:
                observation = TuiPollObservation(tuis=tuis, started_at=started_at)
                signature = self._routing_signature(tuis)
                self._emit("tuis", observation)
                changed = self._signature is None or signature != self._signature
                self._signature = signature
                if changed:
                    snapshot = client.bootstrap(
                        root_ids=list(
                            dict.fromkeys(
                                session_id
                                for tui in tuis
                                for session_id in tui.open_session_ids
                            )
                        )
                    )
                    self._emit("bootstrap", snapshot)
            self.stop_event.wait(self.interval)


class EventWorker(threading.Thread):
    def __init__(
        self,
        endpoint: ServiceEndpoint,
        output: queue.Queue[QueueEvent],
        stop_event: threading.Event,
        generation: str,
    ) -> None:
        super().__init__(daemon=True, name=f"OpenCodeEvents-{endpoint.url}")
        self.endpoint = endpoint
        self.output = output
        self.stop_event = stop_event
        self.generation = generation

    def _emit(self, kind: str, payload: Any) -> None:
        self.output.put((kind, self.endpoint.url, payload, self.generation))

    def run(self) -> None:
        client = OpenCodeClient(self.endpoint)
        delay = 1
        while not self.stop_event.is_set():
            try:
                snapshot = client.bootstrap()
                self._emit("bootstrap", snapshot)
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
                                                self._emit("event", metadata)
                                    except (
                                        OSError,
                                        ValueError,
                                        urllib.error.URLError,
                                    ):
                                        pass
                            self._emit("event", reduced)
            except Exception as error:  # network thread must survive reconnects
                self._emit("connection", type(error).__name__)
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


def pin_anchors(screen: QRect, size: QSize) -> dict[str, QPoint]:
    """Return the eight clockwise top-left positions available on ``screen``."""
    span_x = max(0, screen.width() - size.width())
    span_y = max(0, screen.height() - size.height())
    left = screen.left()
    top = screen.top()
    right = left + span_x
    bottom = top + span_y
    center_x = left + span_x // 2
    center_y = top + span_y // 2
    return {
        "top-left": QPoint(left, top),
        "top": QPoint(center_x, top),
        "top-right": QPoint(right, top),
        "right": QPoint(right, center_y),
        "bottom-right": QPoint(right, bottom),
        "bottom": QPoint(center_x, bottom),
        "bottom-left": QPoint(left, bottom),
        "left": QPoint(left, center_y),
    }


def nearest_pin_anchor(
    current_top_left: QPoint,
    anchors: Mapping[str, QPoint],
) -> tuple[str, QPoint]:
    """Return the nearest anchor, preserving mapping insertion order on ties."""
    return min(
        anchors.items(),
        key=lambda item: (
            (current_top_left.x() - item[1].x()) ** 2
            + (current_top_left.y() - item[1].y()) ** 2,
        ),
    )


def _global_position(event: Any) -> tuple[int, int]:
    """Read a mouse event's screen position across Qt minor versions."""
    position = (
        event.globalPosition() if hasattr(event, "globalPosition") else event.globalPos()
    )
    return int(position.x()), int(position.y())


def _enable_acrylic(window: QWidget) -> None:
    """Enable Windows acrylic where supported; opaque Aurora is the fallback."""
    if os.name != "nt":
        return
    try:
        class AccentPolicy(ctypes.Structure):
            _fields_ = [
                ("AccentState", ctypes.c_int),
                ("AccentFlags", ctypes.c_int),
                ("GradientColor", ctypes.c_uint),
                ("AnimationId", ctypes.c_int),
            ]

        class WindowCompositionAttribute(ctypes.Structure):
            _fields_ = [
                ("Attribute", ctypes.c_int),
                ("Data", ctypes.c_void_p),
                ("DataLength", ctypes.c_int),
            ]

        policy = AccentPolicy()
        policy.AccentState = 4  # ACCENT_ENABLE_ACRYLICBLURBEHIND
        policy.GradientColor = 0x9913131A
        attribute = WindowCompositionAttribute()
        attribute.Attribute = 19  # WCA_ACCENT_POLICY
        attribute.Data = ctypes.addressof(policy)
        attribute.DataLength = ctypes.sizeof(policy)
        ctypes.windll.user32.SetWindowCompositionAttribute(
            int(window.winId()), ctypes.byref(attribute)
        )
    except (AttributeError, OSError, ValueError):  # pragma: no cover - platform specific
        pass


class SvgIcon(QWidget):
    """A small currentColor-compatible SVG rendered by QSvgRenderer."""

    def __init__(
        self,
        name: str,
        color: str = AURORA_MUTED,
        size: int = ICON_SIZE,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.name = str(name)
        if self.name.endswith(".svg"):
            self.name = self.name[:-4]
        self.color = color
        self._size = int(size)
        self.setFixedSize(self._size, self._size)
        self.renderer = QSvgRenderer()
        self.reload()

    def svg_text(self) -> str:
        path = ICON_DIR / f"{self.name}.svg"
        return path.read_text(encoding="utf-8").replace("currentColor", self.color)

    def reload(self) -> None:
        data = QByteArray(self.svg_text().encode("utf-8"))
        if not self.renderer.load(data):
            raise ValueError(f"Invalid SVG icon: {self.name}")
        self.update()

    def set_icon(self, name: str, color: str | None = None) -> None:
        self.name = str(name).removesuffix(".svg")
        if color is not None:
            self.color = color
        self.reload()

    def set_color(self, color: str) -> None:
        if color == self.color:
            return
        self.color = color
        self.reload()

    def sizeHint(self) -> QSize:
        return QSize(self._size, self._size)

    def render_into(self, device: Any) -> None:
        painter = QPainter(device)
        try:
            painter.setRenderHint(QPainter.Antialiasing)
            self.renderer.render(painter, QRectF(0, 0, self._size, self._size))
        finally:
            painter.end()

    def paintEvent(self, _event: Any) -> None:
        self.render_into(self)


class StatusRing(QWidget):
    """28 px status ring with independent orbit and opacity animations."""

    GLYPH_SIZE = 14

    def __init__(
        self,
        parent: QWidget | None = None,
        size: int = RING_SIZE,
        status: str = "idle",
    ) -> None:
        super().__init__(parent)
        self._size = int(size)
        self.setFixedSize(self._size, self._size)
        self.status = "idle"
        self.angle = 0.0
        self.opacity = 1.0

        self.orbit = QVariantAnimation(self)
        self.orbit.setStartValue(0)
        self.orbit.setEndValue(360)
        self.orbit.setDuration(1100)
        self.orbit.setEasingCurve(QEasingCurve.Linear)
        self.orbit.setLoopCount(-1)
        self.orbit.valueChanged.connect(self._set_angle)

        self.pulse = QVariantAnimation(self)
        self.pulse.setStartValue(0.35)
        self.pulse.setEndValue(1.0)
        self.pulse.setDuration(1800)
        self.pulse.setEasingCurve(QEasingCurve.InOutSine)
        self.pulse.setLoopCount(-1)
        self.pulse.valueChanged.connect(self._set_opacity)

        glyph_names = {
            visual.icon
            for status in STATUS_COLORS
            if (visual := indicator_visual(status)).icon
        }
        self.glyphs: dict[str, SvgIcon] = {}
        for name in sorted(glyph_names):
            glyph = SvgIcon(name, AURORA_MUTED, self.GLYPH_SIZE, self)
            offset = (self._size - self.GLYPH_SIZE) // 2
            glyph.move(offset, offset)
            glyph.hide()
            self.glyphs[name] = glyph

        self.set_status(status)

    def _set_angle(self, value: Any) -> None:
        self.angle = float(value)
        self.update()

    def _set_opacity(self, value: Any) -> None:
        self.opacity = float(value)
        self.update()

    def set_status(self, status: str) -> None:
        self.status = status
        visual = indicator_visual(status)
        for name, glyph in self.glyphs.items():
            active = name == visual.icon
            if active:
                glyph.set_color(visual.color)
            glyph.setVisible(active)

        if visual.animated:
            if self.orbit.state() != QVariantAnimation.Running:
                self.orbit.start()
            if self.pulse.state() != QVariantAnimation.Running:
                self.pulse.start()
        else:
            self.orbit.stop()
            self.pulse.stop()
            self.angle = 0.0
            self.opacity = 1.0
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(self._size, self._size)

    def paintEvent(self, _event: Any) -> None:
        visual = indicator_visual(self.status)
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing)
            glow = QColor(AURORA_TEAL if visual.animated else AURORA_VIOLET)
            glow.setAlpha(38)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(glow))
            painter.drawEllipse(self.rect().adjusted(-1, -1, 0, 0))

            ring_color = QColor(
                AURORA_BORDER if visual.animated else visual.color
            )
            ring_color.setAlphaF(max(0.35, self.opacity))
            painter.setPen(QPen(ring_color, 2))
            painter.setBrush(Qt.NoBrush)
            bounds = self.rect().adjusted(2, 2, -2, -2)
            painter.drawEllipse(bounds)

            if visual.animated:
                arc = QPen(QColor(visual.color), 3)
                arc.setCapStyle(Qt.RoundCap)
                painter.setPen(arc)
                painter.drawArc(bounds, int(-self.angle * 16), 112 * 16)
        finally:
            painter.end()


_UNSET = object()

SOUND_FOR_SIGNAL: dict[str, str] = {
    "question": "question",
    "completed": "completed",
}


class SoundPlayer:
    """Play short notification tones with per-session debouncing.

    ``paths`` must map each kind to an existing WAV file.  ``play`` accepts
    ``now`` as an injectable clock for tests; ``True`` means PlaySound was
    called, not that the OS actually produced audio.  Playback errors
    (RuntimeError/OSError) return ``False`` without consuming the debounce.

    ``winsound_module`` resolves the current module-level ``winsound`` when
    omitted, so patching ``widget.winsound`` takes effect; explicit ``None``
    disables playback entirely (unsupported platforms and tests).
    """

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
        if not Path(path).is_file():
            return False
        if self.muted():
            return False
        current = time.time() if now is None else now
        key = (session_id, kind)
        if current - self.last_played.get(key, float("-inf")) < self.cooldown:
            return False
        try:
            self.winsound.PlaySound(
                path,
                self.winsound.SND_FILENAME | self.winsound.SND_ASYNC,
            )
        except (RuntimeError, OSError):
            return False
        self.last_played[key] = current
        return True


class SessionCard(QFrame):
    """One persistent card per (server URL, session ID)."""

    def __init__(self, app: "AuroraWindow", row: DisplayRow) -> None:
        super().__init__(app.rows_host)
        self.app = app
        self.row = row
        self.key = (row.state.server_url, row.session_id)
        self.setFixedHeight(CARD_HEIGHT)
        self.setCursor(Qt.PointingHandCursor)
        self.child_widgets: list[QFrame] = []
        self.child_target_groups: list[list[QWidget]] = []
        self.child_timer_labels: list[QLabel] = []
        self._children_signature: tuple[tuple[str, str, str], ...] | None = None
        self._had_child_rows = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.header_frame = QFrame(self)
        self.header_frame.setFixedHeight(CARD_HEIGHT)
        outer.addWidget(self.header_frame)
        layout = QHBoxLayout(self.header_frame)
        layout.setContentsMargins(6 + row.depth * 14, 4, 8, 4)
        layout.setSpacing(8)

        self.indicator = StatusRing(self.header_frame, RING_SIZE, row.state.status)
        layout.addWidget(self.indicator, 0, Qt.AlignVCenter)

        self.text_frame = QFrame(self.header_frame)
        text_layout = QVBoxLayout(self.text_frame)
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(0)
        self.name_label = QLabel(self.text_frame)
        self.detail_label = QLabel(self.text_frame)
        for label in (self.name_label, self.detail_label):
            label.setTextInteractionFlags(Qt.NoTextInteraction)
            text_layout.addWidget(label)
        layout.addWidget(self.text_frame, 1)

        self.timer_label = QLabel(self.header_frame)
        self.timer_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        layout.addWidget(self.timer_label, 0)

        # A 28x28 hit target owns the click; the SVG itself is transparent to
        # mouse events so the whole square behaves like the header buttons.
        self.chevron = QFrame(self.header_frame)
        self.chevron.setFixedSize(28, 28)
        self.chevron.setCursor(Qt.PointingHandCursor)
        chevron_layout = QHBoxLayout(self.chevron)
        chevron_layout.setContentsMargins(0, 0, 0, 0)
        self.chevron_icon = SvgIcon("chevron-down", AURORA_MUTED, 14, self.chevron)
        self.chevron_icon.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        chevron_layout.addWidget(self.chevron_icon, 0, Qt.AlignCenter)
        layout.addWidget(self.chevron, 0, Qt.AlignVCenter)
        self.chevron.installEventFilter(app)
        self._sync_chevron(False)

        self.targets = (
            self,
            self.header_frame,
            self.indicator,
            self.text_frame,
            self.name_label,
            self.detail_label,
            self.timer_label,
        )
        for widget in self.targets:
            widget.setAttribute(Qt.WA_Hover, True)
            app.register_card_target(widget, self)

        self.update(row, time.time(), 0)

    def _sync_chevron(self, rows_available: bool, *, authoritative: bool = False) -> None:
        expanded = self.key in self.app.expanded_keys
        if authoritative and expanded and not rows_available:
            self.app.expanded_keys.discard(self.key)
            expanded = False
        self.chevron_icon.set_icon("chevron-up" if expanded else "chevron-down")
        label = COLLAPSE_AGENTS_LABEL if expanded else EXPAND_AGENTS_LABEL
        self.chevron.setToolTip(label)
        self.chevron.setAccessibleName(label)
        if rows_available:
            self.app.button_targets[self.chevron] = self.toggle_children
            self.chevron.show()
        else:
            self.app.button_targets.pop(self.chevron, None)
            self.chevron.hide()

    def sizeHint(self) -> QSize:
        height = CARD_HEIGHT + len(self.child_widgets) * DROPDOWN_ROW_HEIGHT
        return QSize(self.app.WIDTH - 8, height)

    @staticmethod
    def _timer_text(state: SessionState, now: float | None = None) -> str:
        now = time.time() if now is None else now
        if state.status == "question" and state.question_started:
            return format_duration(now - state.question_started)
        if state.status in {"busy", "permission", "retry"} and state.run_started:
            return format_duration(now - state.run_started)
        return ""

    def update_children(self, rows: list[DisplayRow], *, authoritative: bool = False) -> None:
        had_active_rows = self._had_child_rows
        self._sync_chevron(bool(rows), authoritative=authoritative and (rows or had_active_rows))
        effective = rows if self.key in self.app.expanded_keys else []
        signature = tuple(
            (row.session_id, row.state.status, row.state.title) for row in effective
        )
        if (
            signature == self._children_signature
            and len(self.child_timer_labels) == len(effective)
            and len(self.child_target_groups) == len(effective)
        ):
            for index, (label, row) in enumerate(
                zip(self.child_timer_labels, effective)
            ):
                label.setText(self._timer_text(row.state))
                for target_widget in self.child_target_groups[index]:
                    target = self.app.drag_targets.get(target_widget)
                    if isinstance(target, SessionChildCard):
                        target.row = row
            return

        layout = self.layout()
        for widget in self.child_widgets:
            layout.removeWidget(widget)
        for group in self.child_target_groups:
            for target_widget in group:
                self.app.unregister_card_target(target_widget)
        for widget in self.child_widgets:
            widget.setParent(None)
            widget.deleteLater()
        self.child_widgets = []
        self.child_target_groups = []
        self.child_timer_labels = []

        for row in effective:
            child = QFrame(self)
            child.setFixedHeight(DROPDOWN_ROW_HEIGHT)
            child_layout = QHBoxLayout(child)
            child_layout.setContentsMargins(30, 4, 8, 4)
            child_layout.setSpacing(6)
            visual = indicator_visual(row.state.status)
            if visual.icon:
                indicator: QWidget = SvgIcon(visual.icon, AURORA_MUTED, 14, child)
            else:
                indicator = StatusRing(child, 18, row.state.status)
            child_layout.addWidget(indicator, 0, Qt.AlignVCenter)
            label = QLabel(row.state.title, child)
            label.setTextInteractionFlags(Qt.NoTextInteraction)
            child_layout.addWidget(label, 1)
            timer_label = QLabel(self._timer_text(row.state), child)
            timer_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            child_layout.addWidget(timer_label, 0)
            layout.addWidget(child)
            self.child_widgets.append(child)
            self.child_timer_labels.append(timer_label)
            child_key = (row.state.server_url, row.session_id)
            card_target = SessionChildCard(row, child_key, self.key)
            group = self.child_targets_by_row(child)
            for target_widget in group:
                self.app.register_card_target(target_widget, card_target)
            self.child_target_groups.append(group)

        self._children_signature = signature
        self._had_child_rows = bool(effective)
        self.setFixedHeight(
            CARD_HEIGHT + len(self.child_widgets) * DROPDOWN_ROW_HEIGHT
        )

    @staticmethod
    def child_targets_by_row(child: QFrame) -> list[QWidget]:
        return [child, *child.findChildren(QWidget)]

    def toggle_children(self) -> None:
        if self.key in self.app.expanded_keys:
            self.app.expanded_keys.discard(self.key)
            rows: list[DisplayRow] = []
        else:
            self.app.expanded_keys.add(self.key)
            rows = self.app.dropdown_rows(self.row.state)
        self.update_children(rows)
        if self.key in self.app.cards:
            self.app._resize_for_cards()

    def update(  # type: ignore[override]
        self,
        row: DisplayRow | None = None,
        now: float | None = None,
        angle: float = 0,
    ) -> Any:
        if row is None:
            return super().update()
        self.row = row
        state = row.state
        now = time.time() if now is None else now
        background = AURORA_FLASH if state.highlight_until > now else (
            AURORA_HOVER if self.app.hover_key == self.key else AURORA_PANEL
        )
        self.setStyleSheet(
            "SessionCard {"
            f"background: {background};"
            f"border: 1px solid {AURORA_BORDER};"
            "border-radius: 8px;"
            "}"
            f"QLabel {{ color: {AURORA_TEXT}; background: transparent; }}"
        )
        self.header_frame.layout().setContentsMargins(6 + row.depth * 14, 4, 8, 4)
        self.indicator.set_status(state.status)

        project = Path(state.directory).name if state.directory else "OpenCode"
        primary = state.title if row.depth else project
        secondary = (
            QUESTION_WAIT_MESSAGE
            if state.status == "question"
            else state.tool_name
            or (
                "permission required"
                if state.status == "permission"
                else state.title if not row.depth and state.title != project else state.status
            )
        )
        live_count = sum(
            1
            for registration in self.app.tui_roots
            if state.session_id in registration.open_session_ids
            and (
                not registration.server_url
                or registration.server_url == state.server_url
            )
        )
        if live_count > 1:
            secondary = f"{secondary} · {live_count} TUI"
        self.name_label.setText(primary)
        self.detail_label.setText(secondary)
        self.detail_label.setStyleSheet(f"QLabel {{ color: {AURORA_MUTED}; }}")
        self.timer_label.setText(self._timer_text(state, now))
        return None

    def destroy(self) -> None:
        for group in self.child_target_groups:
            for widget in group:
                self.app.unregister_card_target(widget)
        for widget in self.targets:
            self.app.unregister_card_target(widget)
        for widget in (self.chevron, self.chevron_icon):
            self.app.unregister_card_target(widget)
            self.app.button_targets.pop(widget, None)
        self.setParent(None)
        self.deleteLater()


@dataclass
class SessionChildCard:
    """Lightweight click target for a row inside an expanded card."""

    row: DisplayRow
    key: tuple[str, str]
    parent_key: tuple[str, str]


CardTarget = SessionCard | SessionChildCard


class AuroraWindow(QWidget):
    WIDTH = 390
    HEADER_HEIGHT = 38
    ROW_HEIGHT = CARD_HEIGHT

    def __init__(self, autostart: bool = True) -> None:
        self._owned_app = None
        if QApplication.instance() is None:
            self._owned_app = QApplication([])
        super().__init__(
            None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
        )
        self.setWindowTitle(APP_NAME)
        self.setFixedWidth(self.WIDTH)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        _enable_acrylic(self)

        self.store = SessionStore()
        self.tui_roots: list[TuiRegistration] = []
        self.events: queue.Queue[QueueEvent] = queue.Queue()
        self.stop_event = threading.Event()
        self.active_service_urls: set[str] = set()
        self.worker_stop_events: dict[str, threading.Event] = {}
        self.worker_generations: dict[str, str] = {}
        self.workers: dict[str, EventWorker] = {}
        self.poll_workers: dict[str, TuiPollWorker] = {}
        self.clients: dict[str, OpenCodeClient] = {}
        self._route_ack_overrides: dict[tuple[str, str], RouteAckOverride] = {}
        self._last_poll_started_at: dict[tuple[str, str | None], float] = {}
        self.transient_message = ""
        self._transient_token = ""
        self.muted = False
        self._pending_notification_intents: list[tuple[str, str]] = []
        self._notification_flush_scheduled = False
        sound_dir = Path(__file__).resolve().parent / "assets" / "sounds"
        self.sounds = SoundPlayer(
            {
                "question": str(sound_dir / "question.wav"),
                "completed": str(sound_dir / "completed.wav"),
            },
            lambda: self.muted,
        )
        self.drag = DragTracker()
        # Set only after a real threshold-crossing drag move.  A released
        # manual position must not be mistaken for an unpositioned window.
        self.user_positioned = False
        self.hover_key: tuple[str, str] | None = None
        self.positioned = False
        self.pinned = False
        self._pinned_screen: Any = None
        self._screen_connections: list[tuple[Any, Callable[..., Any]]] = []
        self._screen_geometry_connections: dict[
            int, tuple[Any, list[tuple[Any, Callable[..., Any]]]]
        ] = {}
        self._closing = False
        self.connection_message = "Discovering OpenCode…"
        self.connection_sticky: dict[str, str] = {}
        self.cards: dict[tuple[str, str], SessionCard] = {}
        self.card_order: tuple[tuple[str, str], ...] = ()
        self.expanded_keys: set[tuple[str, str]] = set()
        self.last_row_count = -1
        self.drag_targets: dict[QWidget, CardTarget | None] = {}
        self.button_targets: dict[QWidget, Any] = {}
        self._pressed_card_target: CardTarget | None = None
        self._build_ui()
        self._connect_screen_signals()

        self.drain_timer = QTimer(self)
        self.drain_timer.setInterval(80)
        self.drain_timer.timeout.connect(self._drain_events)
        self.tick_timer = QTimer(self)
        self.tick_timer.setInterval(250)
        self.tick_timer.timeout.connect(self._tick)
        self.discovery_timer = QTimer(self)
        self.discovery_timer.setInterval(15000)
        self.discovery_timer.timeout.connect(self._schedule_discovery)

        if autostart:
            self.start()

    def _build_ui(self) -> None:
        self.setStyleSheet(
            "QWidget {"
            f"background: {AURORA_BACKGROUND};"
            f"color: {AURORA_TEXT};"
            "font-family: 'Cascadia Mono', 'Segoe UI';"
            "font-size: 10px;"
            "}"
        )
        root = QVBoxLayout(self)
        root.setContentsMargins(1, 1, 1, 1)
        root.setSpacing(0)

        self.header = QFrame(self)
        self.header.setFixedHeight(self.HEADER_HEIGHT)
        header_layout = QHBoxLayout(self.header)
        header_layout.setContentsMargins(8, 4, 6, 4)
        header_layout.setSpacing(6)
        self.logo_icon = SvgIcon("logo-flow", AURORA_TEAL, 18, self.header)
        self.title_label = QLabel(HEADER_TITLE, self.header)
        header_layout.addWidget(self.logo_icon)
        header_layout.addWidget(self.title_label)
        header_layout.addStretch(1)
        self.mute_icon = SvgIcon("volume-2", AURORA_MUTED, 16, self.header)
        self.pin_icon = SvgIcon("pin", AURORA_MUTED, 16, self.header)
        self.close_icon = SvgIcon("x", AURORA_MUTED, 16, self.header)
        self.mute_button = self._header_button(self.mute_icon)
        self.pin_button = self._header_button(self.pin_icon)
        self.close_button = self._header_button(self.close_icon)
        header_layout.addWidget(self.pin_button)
        header_layout.addWidget(self.mute_button)
        header_layout.addWidget(self.close_button)
        root.addWidget(self.header)

        self.rows_host = QWidget(self)
        rows_layout = QVBoxLayout(self.rows_host)
        rows_layout.setContentsMargins(4, 2, 4, 4)
        rows_layout.setSpacing(2)
        self.status_label = QLabel(self.connection_message, self.rows_host)
        self.status_label.setStyleSheet(f"QLabel {{ color: {AURORA_MUTED}; padding: 8px; }}")
        rows_layout.addWidget(self.status_label)
        self.card_layout = QVBoxLayout()
        self.card_layout.setContentsMargins(0, 0, 0, 0)
        self.card_layout.setSpacing(2)
        rows_layout.addLayout(self.card_layout)
        rows_layout.addStretch(1)
        root.addWidget(self.rows_host, 1)

        for widget in (self.header, self.title_label, self.logo_icon):
            self.register_drag_target(widget, None)
        self.button_targets[self.mute_button] = self.toggle_mute
        self.button_targets[self.pin_button] = self.toggle_pin
        self.button_targets[self.close_button] = self.close

    def _header_button(self, icon: SvgIcon) -> QFrame:
        button = QFrame(self.header)
        button.setFixedSize(28, 28)
        button.setCursor(Qt.PointingHandCursor)
        layout = QHBoxLayout(button)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(icon, 0, Qt.AlignCenter)
        button.installEventFilter(self)
        return button

    def register_card_target(self, widget: QWidget, card: CardTarget) -> None:
        self.register_drag_target(widget, card)

    def unregister_card_target(self, widget: QWidget) -> None:
        self.drag_targets.pop(widget, None)

    def register_drag_target(self, widget: QWidget, card: CardTarget | None) -> None:
        self.drag_targets[widget] = card
        widget.installEventFilter(self)

    def _cursor_over_drag_surface(self) -> bool:
        target = QApplication.widgetAt(QCursor.pos())
        while target is not None:
            if target in self.button_targets:
                return False
            if target in (self.header, self.title_label, self.logo_icon):
                return True
            target = target.parentWidget()
        return False

    def dropdown_rows(self, state: SessionState) -> list[DisplayRow]:
        current_ids = {
            session_id
            for registration in self.tui_roots
            for session_id in registration.open_session_ids
            if (
                not registration.server_url
                or registration.server_url == state.server_url
            )
        }
        return self.store.active_descendants(state, current_ids)

    @staticmethod
    def _select_clicked_registration(
        registrations: Iterable[TuiRegistration],
        target_session_id: str,
        server_url: str | None = None,
    ) -> TuiRegistration | None:
        """Choose the clicked card's terminal deterministically, without guessing."""

        candidates = [
            registration
            for registration in registrations
            if server_url is None
            or not registration.server_url
            or registration.server_url == server_url
        ]
        if not candidates:
            return None
        showing_target = [
            registration
            for registration in candidates
            if registration.current_session_id == target_session_id
        ]
        return min(
            showing_target or candidates,
            key=lambda registration: (registration.pid, registration.tui_instance_id),
        )

    def _clicked_tui(self, card: CardTarget) -> TuiRegistration | None:
        if isinstance(card, SessionChildCard):
            registration_session_id = card.parent_key[1]
            target_session_id = card.row.state.session_id
        else:
            registration_session_id = card.key[1]
            target_session_id = registration_session_id
        return self._select_clicked_registration(
            (
                registration
                for registration in self.tui_roots
                if registration_session_id in registration.open_session_ids
            ),
            target_session_id,
            card.row.state.server_url,
        )

    def eventFilter(self, obj: QWidget, event: QEvent) -> bool:  # type: ignore[override]
        kind = event.type()
        pressed_on_release: CardTarget | None = None
        if kind == QEvent.MouseButtonRelease:
            pressed_on_release = self._pressed_card_target
            self._pressed_card_target = None
            self.drag.cancel()
        elif kind == QEvent.Leave:
            self._pressed_card_target = None
            if not self.drag.active or not self._cursor_over_drag_surface():
                self.drag.cancel()
        elif (
            kind == QEvent.MouseMove
            and hasattr(event, "buttons")
            and not event.buttons()
        ):
            self._pressed_card_target = None
            self.drag.cancel()
        if obj in self.button_targets:
            if kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                self.button_targets[obj]()
            return True
        if obj not in self.drag_targets:
            return super().eventFilter(obj, event)

        card = self.drag_targets[obj]
        if card is not None and kind == QEvent.HoverEnter:
            hover_key = (
                card.parent_key if isinstance(card, SessionChildCard) else card.key
            )
            self._hover(hover_key)
        if card is not None and kind == QEvent.HoverLeave:
            hover_key = (
                card.parent_key if isinstance(card, SessionChildCard) else card.key
            )
            self._unhover(hover_key)
        if card is None:
            # Only header/logo/title targets own the shared drag tracker.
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
                    self.user_positioned = True
                    self.move(left, top)
                return True
            if kind in (QEvent.MouseButtonRelease, QEvent.Leave):
                return True
            return super().eventFilter(obj, event)

        # Card targets are click/hover only. They never start a drag and never
        # consult a stale drag.dragged left over from a previous header drag.
        if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            self._pressed_card_target = card
            return True
        if kind == QEvent.MouseMove and event.buttons() & Qt.LeftButton:
            return True
        if kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            if pressed_on_release is card:
                selected = self._clicked_tui(card)
                self.focus_session(
                    card.row.state,
                    tui_id=selected.tui_instance_id if selected else "",
                    tui_pid=selected.pid if selected else None,
                )
            return True
        return super().eventFilter(obj, event)

    def start(self) -> None:
        threading.Thread(target=self._discover, daemon=True).start()
        for timer in (self.drain_timer, self.tick_timer, self.discovery_timer):
            timer.start()

    def _discover(self) -> None:
        endpoints = discover_services()
        self.events.put(("services", "", endpoints))

    def _schedule_discovery(self) -> None:
        if self.stop_event.is_set():
            return
        threading.Thread(target=self._discover, daemon=True).start()

    def _start_worker(self, endpoint: ServiceEndpoint) -> None:
        if endpoint.url in self.workers:
            return
        stop_event = threading.Event()
        generation = uuid.uuid4().hex
        self.worker_stop_events[endpoint.url] = stop_event
        self.worker_generations[endpoint.url] = generation
        self.clients[endpoint.url] = OpenCodeClient(endpoint)
        worker = EventWorker(endpoint, self.events, stop_event, generation)
        poll_worker = TuiPollWorker(endpoint, self.events, stop_event, generation)
        self.workers[endpoint.url] = worker
        self.poll_workers[endpoint.url] = poll_worker
        worker.start()
        poll_worker.start()

    def _retire_service(self, server_url: str) -> None:
        """Stop and forget one endpoint without disturbing the others."""
        stop_event = self.worker_stop_events.pop(server_url, None)
        if stop_event is not None:
            stop_event.set()
        self.workers.pop(server_url, None)
        self.poll_workers.pop(server_url, None)
        self.clients.pop(server_url, None)
        self.worker_generations.pop(server_url, None)
        self.connection_sticky.pop(server_url, None)
        self.store.purge_server(server_url)
        self._clear_route_ack_overrides(server_url)
        self._last_poll_started_at = {
            key: value
            for key, value in self._last_poll_started_at.items()
            if key[0] != server_url
        }

    def _clear_route_ack_overrides(self, server_url: str) -> None:
        self._route_ack_overrides = {
            key: value
            for key, value in self._route_ack_overrides.items()
            if key[0] != server_url
        }

    def _refresh_connection_message(self) -> None:
        """Resolve sticky statuses per server instead of overwriting them."""
        sticky = self.connection_sticky.get("", "")
        if not sticky:
            messages = [
                message
                for server_url, message in self.connection_sticky.items()
                if server_url and message
            ]
            if CONNECTION_RECONNECT_MESSAGE in messages:
                sticky = CONNECTION_RECONNECT_MESSAGE
            else:
                sticky = next((message for message in messages if message), "")
        self.connection_message = sticky

    def _drain_events(self) -> None:
        notification_intents: list[tuple[str, str]] = []
        try:
            while True:
                message = self.events.get_nowait()
                if len(message) == 4:
                    kind, server_url, payload, generation = message
                else:
                    kind, server_url, payload = message
                    generation = None
                event_generation = generation
                if kind == "navigation" and event_generation is None:
                    # Production snapshots carry the worker generation captured
                    # at click time; explicit 4-field events may carry it too.
                    payload_snapshot = (
                        payload[0] if isinstance(payload, tuple) and payload else None
                    )
                    event_generation = getattr(payload_snapshot, "generation", None)
                if kind in ROUTING_EVENT_KINDS:
                    if server_url not in self.active_service_urls:
                        continue
                    if (
                        event_generation is not None
                        and event_generation != self.worker_generations.get(server_url)
                    ):
                        continue
                if kind == "services":
                    endpoints = list(payload)
                    live_urls = {endpoint.url for endpoint in endpoints}
                    stale_urls = self.active_service_urls - live_urls
                    self.active_service_urls = live_urls
                    for stale_url in stale_urls:
                        self._retire_service(stale_url)
                    self.tui_roots = [
                        registration
                        for registration in self.tui_roots
                        if not registration.server_url
                        or registration.server_url in live_urls
                    ]
                    if not endpoints:
                        self.connection_sticky[""] = NO_SERVICE_MESSAGE
                    else:
                        self.connection_sticky[""] = ""
                        for endpoint in endpoints:
                            self._start_worker(endpoint)
                    self._refresh_connection_message()
                elif kind == "tuis":
                    observation = self._normalize_tui_observation(payload)
                    # Unmarked legacy observations normalize to inf and win over
                    # every finite ACK. The generation key keeps a restarted
                    # worker from inheriting the previous worker's marker.
                    self._last_poll_started_at[(server_url, generation)] = (
                        observation.started_at
                    )
                    incoming = self._apply_route_ack_overrides(
                        server_url, observation.tuis, observation.started_at
                    )
                    self.tui_roots = [
                        registration
                        for registration in self.tui_roots
                        if registration.server_url
                        and registration.server_url != server_url
                    ] + incoming
                    self.store.ensure_tui_roots(incoming)
                    has_server_tuis = any(
                        not registration.server_url
                        or registration.server_url == server_url
                        for registration in self.tui_roots
                    )
                    self.connection_sticky[server_url] = (
                        "" if has_server_tuis else NO_PLUGIN_MESSAGE
                    )
                    self._refresh_connection_message()
                elif kind == "tuis_error":
                    self.connection_sticky[server_url] = CONNECTION_RECONNECT_MESSAGE
                    self._refresh_connection_message()
                elif kind == "bootstrap":
                    sessions, active_ids, messages, permissions = payload
                    self.store.bootstrap(
                        server_url, sessions, active_ids, messages, permissions
                    )
                    self._refresh_connection_message()
                elif kind == "event":
                    signals = self.store.apply_event(server_url, payload)
                    if signals:
                        data = payload.get("data") or {}
                        session_id = data.get("sessionID")
                        if session_id is not None:
                            session_key = str(session_id)
                            tui_roots = [
                                registration
                                for registration in self.tui_roots
                                if registration.server_url == server_url
                                or not registration.server_url
                            ]
                            if tui_roots and any(
                                row.state.server_url == server_url
                                and row.session_id == session_key
                                for row in self.store.visible_rows(tui_roots)
                            ):
                                for signal in signals:
                                    sound_kind = SOUND_FOR_SIGNAL.get(signal)
                                    if sound_kind:
                                        notification_intents.append(
                                            (sound_kind, session_key)
                                        )
                elif kind == "navigation":
                    snapshot, tui_pid, hwnd, message = payload
                    self._apply_navigation(snapshot, tui_pid, hwnd, message)
                elif kind == "connection":
                    self.connection_sticky[server_url] = CONNECTION_RECONNECT_MESSAGE
                    self._refresh_connection_message()
        except queue.Empty:
            pass
        self._render()
        self._schedule_notification_flush(notification_intents)

    def _schedule_notification_flush(
        self, intents: Iterable[tuple[str, str]]
    ) -> None:
        self._pending_notification_intents.extend(intents)
        if (
            not self._pending_notification_intents
            or self._notification_flush_scheduled
            or self.stop_event.is_set()
        ):
            return
        self._notification_flush_scheduled = True
        QTimer.singleShot(0, self._flush_notification_intents)

    def _flush_notification_intents(self) -> None:
        self._notification_flush_scheduled = False
        if self.stop_event.is_set():
            self._pending_notification_intents.clear()
            return
        intents = self._pending_notification_intents
        self._pending_notification_intents = []
        for kind, session_id in intents:
            self.sounds.play(kind, session_id)

    @staticmethod
    def _normalize_tui_observation(payload: Any) -> TuiPollObservation:
        if isinstance(payload, TuiPollObservation):
            return payload
        if (
            isinstance(payload, tuple)
            and len(payload) == 2
            and isinstance(payload[1], (int, float))
        ):
            tuis, started_at = payload
            return TuiPollObservation(tuple(tuis), float(started_at))
        # Compatibility for explicit 3-field UI/test injections; production polls
        # always carry an observation marker.
        return TuiPollObservation(tuple(payload), float("inf"))

    def _apply_route_ack_overrides(
        self,
        server_url: str,
        registrations: Iterable[TuiRegistration],
        started_at: float,
    ) -> list[TuiRegistration]:
        incoming = list(registrations)
        incoming_keys = {
            (registration.server_url or server_url, registration.tui_instance_id)
            for registration in incoming
        }
        for key in list(self._route_ack_overrides):
            if key[0] == server_url and key not in incoming_keys:
                # A poll starting exactly at the ACK is authoritative.
                if started_at >= self._route_ack_overrides[key].acked_at:
                    self._route_ack_overrides.pop(key, None)

        resolved: list[TuiRegistration] = []
        for registration in incoming:
            key = (registration.server_url or server_url, registration.tui_instance_id)
            override = self._route_ack_overrides.get(key)
            if override is None:
                resolved.append(registration)
                continue
            if started_at < override.acked_at:
                resolved.append(
                    dataclasses.replace(
                        registration,
                        current_session_id=override.current_session_id,
                        pid=override.pid,
                        open_session_ids=(
                            None
                            if registration._open_ids_legacy
                            else tuple(
                                dict.fromkeys(
                                    (
                                        *registration.open_session_ids,
                                        override.current_session_id,
                                    )
                                )
                            )
                        ),
                    )
                )
                continue
            self._route_ack_overrides.pop(key, None)
            resolved.append(registration)

        # A post-ACK old poll must not erase a locally acknowledged registration.
        if started_at < max(
            (
                override.acked_at
                for (override_server, _), override in self._route_ack_overrides.items()
                if override_server == server_url
            ),
            default=float("-inf"),
        ):
            present = {
                (item.server_url or server_url, item.tui_instance_id) for item in resolved
            }
            for key, override in self._route_ack_overrides.items():
                if key[0] != server_url or key in present:
                    continue
                previous = next(
                    (
                        item
                        for item in self.tui_roots
                        if (item.server_url or server_url, item.tui_instance_id) == key
                    ),
                    None,
                )
                if previous is None:
                    continue
                resolved.append(
                    dataclasses.replace(
                        previous,
                        current_session_id=override.current_session_id,
                        pid=override.pid,
                        open_session_ids=(
                            None
                            if previous._open_ids_legacy
                            else tuple(
                                dict.fromkeys(
                                    (
                                        *previous.open_session_ids,
                                        override.current_session_id,
                                    )
                                )
                            )
                        ),
                    )
                )
        return resolved

    def _tick(self) -> None:
        # Text timers refresh here; ring animation lives entirely in StatusRing.
        self._render()

    def _render(self) -> None:
        self.sync_rows(self.store.visible_rows(self.tui_roots))

    def sync_rows(
        self, rows: list[DisplayRow], now: float | None = None
    ) -> KeyReconciliation:
        """Reconcile card widgets by session key without rebuilding retained rows."""
        rows = list(rows)
        rows_by_key = {
            (row.state.server_url, row.session_id): row for row in rows
        }
        current_keys = self.store.visible_root_keys
        current_keys |= self.store._current_root_keys(self.tui_roots)
        card_rows = [
            row
            for row in rows
            if (row.state.server_url, row.session_id) in current_keys
        ]
        card_keys = {
            (row.state.server_url, row.session_id) for row in card_rows
        }
        children_by_key: dict[tuple[str, str], list[DisplayRow]] = {
            key: [] for key in card_keys
        }
        dropdown_by_key = {
            key: {
                (child.state.server_url, child.session_id)
                for child in self.dropdown_rows(rows_by_key[key].state)
            }
            for key in card_keys
        }
        previous_card_keys = set(self.card_order)
        for row in rows:
            key = (row.state.server_url, row.session_id)
            if key in card_keys or key not in previous_card_keys:
                continue
            if row.state.status == "idle":
                continue
            parent_key = (
                (row.state.server_url, row.state.parent_id)
                if row.state.parent_id
                else None
            )
            if parent_key in card_keys and key in dropdown_by_key[parent_key]:
                # A live child that was just demoted out of a TUI card must stay
                # discoverable inside its parent's dropdown.
                self.expanded_keys.add(parent_key)
        for row in rows:
            key = (row.state.server_url, row.session_id)
            if key in card_keys:
                continue
            parent_key = (
                (row.state.server_url, row.state.parent_id)
                if row.state.parent_id
                else None
            )
            seen_parent_keys: set[tuple[str, str]] = set()
            while parent_key and parent_key not in card_keys:
                if parent_key in seen_parent_keys:
                    parent_key = None
                    break
                seen_parent_keys.add(parent_key)
                parent_row = rows_by_key.get(parent_key)
                parent_state = (
                    parent_row.state
                    if parent_row
                    else self.store.find(parent_key[0], parent_key[1])
                )
                parent_id = parent_state.parent_id if parent_state else None
                parent_key = (parent_key[0], parent_id) if parent_id else None
            if parent_key in card_keys and key in dropdown_by_key[parent_key]:
                children_by_key[parent_key].append(row)

        requested = tuple(
            (row.state.server_url, row.session_id) for row in card_rows
        )
        reconciliation = reconcile_keys(self.card_order, requested)
        for key in reconciliation.removed:
            self.expanded_keys.discard(key)
            if self.hover_key == key:
                self.hover_key = None
            card = self.cards.pop(key, None)
            if card is not None:
                card.destroy()

        for key in reconciliation.added:
            self.cards[key] = SessionCard(self, rows_by_key[key])

        if requested != self.card_order:
            for index, key in enumerate(requested):
                self.card_layout.insertWidget(index, self.cards[key])
            self.card_order = requested

        now = time.time() if now is None else now
        for key in requested:
            card = self.cards[key]
            card.update(rows_by_key[key], now, 0)
            card.update_children(children_by_key[key], authoritative=True)

        message = self.transient_message or (
            self.connection_message if not card_rows else ""
        )
        if not card_rows and not message:
            message = "No active sessions"
        self._display_message(message, bool(card_rows))

        self._resize_for_cards()
        self.last_row_count = len(card_rows)
        return reconciliation

    def _display_message(self, message: str, card_rows: bool) -> None:
        """Keep transient text in the header while cards own the status row."""
        if card_rows and self.transient_message:
            self.title_label.setText(self.transient_message)
            self.status_label.setVisible(False)
            return
        self.title_label.setText(HEADER_TITLE)
        self.status_label.setVisible(bool(message))
        self.status_label.setText(message)

    def _resize_work_area(self) -> tuple[int, int, int, int]:
        if self.pinned:
            screens = list(QGuiApplication.screens())
            screen = (
                self._pinned_screen
                if self._pinned_screen in screens
                else self._screen_for_window_center()
            )
            if screen is not None:
                geometry = screen.availableGeometry()
                return (
                    geometry.left(),
                    geometry.top(),
                    geometry.right() + 1,
                    geometry.bottom() + 1,
                )
        return get_work_area()

    def _resize_for_cards(self, message: str = "") -> None:
        # ``message`` is retained for callers that predate the header transient;
        # status text never changes height while cards are visible.
        heights = [
            self.cards[key].height()
            for key in self.card_order[:12]
            if key in self.cards
        ]
        height = self.HEADER_HEIGHT + sum(heights) + 2
        _left, work_top, right, work_bottom = self._resize_work_area()
        height = max(
            self.HEADER_HEIGHT + 16, min(height, work_bottom - work_top - 16)
        )
        old_height = self.height()
        old_top = self.y()
        gesture_active = self.drag.active or self.drag.dragged
        self.resize(self.WIDTH, height)
        if not self.positioned:
            self.move(right - self.WIDTH - 12, work_bottom - height - 12)
            self.positioned = True
        elif gesture_active:
            return
        elif height != old_height and self.pinned:
            self._snap_to_nearest_anchor()
        elif height != old_height:
            if self.user_positioned:
                new_top = max(work_top, min(old_top, work_bottom - height))
            else:
                new_top = old_top + old_height - height
                new_top = max(work_top, min(new_top, work_bottom - height))
            if new_top != old_top:
                self.move(self.x(), new_top)

    def _hover(self, key: tuple[str, str]) -> None:
        if self.hover_key == key:
            return
        previous = self.hover_key
        self.hover_key = key
        for hovered_key in (previous, key):
            card = self.cards.get(hovered_key) if hovered_key else None
            if card:
                card.update(card.row, time.time(), 0)

    def _unhover(self, key: tuple[str, str]) -> None:
        if self.hover_key != key:
            return
        self.hover_key = None
        card = self.cards.get(key)
        if card:
            card.update(card.row, time.time(), 0)

    def focus_session(
        self,
        state: SessionState,
        *,
        tui_id: str | None = None,
        tui_pid: int | None = None,
    ) -> None:
        if tui_id is None:
            match = self._select_clicked_registration(
                (
                    registration
                    for registration in self.tui_roots
                    if state.session_id in registration.open_session_ids
                ),
                state.session_id,
                state.server_url,
            )
            tui_id = match.tui_instance_id if match else ""
            tui_pid = match.pid if match else None
        elif tui_id and tui_pid is None:
            match = self._select_clicked_registration(
                (
                    registration
                    for registration in self.tui_roots
                    if registration.tui_instance_id == tui_id
                ),
                state.session_id,
                state.server_url,
            )
            if match:
                tui_pid = match.pid
        root = self._root_session(state)
        directory = state.directory or root.directory
        snapshot = NavigationSnapshot(
            client=self.clients.get(state.server_url),
            server_url=state.server_url,
            session_id=state.session_id,
            directory=directory,
            root_session_id=root.session_id,
            root_directory=root.directory,
            title=state.title,
            request_id=uuid.uuid4().hex,
            tui_instance_id=tui_id,
            tui_pid=tui_pid,
            generation=self.worker_generations.get(state.server_url),
        )
        threading.Thread(
            target=self._navigate_to_session, args=(snapshot,), daemon=True
        ).start()

    def _root_session(self, state: SessionState) -> SessionState:
        root = state
        visited = {state.session_id}
        while root.parent_id:
            parent = self.store.find(state.server_url, root.parent_id)
            if parent is None or parent.session_id in visited:
                break
            visited.add(parent.session_id)
            root = parent
        return root

    def _queue_navigation(
        self,
        snapshot: NavigationSnapshot,
        tui_pid: int | None,
        message: str,
        hwnd: int | None = None,
    ) -> None:
        # Window resolution belongs to the worker; queueing must never enumerate
        # processes or windows a second time.
        self.events.put(
            (
                "navigation",
                snapshot.server_url,
                (snapshot, tui_pid, hwnd or 0, message),
            )
        )

    def _navigate_to_session(self, snapshot: NavigationSnapshot) -> None:
        try:
            self._perform_navigation(snapshot)
        except Exception:
            self._queue_navigation(
                snapshot, snapshot.tui_pid, NAVIGATION_FAILURE_MESSAGE, hwnd=0
            )

    def _perform_navigation(self, snapshot: NavigationSnapshot) -> None:
        client = snapshot.client
        if client is None:
            self._queue_navigation(
                snapshot, snapshot.tui_pid, NAVIGATION_FAILURE_MESSAGE, hwnd=0
            )
            return
        try:
            registrations = client.list_tuis()
        except RpcError:
            self._queue_navigation(
                snapshot, snapshot.tui_pid, NAVIGATION_FAILURE_MESSAGE, hwnd=0
            )
            return

        # One process/window enumeration per attempt, shared by every decision.
        processes = list_processes()
        windows = list_windows()
        resolved: dict[int, WindowInfo | None] = {}

        def resolve(pid: int) -> WindowInfo | None:
            if pid not in resolved:
                resolved[pid] = choose_terminal_window(processes, windows, pid)
            return resolved[pid]

        route: tuple[TuiRegistration, WindowInfo] | None = None
        selected = next(
            (
                item
                for item in registrations
                if snapshot.tui_instance_id
                and item.tui_instance_id == snapshot.tui_instance_id
                and (
                    snapshot.session_id in item.open_session_ids
                    or snapshot.root_session_id in item.open_session_ids
                )
            ),
            None,
        )
        if selected is not None:
            window = resolve(selected.pid)
            if window is not None:
                route = (selected, window)
        if route is None:
            effective_directory = snapshot.directory or snapshot.root_directory
            route = choose_focusable_registration(
                registrations,
                resolve,
                directory=effective_directory,
                server_url=snapshot.server_url,
            )

        if route is None:
            self._queue_navigation(
                snapshot,
                snapshot.tui_pid,
                NAVIGATION_FAILURE_MESSAGE,
                hwnd=0,
            )
            return

        registration, window = route
        acked_at: float | None = None
        if registration.current_session_id != snapshot.session_id:
            try:
                client.select_session(
                    registration.tui_instance_id,
                    snapshot.session_id,
                    snapshot.request_id,
                )
            except RpcError:
                self._queue_navigation(
                    snapshot,
                    registration.pid,
                    NAVIGATION_FAILURE_MESSAGE,
                    hwnd=0,
                )
                return
            acked_at = time.monotonic()
        else:
            # The registration already shows the exact target route.
            acked_at = time.monotonic()
        routed = dataclasses.replace(
            snapshot,
            tui_instance_id=registration.tui_instance_id,
            tui_pid=registration.pid,
            route_acked_at=acked_at,
        )
        self._queue_navigation(routed, registration.pid, "", hwnd=window.hwnd)

    def _apply_navigation(
        self,
        snapshot: NavigationSnapshot,
        tui_pid: int | None,
        hwnd: int,
        message: str,
    ) -> None:
        route_ok = not message
        activated = True
        if route_ok and hwnd:
            try:
                activated = bool(activate_window(hwnd))
            except Exception:
                activated = False
        # The ack from selectSession is authoritative for routing metadata even
        # when the OS refuses to bring the acknowledged window to the front.
        if route_ok and snapshot is not None:
            acked_at = snapshot.route_acked_at
            last_poll_at = None
            if acked_at is not None:
                last_poll_at = self._last_poll_started_at.get(
                    (snapshot.server_url, snapshot.generation)
                )
            # Equality means the poll started at the ACK: the poll is
            # authoritative and the late navigation must not touch route state.
            superseded = (
                acked_at is not None
                and last_poll_at is not None
                and acked_at <= last_poll_at
            )
            if not superseded:
                self._update_routed_registration(snapshot, tui_pid)
                ack_pid = tui_pid if tui_pid is not None else snapshot.tui_pid
                if ack_pid is not None and snapshot.tui_instance_id:
                    # Manually injected snapshots without a worker marker fall
                    # back to drain time; production ones carry the RPC ACK.
                    override_acked_at = (
                        acked_at if acked_at is not None else time.monotonic()
                    )
                    self._route_ack_overrides[
                        (snapshot.server_url, snapshot.tui_instance_id)
                    ] = RouteAckOverride(
                        current_session_id=snapshot.session_id,
                        pid=ack_pid,
                        acked_at=override_acked_at,
                    )
        success = route_ok and activated
        self._show_transient(
            NAVIGATION_SUCCESS_MESSAGE if success else NAVIGATION_FAILURE_MESSAGE
        )

    def _update_routed_registration(
        self, snapshot: NavigationSnapshot, tui_pid: int | None
    ) -> None:
        """Apply an acknowledged route to local roots before the next render."""

        updated: list[TuiRegistration] = []
        matched = False
        for registration in self.tui_roots:
            if registration.tui_instance_id == snapshot.tui_instance_id and (
                not registration.server_url
                or not snapshot.server_url
                or registration.server_url == snapshot.server_url
            ):
                changes: dict[str, Any] = {
                    "current_session_id": snapshot.session_id,
                    "open_session_ids": (
                        None
                        if registration._open_ids_legacy
                        else tuple(
                            dict.fromkeys(
                                (*registration.open_session_ids, snapshot.session_id)
                            )
                        )
                    ),
                }
                if tui_pid is not None and tui_pid != registration.pid:
                    changes["pid"] = tui_pid
                updated.append(dataclasses.replace(registration, **changes))
                matched = True
            else:
                updated.append(registration)
        if matched:
            self.tui_roots = updated

    def _show_transient(self, message: str) -> None:
        token = uuid.uuid4().hex
        self._transient_token = token
        self.transient_message = message
        self._display_message(message, bool(self.card_order))
        QTimer.singleShot(2600, lambda: self._clear_transient_message(token))

    def _clear_transient_message(self, token: str) -> None:
        if token != self._transient_token or not self.transient_message:
            return
        self.transient_message = ""
        self._render()

    def _connect_screen_signals(self) -> None:
        app = QGuiApplication.instance()
        if app is None:
            return
        self._connect_screen_signal(app.screenAdded, self._on_screen_added)
        self._connect_screen_signal(app.screenRemoved, self._on_screen_removed)
        for screen in app.screens():
            self._connect_screen_geometry_signal(screen)

    def _connect_screen_signal(self, signal: Any, callback: Callable[..., Any]) -> None:
        signal.connect(callback)
        self._screen_connections.append((signal, callback))

    def _connect_screen_geometry_signal(self, screen: Any) -> None:
        key = id(screen)
        if key in self._screen_geometry_connections:
            return
        signals = []
        for signal_name in ("geometryChanged", "availableGeometryChanged"):
            signal = getattr(screen, signal_name, None)
            if signal is not None and all(
                existing is not signal for existing in signals
            ):
                signals.append(signal)
        if not signals:
            return
        connections = []
        for signal in signals:
            callback = lambda *_args, screen=screen: self._on_screen_geometry_changed(
                screen
            )
            self._connect_screen_signal(signal, callback)
            connections.append((signal, callback))
        self._screen_geometry_connections[key] = (screen, connections)

    def _disconnect_screen_geometry_signal(self, screen: Any) -> None:
        connection = self._screen_geometry_connections.pop(id(screen), None)
        if connection is None:
            return
        _screen, signals = connection
        for signal, callback in signals:
            try:
                signal.disconnect(callback)
            except (RuntimeError, TypeError):
                pass
            self._screen_connections = [
                item for item in self._screen_connections if item != (signal, callback)
            ]

    def _on_screen_geometry_changed(self, screen: Any) -> None:
        if self._closing or screen not in QGuiApplication.screens():
            return
        self._resnap_pinned_window()

    def _on_screen_added(self, screen: Any) -> None:
        self._connect_screen_geometry_signal(screen)
        self._resnap_pinned_window()

    def _on_screen_removed(self, screen: Any) -> None:
        self._disconnect_screen_geometry_signal(screen)
        if self._pinned_screen is screen:
            self._pinned_screen = None
        self._resnap_pinned_window()

    def _screen_for_window_center(self) -> Any:
        screens = list(QGuiApplication.screens())
        if not screens:
            return None
        center = self.frameGeometry().center()
        if self._pinned_screen in screens:
            geometry = self._pinned_screen.geometry()
            on_boundary = (
                geometry.left() <= center.x() <= geometry.left() + geometry.width()
                and geometry.top() <= center.y() <= geometry.top() + geometry.height()
            )
            if geometry.contains(center) or on_boundary:
                return self._pinned_screen
        for screen in screens:
            if screen.geometry().contains(center):
                return screen
        primary = QGuiApplication.primaryScreen()
        if primary in screens:
            return primary
        return screens[0]

    def _snap_to_nearest_anchor(self) -> None:
        if self._closing or self.drag.active or self.drag.dragged:
            return
        screen = self._screen_for_window_center()
        if screen is None:
            return
        anchors = pin_anchors(screen.availableGeometry(), self.size())
        _name, point = nearest_pin_anchor(QPoint(self.x(), self.y()), anchors)
        self._pinned_screen = screen
        self.move(point)

    def _resnap_pinned_window(self) -> None:
        if self._closing or not self.pinned or self.drag.active or self.drag.dragged:
            return
        self._snap_to_nearest_anchor()

    def _update_pin_icon(self) -> None:
        self.pin_icon.set_color(AURORA_VIOLET if self.pinned else AURORA_MUTED)

    def toggle_pin(self) -> None:
        self.pinned = not self.pinned
        self._update_pin_icon()
        if self.pinned and not self.drag.active and not self.drag.dragged:
            self._snap_to_nearest_anchor()

    def toggle_mute(self) -> None:
        self.muted = not self.muted
        self.mute_icon.set_icon("volume-x" if self.muted else "volume-2")

    def close(self) -> None:  # type: ignore[override]
        self._closing = True
        for signal, callback in self._screen_connections:
            try:
                signal.disconnect(callback)
            except (RuntimeError, TypeError):
                pass
        self._screen_connections.clear()
        self._screen_geometry_connections.clear()
        self.stop_event.set()
        self._pending_notification_intents.clear()
        self._notification_flush_scheduled = False
        for stop_event in self.worker_stop_events.values():
            stop_event.set()
        for timer in (self.drain_timer, self.tick_timer, self.discovery_timer):
            timer.stop()
        super().close()

    def run(self) -> None:
        self.show()
        QApplication.instance().exec()


# Preserve the pre-Qt class name for callers that construct the widget directly.
WidgetApp = AuroraWindow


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
    tuis: list[TuiRegistration] = []
    routing_failed = False
    for endpoint in endpoints:
        client = OpenCodeClient(endpoint)
        try:
            store.bootstrap(endpoint.url, *client.bootstrap())
        except (OSError, ValueError, urllib.error.URLError, RpcError):
            continue
        try:
            tuis.extend(client.list_tuis())
        except Exception:
            # Diagnostics must survive any per-endpoint routing failure.
            routing_failed = True
    if seconds > 0:
        time.sleep(min(seconds, 5))
    snapshot_tuis = None if routing_failed and not tuis else tuis
    print(json.dumps(store.safe_snapshot(snapshot_tuis), ensure_ascii=False, indent=2))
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
