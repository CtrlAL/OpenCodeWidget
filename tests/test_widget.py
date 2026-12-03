import base64
import contextlib
import dataclasses
import io
import json
import os
from pathlib import Path
import subprocess
import threading
import time
import unittest
import uuid
from typing import Any
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QRect, QSize

import widget  # noqa: E402


class PinGeometryTests(unittest.TestCase):
    def test_pin_anchors_returns_eight_clockwise_points_for_one_monitor(self):
        anchors = widget.pin_anchors(QRect(0, 0, 1920, 1080), QSize(390, 206))

        self.assertEqual(
            list(anchors),
            [
                "top-left",
                "top",
                "top-right",
                "right",
                "bottom-right",
                "bottom",
                "bottom-left",
                "left",
            ],
        )
        self.assertEqual(anchors["top-left"], QPoint(0, 0))
        self.assertEqual(anchors["top"], QPoint(765, 0))
        self.assertEqual(anchors["top-right"], QPoint(1530, 0))
        self.assertEqual(anchors["right"], QPoint(1530, 437))
        self.assertEqual(anchors["bottom-right"], QPoint(1530, 874))
        self.assertEqual(anchors["bottom"], QPoint(765, 874))
        self.assertEqual(anchors["bottom-left"], QPoint(0, 874))
        self.assertEqual(anchors["left"], QPoint(0, 437))

    def test_pin_anchors_preserves_negative_screen_origin(self):
        anchors = widget.pin_anchors(QRect(-1920, -1080, 1920, 1080), QSize(390, 206))

        self.assertEqual(anchors["top-left"], QPoint(-1920, -1080))
        self.assertEqual(anchors["top"], QPoint(-1155, -1080))
        self.assertEqual(anchors["right"], QPoint(-390, -643))
        self.assertEqual(anchors["bottom-right"], QPoint(-390, -206))

    def test_pin_anchors_clamps_when_work_area_is_smaller_than_widget(self):
        anchors = widget.pin_anchors(QRect(100, 200, 80, 60), QSize(390, 206))

        self.assertEqual(set(anchors.values()), {QPoint(100, 200)})

    def test_nearest_pin_anchor_selects_each_anchor(self):
        anchors = widget.pin_anchors(QRect(0, 0, 1920, 1080), QSize(390, 206))

        for name, point in anchors.items():
            with self.subTest(name=name):
                selected_name, selected_point = widget.nearest_pin_anchor(
                    QPoint(point.x() + 1, point.y() - 1), anchors
                )
                self.assertEqual((selected_name, selected_point), (name, point))

    def test_nearest_pin_anchor_breaks_equal_distance_by_insertion_order(self):
        anchors = {
            "first": QPoint(0, 0),
            "second": QPoint(10, 0),
        }

        self.assertEqual(
            widget.nearest_pin_anchor(QPoint(5, 0), anchors),
            ("first", QPoint(0, 0)),
        )


def _sound_path(kind: str) -> str:
    return str(
        Path(widget.__file__).resolve().parent / "assets" / "sounds" / f"{kind}.wav"
    )


@contextlib.contextmanager
def _forbid_process_creation():
    forbidden = mock.Mock(
        side_effect=AssertionError("navigation must not start a process")
    )
    create_process = mock.Mock(
        side_effect=AssertionError("navigation must not call CreateProcessW")
    )
    shell_execute = mock.Mock(
        side_effect=AssertionError("navigation must not call ShellExecuteW")
    )
    with contextlib.ExitStack() as stack:
        for namespace, names in (
            (
                widget.subprocess,
                (
                    "Popen",
                    "run",
                    "call",
                    "check_call",
                    "check_output",
                    "getoutput",
                    "getstatusoutput",
                ),
            ),
            (
                widget.os,
                tuple(
                    name
                    for name in dir(widget.os)
                    if name in {"system", "popen", "startfile"}
                    or name.startswith(("spawn", "exec"))
                ),
            ),
        ):
            for name in names:
                if hasattr(namespace, name):
                    stack.enter_context(mock.patch.object(namespace, name, forbidden))

        windll = getattr(widget.ctypes, "windll", None)
        for library_name, function_name, replacement in (
            ("kernel32", "CreateProcessW", create_process),
            ("shell32", "ShellExecuteW", shell_execute),
        ):
            try:
                library = getattr(windll, library_name)
                getattr(library, function_name)
                stack.enter_context(
                    mock.patch.object(library, function_name, replacement)
                )
            except (AttributeError, OSError, TypeError):
                continue

        yield forbidden, create_process, shell_execute


class ProtocolTests(unittest.TestCase):
    def test_parse_service_status_accepts_only_loopback_http_url(self):
        self.assertEqual(
            widget.parse_service_status("http://127.0.0.1:28894\n"),
            "http://127.0.0.1:28894",
        )
        self.assertIsNone(widget.parse_service_status("https://example.com:28894"))

    def test_basic_auth_uses_fixed_opencode_username(self):
        expected = base64.b64encode(b"opencode:secret").decode("ascii")
        self.assertEqual(widget.basic_auth_header("secret"), f"Basic {expected}")

    def test_parse_sse_line_ignores_heartbeats_and_non_data_lines(self):
        self.assertIsNone(widget.parse_sse_line(": heartbeat"))
        self.assertIsNone(widget.parse_sse_line("event: message"))

    def test_parse_sse_line_returns_json_event(self):
        event = {"type": "session.status", "data": {"sessionID": "ses_1"}}
        self.assertEqual(
            widget.parse_sse_line("data: " + json.dumps(event)),
            event,
        )

    def test_parse_sse_line_rejects_invalid_or_unwanted_payloads(self):
        self.assertIsNone(widget.parse_sse_line("data: not-json"))
        self.assertIsNone(widget.parse_sse_line('data: ["not", "an", "event"]'))

    def test_reduce_event_discards_tool_arguments_and_permission_metadata(self):
        reduced_tool = widget.reduce_event(
            {
                "type": "session.tool.input.started",
                "data": {
                    "sessionID": "ses_1",
                    "id": "call_1",
                    "name": "bash",
                    "input": {"command": "secret"},
                },
            }
        )
        self.assertEqual(
            reduced_tool,
            {
                "type": "session.tool.input.started",
                "data": {"sessionID": "ses_1", "id": "call_1", "name": "bash"},
            },
        )
        reduced_permission = widget.reduce_event(
            {
                "type": "permission.asked",
                "data": {
                    "sessionID": "ses_1",
                    "id": "per_1",
                    "metadata": {"path": r"C:\secret"},
                },
            }
        )
        self.assertNotIn("metadata", reduced_permission["data"])

    def test_reduce_event_keeps_only_question_form_metadata(self):
        reduced = widget.reduce_event(
            {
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
        )
        self.assertEqual(
            reduced,
            {
                "type": "form.created",
                "data": {"id": "form_1", "sessionID": "ses_1", "kind": "question"},
            },
        )

    def test_reduce_event_drops_permission_reply_payload(self):
        reduced = widget.reduce_event(
            {
                "type": "permission.replied",
                "data": {"id": "per_1", "sessionID": "ses_1", "reply": "secret"},
            }
        )
        self.assertEqual(
            reduced,
            {
                "type": "permission.replied",
                "data": {"id": "per_1", "sessionID": "ses_1"},
            },
        )


    def test_reduce_event_form_created_falls_back_to_top_level_session_id(self):
        reduced = widget.reduce_event(
            {
                "type": "form.created",
                "data": {
                    "sessionID": "ses_outer",
                    "form": {
                        "id": "form_1",
                        "metadata": {"kind": "question"},
                        "prompt": "must never be kept",
                    },
                },
            }
        )
        self.assertEqual(
            reduced,
            {
                "type": "form.created",
                "data": {
                    "id": "form_1",
                    "sessionID": "ses_outer",
                    "kind": "question",
                },
            },
        )

    def test_reduce_event_form_created_drops_non_question_kind(self):
        reduced = widget.reduce_event(
            {
                "type": "form.created",
                "data": {
                    "form": {
                        "id": "form_2",
                        "sessionID": "ses_1",
                        "metadata": {"kind": "permission"},
                        "prompt": "must never be kept",
                    }
                },
            }
        )
        self.assertEqual(
            reduced,
            {
                "type": "form.created",
                "data": {"id": "form_2", "sessionID": "ses_1"},
            },
        )


class PresentationTests(unittest.TestCase):
    def test_format_duration_clamps_negative_values(self):
        self.assertEqual(widget.format_duration(-10), "00:00")
        self.assertEqual(widget.format_duration(65), "01:05")
        self.assertEqual(widget.format_duration(3661), "1:01:01")

    def test_drag_tracker_requires_more_than_four_pixels(self):
        tracker = widget.DragTracker(threshold=4)
        tracker.press(10, 10, 100, 100)
        self.assertFalse(tracker.move(14, 10))
        self.assertTrue(tracker.move(15, 10))
        self.assertEqual(tracker.window_position(15, 12), (105, 102))

    def test_drag_tracker_requires_active_press(self):
        tracker = widget.DragTracker(threshold=4)
        self.assertFalse(tracker.move(10, 0))

        tracker.press(10, 10, 100, 100)
        self.assertTrue(tracker.move(15, 10))
        tracker.cancel()

        self.assertFalse(tracker.active)
        self.assertFalse(tracker.dragged)
        self.assertFalse(tracker.move(20, 10))

    def test_drag_tracker_second_press_resets_dragged_state(self):
        tracker = widget.DragTracker(threshold=4)
        tracker.press(10, 10, 100, 100)
        self.assertTrue(tracker.move(15, 10))
        self.assertTrue(tracker.dragged)

        tracker.press(20, 20, 200, 200)

        self.assertFalse(tracker.move(24, 20))
        self.assertFalse(tracker.dragged)

    def test_indicator_visuals_cover_all_states(self):
        self.assertEqual(widget.indicator_visual("busy").symbol, "")
        self.assertTrue(widget.indicator_visual("busy").animated)
        self.assertEqual(widget.indicator_visual("idle").symbol, "✓")
        self.assertEqual(widget.indicator_visual("permission").symbol, "!")
        self.assertEqual(widget.indicator_visual("retry").symbol, "!")
        self.assertEqual(widget.indicator_visual("error").symbol, "×")

    def test_question_indicator_uses_question_icon(self):
        visual = widget.indicator_visual("question")
        self.assertEqual(visual.icon, "question-mark")
        self.assertFalse(visual.animated)

    def test_reconcile_keys_reports_reuse_additions_and_removals(self):
        result = widget.reconcile_keys(["a", "b"], ["b", "c"])
        self.assertEqual(result.reused, ("b",))
        self.assertEqual(result.added, ("c",))
        self.assertEqual(result.removed, ("a",))


class SessionStoreTests(unittest.TestCase):
    def setUp(self):
        self.store = widget.SessionStore(retention_seconds=120)
        self.server = "http://127.0.0.1:28894"
        self.session = {
            "id": "ses_root",
            "title": "Root session",
            "location": {"directory": r"F:\Projects\Alpha"},
            "time": {"busy": 1_700_000_000_000},
        }

    def test_bootstrap_restores_running_tool_and_pending_permission(self):
        messages = [
            {
                "type": "assistant",
                "content": [
                    {
                        "type": "tool",
                        "id": "call_1",
                        "name": "bash",
                        "state": {"status": "running", "input": {"secret": "ignored"}},
                        "time": {"ran": 1_700_000_000_000},
                    }
                ],
            }
        ]
        permissions = [{"id": "per_1", "sessionID": "ses_root"}]
        self.store.bootstrap(
            self.server,
            sessions=[self.session],
            active_ids={"ses_root"},
            messages={"ses_root": messages},
            permissions={"ses_root": permissions},
        )

        state = self.store.get(self.server, "ses_root")
        self.assertEqual(state.status, "permission")
        self.assertEqual(state.tool_name, "bash")
        self.assertNotIn("secret", state.tool_name)
        self.assertEqual(state.pending_permissions, {"per_1"})

    def test_busy_to_idle_emits_completed_signal_once(self):
        self.store.bootstrap(
            self.server,
            sessions=[self.session],
            active_ids={"ses_root"},
            messages={},
            permissions={},
        )
        event = {
            "type": "session.status",
            "data": {"sessionID": "ses_root", "status": {"type": "idle"}},
        }
        self.assertEqual(self.store.apply_event(self.server, event), {"completed"})
        self.assertEqual(self.store.apply_event(self.server, event), set())

    def test_permission_events_are_correlated_by_request_id(self):
        self.store.bootstrap(
            self.server,
            sessions=[self.session],
            active_ids=set(),
            messages={},
            permissions={},
        )
        asked = {
            "type": "permission.asked",
            "data": {"id": "per_1", "sessionID": "ses_root", "metadata": {"secret": "x"}},
        }
        replied = {
            "type": "permission.replied",
            "data": {"requestID": "per_1", "sessionID": "ses_root", "reply": "once"},
        }
        self.assertEqual(self.store.apply_event(self.server, asked), {"permission"})
        self.assertEqual(
            self.store.get(self.server, "ses_root").pending_permissions,
            {"per_1"},
        )
        self.assertEqual(self.store.apply_event(self.server, replied), set())
        self.assertEqual(
            self.store.get(self.server, "ses_root").pending_permissions,
            set(),
        )

    def test_tool_events_track_name_without_arguments_and_clear_by_call_id(self):
        self.store.bootstrap(
            self.server,
            sessions=[self.session],
            active_ids={"ses_root"},
            messages={},
            permissions={},
        )
        started = {
            "type": "session.tool.input.started",
            "data": {
                "sessionID": "ses_root",
                "id": "call_1",
                "name": "edit",
                "input": {"token": "must-not-be-kept"},
            },
        }
        self.store.apply_event(self.server, started)
        state = self.store.get(self.server, "ses_root")
        self.assertEqual(state.tool_name, "edit")
        self.assertFalse(hasattr(state, "tool_input"))

        self.store.apply_event(
            self.server,
            {
                "type": "session.tool.failed",
                "data": {"sessionID": "ses_root", "id": "call_1", "error": "ignored"},
            },
        )
        self.assertIsNone(state.tool_name)
        self.assertTrue(state.error)
        self.assertTrue(state.active)
        self.assertEqual(state.status, "busy")

    def test_visible_rows_group_child_under_parent(self):
        child = {
            "id": "ses_child",
            "parentID": "ses_root",
            "title": "Worker",
            "location": {"directory": r"F:\Projects\Alpha"},
            "time": {},
        }
        self.store.bootstrap(
            self.server,
            sessions=[child, self.session],
            active_ids={"ses_child"},
            messages={},
            permissions={},
        )
        rows = self.store.visible_rows(now=time.time())
        self.assertEqual([row.session_id for row in rows], ["ses_root", "ses_child"])
        self.assertEqual([row.depth for row in rows], [0, 1])

    def test_visible_rows_use_tui_current_sessions_as_roots(self):
        self.store.bootstrap(
            self.server,
            sessions=[
                {"id": "ses_open", "title": "Open", "location": {"directory": "C:/p"}},
                {"id": "ses_child", "parentID": "ses_open", "title": "Child"},
                {"id": "ses_active", "title": "Active elsewhere"},
            ],
            active_ids={"ses_active"},
            messages={},
            permissions={},
        )
        tuis = [
            widget.TuiRegistration("tui_1", 10, "C:/p", "ses_open"),
            widget.TuiRegistration("tui_2", 11, "C:/p", "ses_open"),
        ]
        rows = self.store.visible_rows(tuis)
        self.assertEqual([row.session_id for row in rows], ["ses_open", "ses_child"])

    def test_visible_roots_are_union_of_every_open_tui_tab(self):
        self.store.bootstrap(
            self.server,
            sessions=[
                {"id": "ses_one", "title": "One", "location": {"directory": "C:/p"}},
                {"id": "ses_two", "title": "Two", "location": {"directory": "C:/p"}},
                {"id": "ses_hidden", "title": "Hidden active"},
            ],
            active_ids={"ses_hidden"},
            messages={},
            permissions={},
        )
        registration = widget.TuiRegistration(
            "tui_1",
            10,
            "C:/p",
            "ses_one",
            self.server,
            open_session_ids=("ses_one", "ses_two"),
        )

        rows = self.store.visible_rows([registration])

        self.assertEqual(
            {row.session_id for row in rows if row.depth == 0},
            {"ses_one", "ses_two"},
        )
        self.assertNotIn("ses_hidden", {row.session_id for row in rows})

    def test_open_idle_root_remains_and_closed_idle_root_is_removed(self):
        self.store.bootstrap(
            self.server,
            sessions=[{"id": "ses_idle", "title": "Idle"}],
            active_ids=set(),
            messages={},
            permissions={},
        )
        opened = widget.TuiRegistration(
            "tui_1",
            10,
            "C:/p",
            "ses_idle",
            self.server,
            open_session_ids=("ses_idle",),
        )

        self.assertEqual(
            [row.session_id for row in self.store.visible_rows([opened])],
            ["ses_idle"],
        )
        self.assertEqual(self.store.visible_rows([]), [])

    def test_closed_busy_root_is_retained_until_first_true_idle(self):
        opened = widget.TuiRegistration(
            "tui_1",
            10,
            "C:/p",
            "ses_busy",
            self.server,
            open_session_ids=("ses_busy",),
        )
        self.store.bootstrap(
            self.server,
            sessions=[{"id": "ses_busy", "title": "Busy"}],
            active_ids={"ses_busy"},
            messages={},
            permissions={},
        )
        self.store.visible_rows([opened])

        self.assertEqual(
            [row.session_id for row in self.store.visible_rows([])],
            ["ses_busy"],
        )
        self.store.apply_event(
            self.server,
            {
                "type": "session.status",
                "data": {"sessionID": "ses_busy", "status": "idle"},
            },
        )
        self.assertEqual(self.store.visible_rows([]), [])

    def test_closed_question_root_is_removed_on_first_idle_event(self):
        opened = widget.TuiRegistration(
            "tui_1",
            10,
            "C:/p",
            "ses_waiting",
            self.server,
            open_session_ids=("ses_waiting",),
        )
        self.store.apply_event(
            self.server,
            {
                "type": "session.status",
                "data": {"sessionID": "ses_waiting", "status": "busy"},
            },
        )
        self.store.apply_event(
            self.server,
            {
                "type": "form.created",
                "data": {
                    "id": "form_1",
                    "sessionID": "ses_waiting",
                    "kind": "question",
                },
            },
        )
        self.store.visible_rows([opened])
        self.store.visible_rows([])
        self.store.apply_event(
            self.server,
            {
                "type": "session.status",
                "data": {"sessionID": "ses_waiting", "status": "idle"},
            },
        )

        self.assertEqual(self.store.visible_rows([]), [])
        self.assertEqual(
            self.store.get(self.server, "ses_waiting").pending_questions,
            {"form_1"},
        )

    def test_closed_permission_root_is_removed_on_first_idle_event(self):
        opened = widget.TuiRegistration(
            "tui_1",
            10,
            "C:/p",
            "ses_permission",
            self.server,
            open_session_ids=("ses_permission",),
        )
        self.store.apply_event(
            self.server,
            {
                "type": "permission.asked",
                "data": {
                    "id": "permission_1",
                    "sessionID": "ses_permission",
                },
            },
        )
        self.store.visible_rows([opened])
        self.store.visible_rows([])

        self.store.apply_event(
            self.server,
            {
                "type": "session.status",
                "data": {"sessionID": "ses_permission", "status": "idle"},
            },
        )

        self.assertEqual(self.store.visible_rows([]), [])
        self.assertEqual(
            self.store.get(self.server, "ses_permission").pending_permissions,
            {"permission_1"},
        )

    def test_idle_tombstone_clears_when_a_new_busy_cycle_starts(self):
        opened = widget.TuiRegistration(
            "tui_1",
            10,
            "C:/p",
            "ses_cycle",
            self.server,
            open_session_ids=("ses_cycle",),
        )
        for event in (
            {
                "type": "session.status",
                "data": {"sessionID": "ses_cycle", "status": "busy"},
            },
            {
                "type": "form.created",
                "data": {
                    "id": "form_cycle",
                    "sessionID": "ses_cycle",
                    "kind": "question",
                },
            },
        ):
            self.store.apply_event(self.server, event)
        self.store.visible_rows([opened])
        self.store.apply_event(
            self.server,
            {
                "type": "session.status",
                "data": {"sessionID": "ses_cycle", "status": "idle"},
            },
        )
        self.store.apply_event(
            self.server,
            {
                "type": "session.status",
                "data": {"sessionID": "ses_cycle", "status": "busy"},
            },
        )

        self.assertEqual(
            [row.session_id for row in self.store.visible_rows([])],
            ["ses_cycle"],
        )

    def test_idle_tombstone_does_not_survive_closed_reopen_cycle(self):
        opened = widget.TuiRegistration(
            "tui_1",
            10,
            "C:/p",
            "ses_reopen",
            self.server,
            open_session_ids=("ses_reopen",),
        )
        self.store.apply_event(
            self.server,
            {
                "type": "form.created",
                "data": {
                    "id": "form_reopen",
                    "sessionID": "ses_reopen",
                    "kind": "question",
                },
            },
        )
        self.store.visible_rows([opened])
        self.store.visible_rows([])
        self.store.apply_event(
            self.server,
            {
                "type": "session.status",
                "data": {"sessionID": "ses_reopen", "status": "idle"},
            },
        )
        self.assertEqual(self.store.visible_rows([]), [])

        self.store.visible_rows([opened])

        self.assertEqual(
            [row.session_id for row in self.store.visible_rows([])],
            ["ses_reopen"],
        )

    def test_active_descendants_whitelist_excludes_idle_and_error_even_if_open(self):
        child_ids = {
            "busy": "child_busy",
            "question": "child_question",
            "permission": "child_permission",
            "retry": "child_retry",
            "error": "child_error",
            "idle": "child_idle",
        }
        self.store.bootstrap(
            self.server,
            [
                {"id": "root", "title": "Root"},
                *[
                    {"id": session_id, "parentID": "root", "title": label}
                    for label, session_id in child_ids.items()
                ],
            ],
            set(),
            {},
            {},
        )
        events = [
            ("child_busy", "session.status", {"status": "busy"}),
            (
                "child_question",
                "form.created",
                {"id": "form_1", "kind": "question"},
            ),
            (
                "child_permission",
                "permission.asked",
                {"id": "permission_1"},
            ),
            ("child_retry", "session.status", {"status": "retry"}),
            ("child_error", "session.error", {}),
        ]
        for session_id, event_type, data in events:
            self.store.apply_event(
                self.server,
                {
                    "type": event_type,
                    "data": {"sessionID": session_id, **data},
                },
            )

        rows = self.store.active_descendants(
            self.store.get(self.server, "root"),
            current_ids={"child_idle", "child_error"},
        )

        self.assertEqual(
            {row.state.status for row in rows},
            {"busy", "question", "permission", "retry"},
        )
        self.assertEqual(
            {row.session_id for row in rows},
            {
                "child_busy",
                "child_question",
                "child_permission",
                "child_retry",
            },
        )

    def test_open_id_without_metadata_gets_privacy_safe_placeholder(self):
        registration = widget.TuiRegistration(
            "tui_1",
            10,
            r"C:\Synthetic\Project",
            "ses_placeholder",
            self.server,
            open_session_ids=("ses_placeholder",),
        )

        self.store.ensure_tui_roots([registration])
        state = self.store.get(self.server, "ses_placeholder")
        snapshot_text = json.dumps(self.store.safe_snapshot([registration]))

        self.assertEqual(state.title, "OpenCode session")
        self.assertEqual(state.directory, "")
        self.assertNotIn("ses_placeholder", state.title)
        self.assertNotIn("ses_placeholder", snapshot_text)
        self.assertNotIn(r"C:\Synthetic\Project", snapshot_text)

    def test_visible_rows_with_tui_without_current_session_hides_active_sessions(self):
        self.store.bootstrap(
            self.server,
            sessions=[self.session],
            active_ids={"ses_root"},
            messages={},
            permissions={},
        )
        tuis = [widget.TuiRegistration("tui_1", 10, "C:/p", None)]
        self.assertEqual(self.store.visible_rows(tuis), [])

    def test_visible_rows_scopes_tui_root_to_its_server(self):
        other_server = "http://127.0.0.1:28895"
        session = {"id": "ses_shared", "title": "Shared", "time": {}}
        self.store.bootstrap(
            self.server, [session], set(), {}, {}
        )
        self.store.bootstrap(
            other_server, [dict(session)], set(), {}, {}
        )
        registration = widget.TuiRegistration(
            "tui_a", 10, "C:/p", "ses_shared", self.server
        )

        rows = self.store.visible_rows([registration])

        self.assertEqual(
            [(row.state.server_url, row.session_id) for row in rows],
            [(self.server, "ses_shared")],
        )

    def test_visible_rows_distinguishes_explicit_empty_tuis_from_omitted(self):
        now = time.time()
        self.store.bootstrap(
            self.server,
            sessions=[self.session],
            active_ids={"ses_root"},
            messages={},
            permissions={},
        )
        self.assertEqual(self.store.visible_rows([], now=now), [])
        self.assertEqual(
            [row.session_id for row in self.store.visible_rows(now=now)],
            ["ses_root"],
        )

    def test_visible_rows_keeps_ancestors_for_tui_on_child_session(self):
        child = {
            "id": "ses_child",
            "parentID": "ses_root",
            "title": "Worker",
            "location": {"directory": r"F:\Projects\Alpha"},
        }
        self.store.bootstrap(
            self.server,
            sessions=[child, self.session],
            active_ids=set(),
            messages={},
            permissions={},
        )
        tuis = [
            widget.TuiRegistration("tui_1", 10, r"F:\Projects\Alpha", "ses_child")
        ]
        rows = self.store.visible_rows(tuis)
        self.assertEqual([row.session_id for row in rows], ["ses_root", "ses_child"])
        self.assertEqual([row.depth for row in rows], [0, 1])

    def test_form_created_emits_question_signal_once(self):
        event = {
            "type": "form.created",
            "data": {"id": "form_1", "sessionID": "ses_1", "kind": "question"},
        }
        self.assertEqual(
            self.store.apply_event("http://127.0.0.1:1", event),
            {"question"},
        )
        self.assertEqual(
            self.store.apply_event("http://127.0.0.1:1", event),
            set(),
        )

    def test_form_replied_clears_question_without_keeping_answer(self):
        created = {
            "type": "form.created",
            "data": {"id": "form_1", "sessionID": "ses_1", "kind": "question"},
        }
        replied = {
            "type": "form.replied",
            "data": {
                "id": "form_1",
                "sessionID": "ses_1",
                "ignored_payload": "ignored-marker",
            },
        }
        self.store.apply_event("http://127.0.0.1:1", created)
        self.assertEqual(self.store.apply_event("http://127.0.0.1:1", replied), set())
        state = self.store.get("http://127.0.0.1:1", "ses_1")
        self.assertEqual(state.pending_questions, set())
        self.assertNotIn("ignored-marker", str(vars(state)))
        self.assertNotIn("ignored-marker", str(self.store.safe_snapshot()))

    def test_form_cancelled_clears_question(self):
        created = {
            "type": "form.created",
            "data": {"id": "form_1", "sessionID": "ses_1", "kind": "question"},
        }
        cancelled = {
            "type": "form.cancelled",
            "data": {"id": "form_1", "sessionID": "ses_1"},
        }
        self.store.apply_event("http://127.0.0.1:1", created)
        self.assertEqual(
            self.store.apply_event("http://127.0.0.1:1", cancelled),
            set(),
        )
        self.assertEqual(
            self.store.get("http://127.0.0.1:1", "ses_1").pending_questions,
            set(),
        )

    def test_form_created_without_session_id_does_not_create_state(self):
        event = {"type": "form.created", "data": {"id": "form_1", "kind": "question"}}
        self.assertEqual(self.store.apply_event("http://127.0.0.1:1", event), set())
        self.assertIsNone(self.store.find("http://127.0.0.1:1", "form_1"))
        self.assertEqual(self.store.safe_snapshot(), [])

    def test_form_created_with_non_question_kind_is_ignored(self):
        event = {
            "type": "form.created",
            "data": {"id": "form_1", "sessionID": "ses_1", "kind": "other"},
        }
        self.assertEqual(self.store.apply_event("http://127.0.0.1:1", event), set())
        state = self.store.get("http://127.0.0.1:1", "ses_1")
        self.assertEqual(state.pending_questions, set())
        self.assertEqual(state.status, "idle")

    def test_reply_keeps_other_pending_questions_in_same_session(self):
        def created(form_id):
            return {
                "type": "form.created",
                "data": {"id": form_id, "sessionID": "ses_1", "kind": "question"},
            }

        def replied(form_id):
            return {
                "type": "form.replied",
                "data": {"id": form_id, "sessionID": "ses_1"},
            }

        self.assertEqual(
            self.store.apply_event("http://127.0.0.1:1", created("form_1")),
            {"question"},
        )
        self.assertEqual(
            self.store.apply_event("http://127.0.0.1:1", created("form_2")),
            {"question"},
        )
        self.store.apply_event("http://127.0.0.1:1", replied("form_1"))
        state = self.store.get("http://127.0.0.1:1", "ses_1")
        self.assertEqual(state.pending_questions, {"form_2"})
        self.assertEqual(state.status, "question")
        self.store.apply_event("http://127.0.0.1:1", replied("form_2"))
        self.assertEqual(state.pending_questions, set())

    def test_safe_snapshot_reports_question_and_tui_count_without_routing_details(self):
        session = {**self.session, "parentID": "ses_parent"}
        self.store.bootstrap(
            self.server, [session], {"ses_root"}, {}, {}
        )
        self.store.apply_event(
            self.server,
            {
                "type": "form.created",
                "data": {"id": "form_secret", "sessionID": "ses_root", "kind": "question"},
            },
        )
        registrations = [
            widget.TuiRegistration("tui_secret_a", 4141, r"F:\Private\Alpha", "ses_root"),
            widget.TuiRegistration("tui_secret_b", 5151, r"F:\Private\Alpha", "ses_root"),
            widget.TuiRegistration("tui_other", 6161, r"F:\Private\Alpha", "ses_other"),
        ]

        rows = self.store.safe_snapshot(registrations)

        self.assertEqual(len(rows), 1)
        self.assertIs(rows[0]["question"], True)
        self.assertEqual(rows[0]["tui_count"], 2)
        text = json.dumps(rows)
        for secret in (
            "ses_root",
            "ses_parent",
            "tui_secret_a",
            "tui_secret_b",
            "4141",
            "5151",
            r"F:\Private\Alpha",
            "form_secret",
        ):
            self.assertNotIn(secret, text)
        self.assertNotIn("session", rows[0])
        self.assertNotIn("parent", rows[0])

    def test_safe_snapshot_counts_tuis_only_for_their_server(self) -> None:
        other_server = "http://127.0.0.1:28895"
        shared_id = "ses_shared"
        for server in (self.server, other_server):
            self.store.bootstrap(
                server,
                [
                    {
                        "id": shared_id,
                        "title": "Shared",
                        "location": {"directory": r"F:\Projects\Alpha"},
                    }
                ],
                {shared_id},
                {},
                {},
            )
        registrations = [
            widget.TuiRegistration(
                "tui_a", 10, r"F:\Projects\Alpha", shared_id, self.server
            ),
            widget.TuiRegistration(
                "tui_b", 11, r"F:\Projects\Alpha", shared_id, other_server
            ),
        ]

        rows = self.store.safe_snapshot(registrations)

        self.assertEqual(len(rows), 2)
        self.assertEqual([row["tui_count"] for row in rows], [1, 1])
        self.assertTrue(all("server" not in row for row in rows))

    def test_idle_while_question_pending_still_emits_completed(self):
        busy = {
            "type": "session.status",
            "data": {"sessionID": "ses_1", "status": {"type": "busy"}},
        }
        created = {
            "type": "form.created",
            "data": {"id": "form_1", "sessionID": "ses_1", "kind": "question"},
        }
        idle = {
            "type": "session.status",
            "data": {"sessionID": "ses_1", "status": {"type": "idle"}},
        }
        self.store.apply_event("http://127.0.0.1:1", busy)
        self.assertEqual(self.store.apply_event("http://127.0.0.1:1", created), {"question"})
        self.assertEqual(self.store.apply_event("http://127.0.0.1:1", idle), {"completed"})
        state = self.store.get("http://127.0.0.1:1", "ses_1")
        self.assertEqual(state.pending_questions, {"form_1"})
        self.assertEqual(state.status, "question")

    def test_question_started_keeps_oldest_wait_until_last_form_is_closed(self) -> None:
        def created(form_id: str) -> dict[str, Any]:
            return {
                "type": "form.created",
                "data": {
                    "id": form_id,
                    "sessionID": "ses_1",
                    "kind": "question",
                },
            }

        def replied(form_id: str) -> dict[str, Any]:
            return {
                "type": "form.replied",
                "data": {"id": form_id, "sessionID": "ses_1"},
            }

        with mock.patch.object(widget.time, "time", side_effect=[100, 101, 102, 103]):
            self.store.apply_event("http://127.0.0.1:1", created("form_1"))
            state = self.store.get("http://127.0.0.1:1", "ses_1")
            self.assertEqual(state.question_started, 100)
            self.store.apply_event("http://127.0.0.1:1", created("form_2"))
            self.assertEqual(state.question_started, 100)
            self.store.apply_event("http://127.0.0.1:1", replied("form_1"))
            self.assertEqual(state.question_started, 100)
            self.store.apply_event("http://127.0.0.1:1", replied("form_2"))
            self.assertIsNone(state.question_started)

    def test_idle_event_does_not_clear_a_pending_question(self) -> None:
        with mock.patch.object(widget.time, "time", side_effect=[100, 101]):
            self.store.apply_event(
                "http://127.0.0.1:1",
                {
                    "type": "form.created",
                    "data": {
                        "id": "form_1",
                        "sessionID": "ses_1",
                        "kind": "question",
                    },
                },
            )
            self.store.apply_event(
                "http://127.0.0.1:1",
                {"type": "session.status", "data": {"sessionID": "ses_1", "status": "idle"}},
            )
        state = self.store.get("http://127.0.0.1:1", "ses_1")
        self.assertEqual(state.status, "question")
        self.assertEqual(state.pending_questions, {"form_1"})
        self.assertEqual(state.question_started, 100)

    def test_safe_snapshot_does_not_expose_question_timing(self) -> None:
        self.store.bootstrap(self.server, [self.session], set(), {}, {})
        self.store.apply_event(
            self.server,
            {
                "type": "form.created",
                "data": {"id": "form_1", "sessionID": "ses_root", "kind": "question"},
            },
        )
        rows = self.store.safe_snapshot()
        self.assertEqual(rows[0]["question"], True)
        self.assertNotIn("question_started", rows[0])


class SessionStateTests(unittest.TestCase):
    def test_question_status_has_priority_over_busy(self):
        state = widget.SessionState(
            server_url="http://127.0.0.1:28894",
            session_id="ses_1",
            active=True,
            pending_questions={"form_1"},
        )
        self.assertEqual(state.status, "question")

    def test_status_priority_is_question_permission_retry_busy_error_idle(self) -> None:
        cases = (
            (
                "question over permission",
                dict(pending_questions={"q1"}, pending_permissions={"p1"}),
                "question",
            ),
            (
                "permission over retry",
                dict(retrying=True, pending_permissions={"p1"}),
                "permission",
            ),
            (
                "retry over busy",
                dict(active=True, retrying=True),
                "retry",
            ),
            (
                "busy over error with active",
                dict(error=True, active=True),
                "busy",
            ),
            (
                "busy over error with tools",
                dict(error=True, tools={"call_1": ("edit", 1.0)}),
                "busy",
            ),
            (
                "pure error",
                dict(error=True),
                "error",
            ),
            (
                "idle",
                {},
                "idle",
            ),
        )
        for name, kwargs, expected in cases:
            with self.subTest(name=name):
                state = widget.SessionState(
                    server_url="http://127.0.0.1:28894",
                    session_id="ses_1",
                    **kwargs,
                )
                self.assertEqual(state.status, expected)


class TuiPollWorkerTests(unittest.TestCase):
    def setUp(self) -> None:
        import queue
        import threading

        self.server = "http://127.0.0.1:28894"
        self.endpoint = widget.ServiceEndpoint(self.server, "secret")
        self.output: queue.Queue[tuple[str, str, object, str]] = queue.Queue()
        self.stop = threading.Event()
        self.generation = "poll-gen-1"
        self.registration = widget.TuiRegistration(
            "tui_a", 10, "C:/p", "ses_a", self.server
        )

    def _run_worker(self, client: Any) -> None:
        with mock.patch.object(widget, "OpenCodeClient", return_value=client) as factory:
            worker = widget.TuiPollWorker(
                self.endpoint, self.output, self.stop, self.generation, interval=0
            )
            worker.run()
        factory.assert_called_once_with(self.endpoint)

    def test_poll_interval_constant_is_under_registry_ttl(self) -> None:
        self.assertGreater(widget.TUI_POLL_INTERVAL, 0)
        self.assertLess(widget.TUI_POLL_INTERVAL, 10.0)

    def test_poll_worker_polls_repeatedly_and_bootstraps_only_on_routing_change(self) -> None:
        client = mock.Mock()
        changed = dataclasses.replace(self.registration, current_session_id="ses_b")
        calls = {"list": 0, "bootstrap": 0}

        def list_tuis() -> list[widget.TuiRegistration]:
            calls["list"] += 1
            if calls["list"] < 3:
                return [self.registration]
            return [changed]

        def bootstrap(*_args: Any, **_kwargs: Any) -> tuple[list, set, dict, dict]:
            calls["bootstrap"] += 1
            if calls["bootstrap"] == 2:
                self.stop.set()
            return [], set(), {}, {}

        client.list_tuis.side_effect = list_tuis
        client.bootstrap.side_effect = bootstrap

        self._run_worker(client)
        events = [self.output.get_nowait() for _ in range(self.output.qsize())]

        self.assertEqual(calls["list"], 3)
        self.assertEqual(
            [event[0] for event in events],
            ["tuis", "bootstrap", "tuis", "tuis", "bootstrap"],
        )
        self.assertTrue(all(len(event) == 4 for event in events))
        self.assertEqual({event[3] for event in events}, {self.generation})
        self.assertEqual(
            client.bootstrap.call_args_list,
            [
                mock.call(root_ids=["ses_a"]),
                mock.call(root_ids=["ses_b"]),
            ],
        )
        client.request.assert_not_called()

    def test_poll_worker_emits_success_after_error_even_without_routing_change(self) -> None:
        client = mock.Mock()
        calls = {"list": 0}

        def list_tuis() -> list[widget.TuiRegistration]:
            calls["list"] += 1
            if calls["list"] == 1:
                raise RuntimeError("rpc-down")
            return [self.registration]

        def bootstrap(*_args: Any, **_kwargs: Any) -> tuple[list, set, dict, dict]:
            self.stop.set()
            return [], set(), {}, {}

        client.list_tuis.side_effect = list_tuis
        client.bootstrap.side_effect = bootstrap

        self._run_worker(client)
        events = [self.output.get_nowait() for _ in range(self.output.qsize())]

        self.assertEqual(calls["list"], 2)
        self.assertEqual([event[0] for event in events], ["tuis_error", "tuis", "bootstrap"])
        self.assertTrue(all(len(event) == 4 for event in events))
        self.assertEqual({event[3] for event in events}, {self.generation})
        client.bootstrap.assert_called_once_with(root_ids=["ses_a"])

    def test_poll_worker_bootstraps_union_of_open_tabs(self) -> None:
        client = mock.Mock()
        registration = dataclasses.replace(
            self.registration,
            open_session_ids=("ses_a", "ses_b"),
        )
        client.list_tuis.return_value = [registration]

        def bootstrap(*_args: Any, **_kwargs: Any) -> tuple[list, set, dict, dict]:
            self.stop.set()
            return [], set(), {}, {}

        client.bootstrap.side_effect = bootstrap

        self._run_worker(client)

        client.bootstrap.assert_called_once_with(root_ids=["ses_a", "ses_b"])


class ProcessSelectionTests(unittest.TestCase):
    def test_real_fast_process_snapshot_never_uses_creation_entry_points(self):
        with _forbid_process_creation() as (
            forbidden,
            create_process,
            shell_execute,
        ):
            processes = widget.list_processes()

        self.assertIsInstance(processes, list)
        self.assertTrue(all(isinstance(item, widget.ProcessInfo) for item in processes))
        forbidden.assert_not_called()
        create_process.assert_not_called()
        shell_execute.assert_not_called()

    def test_fast_process_snapshot_never_enriches_command_lines(self):
        processes = [
            widget.ProcessInfo(20, 30, "opencode.exe"),
            widget.ProcessInfo(30, 1, "WindowsTerminal.exe"),
        ]
        with (
            mock.patch.object(
                widget, "_list_processes_toolhelp", return_value=processes
            ) as toolhelp,
            mock.patch.object(
                widget,
                "_run_hidden",
                side_effect=AssertionError("fast snapshot must not run subprocesses"),
            ) as run_hidden,
        ):
            result = widget.list_processes()

        self.assertEqual(result, processes)
        toolhelp.assert_called_once_with()
        run_hidden.assert_not_called()

    def test_command_line_enrichment_remains_available_for_discovery(self):
        processes = [
            widget.ProcessInfo(20, 30, "opencode.exe"),
            widget.ProcessInfo(30, 1, "WindowsTerminal.exe"),
        ]
        completed = subprocess.CompletedProcess(
            [],
            0,
            stdout=json.dumps(
                {
                    "ProcessId": 20,
                    "CommandLine": 'opencode.exe "F:\\Projects\\Alpha"',
                }
            ),
            stderr="",
        )
        with (
            mock.patch.object(widget, "list_processes", return_value=processes),
            mock.patch.object(widget, "_run_hidden", return_value=completed) as run_hidden,
        ):
            result = widget.list_processes_with_command_lines()

        self.assertEqual(result[0].command_line, 'opencode.exe "F:\\Projects\\Alpha"')
        self.assertEqual(result[1].command_line, "")
        self.assertEqual(run_hidden.call_args.args[0][0].lower(), "powershell")

    def test_choose_tui_prefers_absolute_directory_in_command_line(self):
        processes = [
            widget.ProcessInfo(10, 1, "opencode.exe", "opencode.exe serve --service"),
            widget.ProcessInfo(
                20,
                2,
                "opencode.exe",
                r'opencode.exe "F:\Projects\Alpha"',
            ),
            widget.ProcessInfo(30, 3, "opencode.exe", "opencode.exe"),
        ]
        selected = widget.choose_tui_process(processes, r"F:\Projects\Alpha")
        self.assertEqual(selected.pid, 20)

    def test_choose_tui_returns_none_when_candidates_are_ambiguous(self):
        processes = [
            widget.ProcessInfo(20, 2, "opencode.exe", "opencode.exe"),
            widget.ProcessInfo(30, 3, "opencode.exe", "opencode.exe"),
        ]
        self.assertIsNone(widget.choose_tui_process(processes, r"F:\Projects\Alpha"))

    def test_choose_terminal_window_prefers_terminal_host_over_shell_window(self):
        processes = [
            widget.ProcessInfo(20, 30, "opencode.exe", "opencode.exe"),
            widget.ProcessInfo(30, 40, "powershell.exe", "powershell.exe"),
            widget.ProcessInfo(40, 1, "WindowsTerminal.exe", "wt.exe"),
        ]
        windows = [
            widget.WindowInfo(300, 30, ""),
            widget.WindowInfo(400, 40, "Alpha - Windows Terminal"),
        ]
        selected = widget.choose_terminal_window(processes, windows, 20)
        self.assertEqual(selected.hwnd, 400)


class Win32ActivationTests(unittest.TestCase):
    """Focusing an existing terminal must not change its window state."""

    HWND = 4242
    SW_RESTORE = 9

    @contextlib.contextmanager
    def _win32(self, iconic: bool, zoomed: bool = False):
        user32 = mock.Mock()
        user32.IsIconic.return_value = iconic
        user32.IsZoomed.return_value = zoomed
        user32.GetForegroundWindow.return_value = 9001
        user32.GetWindowThreadProcessId.return_value = 77
        user32.AttachThreadInput.return_value = True
        user32.SetForegroundWindow.return_value = True
        kernel32 = mock.Mock()
        kernel32.GetCurrentThreadId.return_value = 55
        windll = mock.Mock(user32=user32, kernel32=kernel32)
        with (
            mock.patch.object(widget.os, "name", "nt"),
            mock.patch.object(widget.ctypes, "windll", windll, create=True),
        ):
            yield user32, kernel32

    def test_visible_windows_are_focused_without_show_window(self) -> None:
        for zoomed in (False, True):
            with self.subTest(zoomed=zoomed), self._win32(
                iconic=False, zoomed=zoomed
            ) as (user32, _):
                activated = widget.activate_window(self.HWND)

            self.assertTrue(activated)
            user32.ShowWindow.assert_not_called()
            user32.IsIconic.assert_called_once_with(self.HWND)
            user32.IsZoomed.assert_not_called()
            user32.SetForegroundWindow.assert_called_once_with(self.HWND)

    def test_minimized_window_is_restored_once_then_focused(self) -> None:
        with self._win32(iconic=True) as (user32, _):
            activated = widget.activate_window(self.HWND)

        self.assertTrue(activated)
        user32.IsIconic.assert_called_once_with(self.HWND)
        user32.ShowWindow.assert_called_once_with(self.HWND, self.SW_RESTORE)
        user32.SetForegroundWindow.assert_called_once_with(self.HWND)


class NavigationTests(unittest.TestCase):
    def _client(self):
        return widget.OpenCodeClient(
            widget.ServiceEndpoint("http://127.0.0.1:28894", "secret")
        )

    def test_rpc_posts_input_with_basic_auth(self):
        client = self._client()
        captured = {}

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, *_args):
                return json.dumps({"output": {"acknowledged": True}}).encode()

        def fake_urlopen(request, timeout=0):
            captured["url"] = request.full_url
            captured["method"] = request.get_method()
            captured["body"] = json.loads(request.data.decode())
            captured["auth"] = request.get_header("Authorization")
            return Response()

        from unittest import mock

        with mock.patch.object(widget.urllib.request, "urlopen", fake_urlopen):
            output = client.rpc(
                "aurora-navigation",
                "selectSession",
                {"sessionID": "ses_1", "targetTuiID": "tui_a"},
            )

        self.assertEqual(output, {"acknowledged": True})
        self.assertEqual(
            captured["url"],
            "http://127.0.0.1:28894/api/rpc/aurora-navigation/selectSession",
        )
        self.assertEqual(captured["method"], "POST")
        self.assertEqual(
            captured["body"],
            {"input": {"sessionID": "ses_1", "targetTuiID": "tui_a"}},
        )
        self.assertTrue(captured["auth"].startswith("Basic "))

    def test_rpc_maps_typed_error_without_echoing_content(self):
        import io
        import urllib.error
        from unittest import mock

        client = self._client()
        error = urllib.error.HTTPError(
            "http://127.0.0.1:28894/api/rpc/aurora-navigation/selectSession",
            404,
            "Not Found",
            None,
            io.BytesIO(
                b'{"_tag":"RpcError","type":"target_not_found","message":"private prompt text"}'
            ),
        )
        with mock.patch.object(widget.urllib.request, "urlopen", side_effect=error):
            with self.assertRaises(widget.RpcError) as caught:
                client.rpc("aurora-navigation", "selectSession", {})

        self.assertEqual(caught.exception.kind, "target_not_found")
        self.assertNotIn("private prompt text", str(caught.exception))

    def test_bootstrap_fetches_tui_roots_even_when_idle(self):
        client = self._client()

        def response(path):
            if path == "/api/session/active":
                return {"data": {"ses_active": {"type": "idle"}}}
            if path == "/api/session/ses_open":
                return {
                    "data": {
                        "id": "ses_open",
                        "location": {"directory": "C:/p"},
                    }
                }
            return {"data": []}

        with mock.patch.object(client, "get_json", side_effect=response) as get_json:
            sessions, active_ids, _, _ = client.bootstrap(root_ids=["ses_open"])

        self.assertEqual([item["id"] for item in sessions], ["ses_open"])
        self.assertEqual(active_ids, {"ses_active"})
        get_json.assert_any_call("/api/session/ses_open")

    def test_parse_tui_registrations_keeps_only_routing_metadata(self):
        server = "http://127.0.0.1:28894"
        registrations = widget.parse_tui_registrations(
            {
                "tuis": [
                    {
                        "tuiInstanceID": "tui_a",
                        "pid": 10,
                        "directory": r"F:\Projects\Alpha",
                        "currentSessionID": "ses_root",
                        "prompt": "must not be retained",
                    },
                    {"tuiInstanceID": "tui_b", "pid": "bad", "directory": ""},
                    {"pid": 30, "directory": r"F:\Projects\Beta"},
                ]
            },
            server,
        )
        self.assertEqual(len(registrations), 1)
        self.assertEqual(registrations[0].tui_instance_id, "tui_a")
        self.assertEqual(registrations[0].current_session_id, "ses_root")
        self.assertEqual(registrations[0].server_url, server)
        self.assertFalse(hasattr(registrations[0], "prompt"))

    def test_parse_tui_registrations_distinguishes_absent_from_explicit_empty_tabs(self):
        common = {
            "tuiInstanceID": "tui_a",
            "pid": 10,
            "directory": r"C:\Synthetic\Project",
            "currentSessionID": "ses_current",
        }

        legacy = widget.parse_tui_registrations({"tuis": [common]})[0]
        explicit_empty = widget.parse_tui_registrations(
            {"tuis": [{**common, "openSessionIDs": []}]}
        )[0]

        self.assertEqual(legacy.open_session_ids, ("ses_current",))
        self.assertEqual(explicit_empty.open_session_ids, ())

    def test_parse_tui_registrations_filters_malformed_open_tabs_to_immutable_tuple(self):
        registration = widget.parse_tui_registrations(
            {
                "tuis": [
                    {
                        "tuiInstanceID": "tui_a",
                        "pid": 10,
                        "directory": r"C:\Synthetic\Project",
                        "currentSessionID": "ses_current",
                        "openSessionIDs": [
                            "ses_one",
                            "",
                            42,
                            "ses_one",
                            "ses_two",
                        ],
                    }
                ]
            }
        )[0]

        self.assertEqual(registration.open_session_ids, ("ses_one", "ses_two"))
        with self.assertRaises((AttributeError, TypeError)):
            registration.open_session_ids += ("ses_three",)

    def test_direct_registration_copies_normalizes_and_deduplicates_open_tabs(self):
        source = ["ses_one", "", 42, "ses_one", "ses_two"]

        registration = widget.TuiRegistration(
            "tui_a",
            10,
            r"C:\Synthetic\Project",
            "ses_one",
            open_session_ids=source,
        )
        source.append("ses_after")

        self.assertIsInstance(registration.open_session_ids, tuple)
        self.assertEqual(registration.open_session_ids, ("ses_one", "ses_two"))

    def test_choose_tui_registration_prefers_owner_currently_on_target(self):
        registrations = [
            widget.TuiRegistration(
                "tui_b",
                20,
                r"C:\Synthetic\Project",
                "ses_other",
                open_session_ids=("ses_target", "ses_other"),
            ),
            widget.TuiRegistration(
                "tui_a",
                10,
                r"C:\Synthetic\Project",
                "ses_target",
                open_session_ids=("ses_target",),
            ),
        ]

        choice = widget.choose_tui_registration(
            registrations,
            directory=r"C:\Synthetic\Project",
            root_session_id="ses_target",
            session_id="ses_target",
        )

        self.assertEqual(choice.reason, "ok")
        self.assertEqual(choice.registration.tui_instance_id, "tui_a")

    def test_choose_tui_registration_prefers_current_root_session(self):
        registrations = [
            widget.TuiRegistration("tui_a", 10, r"F:\Projects\Alpha", "ses_root"),
            widget.TuiRegistration("tui_b", 20, r"F:\Projects\Alpha", "ses_other"),
            widget.TuiRegistration("tui_c", 30, r"F:\Projects\Beta", "ses_root"),
        ]
        choice = widget.choose_tui_registration(
            registrations,
            directory=r"f:\projects\alpha",
            root_session_id="ses_root",
            session_id="ses_child",
        )
        self.assertEqual(choice.reason, "ok")
        self.assertEqual(choice.registration.tui_instance_id, "tui_a")

    def test_choose_tui_registration_rejects_ambiguous_matches(self):
        registrations = [
            widget.TuiRegistration("tui_a", 10, r"F:\Projects\Alpha", "ses_other"),
            widget.TuiRegistration("tui_b", 20, r"F:\Projects\Alpha", "ses_third"),
            widget.TuiRegistration("tui_c", 30, r"F:\Projects\Alpha", None),
        ]
        choice = widget.choose_tui_registration(
            registrations,
            directory=r"F:\Projects\Alpha",
            root_session_id="ses_root",
            session_id="ses_child",
        )
        self.assertEqual(choice.reason, "ambiguous")
        self.assertIsNone(choice.registration)

    def test_select_session_requires_explicit_acknowledgement(self):
        from unittest import mock

        client = self._client()
        with mock.patch.object(client, "rpc", return_value={}):
            with self.assertRaises(widget.RpcError) as caught:
                client.select_session("tui_a", "ses_1", "req_1")
        self.assertEqual(caught.exception.kind, "selection_not_acknowledged")

    def test_choose_tui_registration_reports_missing_tui(self):
        choice = widget.choose_tui_registration(
            [widget.TuiRegistration("tui_c", 30, r"F:\Projects\Beta", "ses_root")],
            directory=r"F:\Projects\Alpha",
            root_session_id="ses_root",
            session_id="ses_child",
        )
        self.assertEqual(choice.reason, "no_tui")
        self.assertIsNone(choice.registration)


class DumpStateTests(unittest.TestCase):
    def test_dump_state_uses_fresh_tuis_and_suppresses_rpc_errors(self) -> None:
        server = "http://127.0.0.1:28894"
        endpoint = widget.ServiceEndpoint(server, "secret")
        session = {
            "id": "ses_root",
            "title": "Root session",
            "location": {"directory": r"F:\Private\Alpha"},
        }
        client = mock.Mock()
        client.bootstrap.return_value = ([session], {"ses_root"}, {}, {})
        client.list_tuis.return_value = [
            widget.TuiRegistration("tui_secret", 4242, r"F:\Private\Alpha", "ses_root")
        ]
        stdout = io.StringIO()
        with (
            mock.patch.object(widget, "discover_services", return_value=[endpoint]),
            mock.patch.object(widget, "OpenCodeClient", return_value=client),
            contextlib.redirect_stdout(stdout),
        ):
            self.assertEqual(widget.dump_state(seconds=0), 0)
        rows = json.loads(stdout.getvalue())
        self.assertEqual(len(rows), 1)
        self.assertIs(rows[0]["question"], False)
        self.assertEqual(rows[0]["tui_count"], 1)
        self.assertNotIn("tui_secret", stdout.getvalue())
        self.assertNotIn(r"F:\Private\Alpha", stdout.getvalue())

        client.list_tuis.side_effect = widget.RpcError("unavailable")
        stdout = io.StringIO()
        with (
            mock.patch.object(widget, "discover_services", return_value=[endpoint]),
            mock.patch.object(widget, "OpenCodeClient", return_value=client),
            contextlib.redirect_stdout(stdout),
        ):
            self.assertEqual(widget.dump_state(seconds=0), 0)
        self.assertEqual(json.loads(stdout.getvalue())[0]["tui_count"], 0)


class NavigationThreadingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self) -> None:
        self.window = widget.AuroraWindow(autostart=False)
        self.server = "http://127.0.0.1:28894"
        self.other_server = "http://127.0.0.1:28895"
        self.window.active_service_urls = {self.server, self.other_server}
        self.root = widget.SessionState(
            server_url=self.server,
            session_id="ses_root",
            title="Root session",
            directory=r"F:\Projects\Alpha",
        )
        self.child = widget.SessionState(
            server_url=self.server,
            session_id="ses_child",
            title="Worker",
            directory=r"F:\Projects\Alpha",
            parent_id="ses_root",
        )
        self.window.store._sessions[(self.server, "ses_root")] = self.root
        self.window.store._sessions[(self.server, "ses_child")] = self.child
        self.client = widget.OpenCodeClient(
            widget.ServiceEndpoint(self.server, "secret")
        )
        self.window.clients[self.server] = self.client

    def tearDown(self) -> None:
        self.window.close()

    def _assert_waiting_root_closes_on_idle_in_one_drain(
        self, waiting_kind: str, order: tuple[str, str]
    ) -> None:
        window = widget.AuroraWindow(autostart=False)
        try:
            window.active_service_urls = {self.server}
            registration = widget.TuiRegistration(
                "tui_race",
                4242,
                r"C:\Synthetic\Project",
                "ses_race",
                self.server,
                open_session_ids=("ses_race",),
            )
            window.tui_roots = [registration]
            window.store.apply_event(
                self.server,
                {
                    "type": "session.status",
                    "data": {"sessionID": "ses_race", "status": "busy"},
                },
            )
            if waiting_kind == "question":
                waiting_event = {
                    "type": "form.created",
                    "data": {
                        "id": "form_1",
                        "sessionID": "ses_race",
                        "kind": "question",
                    },
                }
            else:
                waiting_event = {
                    "type": "permission.asked",
                    "data": {
                        "id": "permission_1",
                        "sessionID": "ses_race",
                    },
                }
            window.store.apply_event(self.server, waiting_event)
            window._render()
            self.assertIn((self.server, "ses_race"), window.cards)

            queued = {
                "close": (
                    "tuis",
                    self.server,
                    widget.TuiPollObservation((), 1.0),
                ),
                "idle": (
                    "event",
                    self.server,
                    {
                        "type": "session.status",
                        "data": {
                            "sessionID": "ses_race",
                            "status": "idle",
                        },
                    },
                ),
            }
            for kind in order:
                window.events.put(queued[kind])

            with mock.patch.object(window.sounds, "play"):
                window._drain_events()

            self.assertNotIn((self.server, "ses_race"), window.cards)
            state = window.store.get(self.server, "ses_race")
            if waiting_kind == "question":
                self.assertEqual(state.pending_questions, {"form_1"})
            else:
                self.assertEqual(
                    state.pending_permissions,
                    {"permission_1"},
                )
        finally:
            window.close()

    def test_one_drain_closes_question_root_on_idle_in_both_orders(self) -> None:
        for order in (("close", "idle"), ("idle", "close")):
            with self.subTest(order=order):
                self._assert_waiting_root_closes_on_idle_in_one_drain(
                    "question", order
                )

    def test_one_drain_closes_permission_root_on_idle_in_both_orders(self) -> None:
        for order in (("close", "idle"), ("idle", "close")):
            with self.subTest(order=order):
                self._assert_waiting_root_closes_on_idle_in_one_drain(
                    "permission", order
                )

    def test_one_drain_keeps_open_question_root_visible_after_idle(self) -> None:
        registration = widget.TuiRegistration(
            "tui_open",
            4242,
            r"C:\Synthetic\Project",
            "ses_open",
            self.server,
            open_session_ids=("ses_open",),
        )
        self.window.tui_roots = [registration]
        self.window.store.apply_event(
            self.server,
            {
                "type": "session.status",
                "data": {"sessionID": "ses_open", "status": "busy"},
            },
        )
        self.window.store.apply_event(
            self.server,
            {
                "type": "form.created",
                "data": {
                    "id": "form_open",
                    "sessionID": "ses_open",
                    "kind": "question",
                },
            },
        )
        self.window._render()
        self.window.events.put(
            (
                "event",
                self.server,
                {
                    "type": "session.status",
                    "data": {"sessionID": "ses_open", "status": "idle"},
                },
            )
        )

        with mock.patch.object(self.window.sounds, "play"):
            self.window._drain_events()

        self.assertIn((self.server, "ses_open"), self.window.cards)

    def _captured_snapshot(
        self, *, tui_id: str | None = None, tui_pid: int | None = None
    ) -> object:
        captured = []

        class FakeThread:
            def __init__(self, *, target, args, daemon):
                captured.append((target, args, daemon))

            def start(self):
                return None

        with mock.patch.object(widget.threading, "Thread", FakeThread):
            self.window.focus_session(
                self.child, tui_id=tui_id, tui_pid=tui_pid
            )
        self.assertEqual(len(captured), 1)
        target, args, daemon = captured[0]
        self.assertIs(target.__func__, widget.AuroraWindow._navigate_to_session)
        self.assertIs(target.__self__, self.window)
        self.assertTrue(daemon)
        self.assertEqual(len(args), 1)
        return args[0]

    def _queue_worker_ack(
        self, *, tui_id: str, pid: int, acked_at: float
    ) -> tuple[str, str, Any]:
        """Run a real navigation worker whose RPC ACK happens at ``acked_at``."""

        snapshot = self._captured_snapshot(tui_id=tui_id, tui_pid=pid)
        client = mock.Mock()
        client.list_tuis.return_value = [
            widget.TuiRegistration(
                tui_id, pid, r"F:\Projects\Alpha", "ses_other", self.server
            )
        ]
        snapshot = dataclasses.replace(snapshot, client=client)
        processes = [
            widget.ProcessInfo(pid, 30, "opencode.exe", ""),
            widget.ProcessInfo(30, 1, "WindowsTerminal.exe", ""),
        ]
        windows = [widget.WindowInfo(99, 30, "Alpha - Windows Terminal")]
        with (
            mock.patch.object(widget, "list_processes", return_value=processes),
            mock.patch.object(widget, "list_windows", return_value=windows),
            mock.patch.object(widget.time, "monotonic", return_value=acked_at),
        ):
            self.window._navigate_to_session(snapshot)
        client.select_session.assert_called_once_with(
            tui_id, "ses_child", snapshot.request_id
        )
        earlier_events = []
        while True:
            event = self.window.events.get_nowait()
            if event[0] == "navigation":
                break
            earlier_events.append(event)
        for earlier in earlier_events:
            self.window.events.put(earlier)
        self.assertEqual(event[1], self.server)
        self.assertEqual(event[2][3], "")
        return event

    def _poll_event(
        self,
        registrations: tuple[widget.TuiRegistration, ...],
        started_at: float,
        *,
        generation: str | None = None,
    ) -> tuple[str, str, Any, str] | tuple[str, str, Any]:
        event: tuple[str, str, Any] = (
            "tuis",
            self.server,
            widget.TuiPollObservation(registrations, started_at),
        )
        return event if generation is None else (*event, generation)

    @contextlib.contextmanager
    def _drain_navigation(self, *, now: float = 20.0):
        with (
            mock.patch.object(widget, "activate_window", return_value=True) as activate,
            mock.patch.object(self.window, "_show_transient") as show,
            mock.patch.object(self.window, "_render"),
            mock.patch.object(widget.time, "monotonic", return_value=now),
        ):
            self.window._drain_events()
            yield activate, show

    def _route_of(self, tui_id: str = "tui_a") -> widget.TuiRegistration:
        return next(
            item
            for item in self.window.tui_roots
            if item.tui_instance_id == tui_id
        )

    @contextlib.contextmanager
    def _forbid_process_creation(self):
        with _forbid_process_creation() as guarded:
            yield guarded

    def test_focus_session_captures_immutable_routing_snapshot(self) -> None:
        snapshot = self._captured_snapshot()
        self.assertIsInstance(snapshot, widget.NavigationSnapshot)
        self.assertIs(snapshot.client, self.client)
        self.assertEqual(snapshot.server_url, self.server)
        self.assertEqual(snapshot.session_id, "ses_child")
        self.assertEqual(snapshot.directory, r"F:\Projects\Alpha")
        self.assertEqual(snapshot.root_session_id, "ses_root")
        self.assertEqual(snapshot.root_directory, r"F:\Projects\Alpha")
        self.assertEqual(snapshot.title, "Worker")
        self.assertEqual(uuid.UUID(snapshot.request_id).version, 4)
        self.assertFalse(hasattr(snapshot, "store"))
        self.assertFalse(
            any(
                isinstance(value, widget.SessionState)
                for value in vars(snapshot).values()
            )
        )
        with self.assertRaises(dataclasses.FrozenInstanceError):
            snapshot.request_id = "req_override"

    def test_snapshot_uses_explicit_tui_id_from_clicked_card(self) -> None:
        snapshot = self._captured_snapshot(tui_id="tui_exact", tui_pid=4242)
        self.assertEqual(snapshot.tui_instance_id, "tui_exact")
        self.assertEqual(snapshot.tui_pid, 4242)

    def test_explicit_tui_id_without_pid_recovers_last_known_pid(self) -> None:
        self.window.tui_roots = [
            widget.TuiRegistration(
                "tui_exact", 77, r"F:\Projects\Alpha", "ses_child", self.server
            ),
            widget.TuiRegistration(
                "tui_other", 11, r"F:\Projects\Alpha", "ses_child", "http://127.0.0.1:2"
            ),
        ]

        snapshot = self._captured_snapshot(tui_id="tui_exact")

        self.assertEqual(snapshot.tui_instance_id, "tui_exact")
        self.assertEqual(snapshot.tui_pid, 77)
        prioritized = self._captured_snapshot(tui_id="tui_exact", tui_pid=999)
        self.assertEqual(prioritized.tui_pid, 999)

    def test_focus_session_derives_unique_tui_and_pid_from_roots(self) -> None:
        self.window.tui_roots = [
            widget.TuiRegistration("tui_other", 10, r"F:\Projects\Alpha", "ses_root"),
            widget.TuiRegistration("tui_exact", 77, r"F:\Projects\Alpha", "ses_child"),
        ]

        snapshot = self._captured_snapshot()

        self.assertEqual(snapshot.tui_instance_id, "tui_exact")
        self.assertEqual(snapshot.tui_pid, 77)

    def test_focus_session_selects_deterministically_when_roots_are_ambiguous(self) -> None:
        self.window.tui_roots = [
            widget.TuiRegistration("tui_b", 11, r"F:\Projects\Alpha", "ses_child"),
            widget.TuiRegistration("tui_a", 10, r"F:\Projects\Alpha", "ses_child"),
        ]

        snapshot = self._captured_snapshot()

        self.assertEqual(snapshot.tui_instance_id, "tui_a")
        self.assertEqual(snapshot.tui_pid, 10)

    def test_rapid_focus_sessions_get_distinct_uuid_request_ids(self) -> None:
        ids = [self._captured_snapshot().request_id for _ in range(25)]
        self.assertEqual(len(set(ids)), len(ids))
        self.assertTrue(all(uuid.UUID(value).version == 4 for value in ids))

    def test_tuis_error_keeps_known_roots_and_reports_reconnecting(self) -> None:
        known = [
            widget.TuiRegistration("tui_a", 10, r"F:\Projects\Alpha", "ses_child")
        ]
        self.window.tui_roots = list(known)
        self.window.connection_message = ""
        self.window.events.put(("tuis_error", self.server, None))
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        self.assertEqual(self.window.tui_roots, known)
        self.assertEqual(self.window.connection_message, "Переподключение…")

    def test_tuis_error_is_sticky_only_until_that_server_recovers(self) -> None:
        other_server = "http://127.0.0.1:28895"
        own = widget.TuiRegistration(
            "tui_a", 10, r"F:\Projects\Alpha", "ses_a", self.server
        )
        other = widget.TuiRegistration(
            "tui_b", 20, r"F:\Projects\Beta", "ses_b", other_server
        )
        own_new = widget.TuiRegistration(
            "tui_a_new", 11, r"F:\Projects\Alpha", "ses_a", self.server
        )
        self.window.tui_roots = [own, other]
        self.window.events.put(("tuis_error", self.server, None))
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        self.assertEqual(self.window.connection_message, "Переподключение…")
        self.assertEqual(self.window.tui_roots, [own, other])

        self.window.events.put(("tuis", other_server, widget.TuiPollObservation((other,), 1.0)))
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        self.assertEqual(self.window.connection_message, "Переподключение…")

        self.window.events.put(("tuis", self.server, widget.TuiPollObservation((own_new,), 2.0)))
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        self.assertEqual(self.window.connection_message, "")
        self.assertEqual(self.window.tui_roots, [other, own_new])

        self.window.events.put(("tuis", self.server, widget.TuiPollObservation((), 3.0)))
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        self.assertEqual(
            self.window.connection_message, "Plugin not loaded in any TUI"
        )

    def test_connection_event_is_sticky_per_server_and_cleared_by_tui_poll(self) -> None:
        a_root = widget.TuiRegistration(
            "tui_a", 10, r"F:\Projects\Alpha", "ses_a", self.server
        )
        b_root = widget.TuiRegistration(
            "tui_b", 20, r"F:\Projects\Beta", "ses_b", self.other_server
        )
        self.window.active_service_urls = {self.server, self.other_server}
        self.window.connection_sticky = {
            self.server: widget.NO_PLUGIN_MESSAGE,
            self.other_server: widget.CONNECTION_RECONNECT_MESSAGE,
        }
        self.window.connection_message = widget.CONNECTION_RECONNECT_MESSAGE

        self.window.events.put(("connection", self.server, "timeout"))
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        self.assertEqual(
            self.window.connection_sticky[self.server],
            widget.CONNECTION_RECONNECT_MESSAGE,
        )
        self.assertEqual(
            self.window.connection_sticky[self.other_server],
            widget.CONNECTION_RECONNECT_MESSAGE,
        )
        self.assertEqual(
            self.window.connection_message, widget.CONNECTION_RECONNECT_MESSAGE
        )

        self.window.events.put(("tuis", self.server, widget.TuiPollObservation((a_root,), 1.0)))
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        self.assertEqual(self.window.connection_sticky[self.server], "")
        self.assertEqual(
            self.window.connection_sticky[self.other_server],
            widget.CONNECTION_RECONNECT_MESSAGE,
        )
        self.assertEqual(
            self.window.connection_message, widget.CONNECTION_RECONNECT_MESSAGE
        )

        self.window.events.put(
            ("tuis", self.other_server, widget.TuiPollObservation((b_root,), 2.0))
        )
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        self.assertEqual(self.window.connection_sticky[self.server], "")
        self.assertEqual(self.window.connection_sticky[self.other_server], "")
        self.assertEqual(self.window.connection_message, "")

    def test_tuis_error_then_bootstrap_keeps_reconnecting_message(self) -> None:
        known = [
            widget.TuiRegistration("tui_a", 10, r"F:\Projects\Alpha", "ses_child")
        ]
        self.window.tui_roots = list(known)
        self.window.events.put(("tuis_error", self.server, None))
        self.window.events.put(("bootstrap", self.server, ([], set(), {}, {})))
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        self.assertEqual(self.window.connection_message, "Переподключение…")
        self.assertEqual(self.window.tui_roots, known)

    def test_empty_tuis_then_bootstrap_keeps_plugin_message(self) -> None:
        self.window.events.put(
            ("tuis", self.server, widget.TuiPollObservation((), 1.0))
        )
        self.window.events.put(("bootstrap", self.server, ([], set(), {}, {})))
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        self.assertEqual(
            self.window.connection_message, "Plugin not loaded in any TUI"
        )

    def test_successful_tuis_then_bootstrap_clears_message(self) -> None:
        tuis = [
            widget.TuiRegistration("tui_a", 10, r"F:\Projects\Alpha", "ses_child")
        ]
        self.window.connection_message = "Переподключение…"
        self.window.events.put(
            ("tuis", self.server, widget.TuiPollObservation(tuple(tuis), 1.0))
        )
        self.window.events.put(("bootstrap", self.server, ([], set(), {}, {})))
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        self.assertEqual(self.window.connection_message, "")

    def test_tuis_event_replaces_only_registrations_of_its_server(self) -> None:
        other_server = "http://127.0.0.1:28895"
        old_own = widget.TuiRegistration(
            "tui_old", 10, r"F:\Projects\Alpha", "ses_child", self.server
        )
        other = widget.TuiRegistration(
            "tui_other", 20, r"F:\Projects\Alpha", "ses_child", other_server
        )
        incoming = widget.TuiRegistration(
            "tui_new", 30, r"F:\Projects\Alpha", "ses_child", self.server
        )
        self.window.tui_roots = [old_own, other]
        self.window.events.put(
            ("tuis", self.server, widget.TuiPollObservation((incoming,), 1.0))
        )

        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()

        self.assertEqual(self.window.tui_roots, [other, incoming])

    def test_event_worker_bootstraps_once_and_only_reads_sse(self) -> None:
        import queue
        import threading

        output: queue.Queue[tuple[str, str, object, str]] = queue.Queue()
        stop = threading.Event()
        generation = "event-gen-1"
        client = mock.MagicMock()
        client.bootstrap.return_value = ([], set(), {}, {})

        def readline() -> bytes:
            stop.set()
            return b'data: {"type":"unknown","data":{}}\n\n'

        response = mock.MagicMock()
        response.readline.side_effect = readline
        client.request.return_value.__enter__.return_value = response
        with mock.patch.object(widget, "OpenCodeClient", return_value=client):
            worker = widget.EventWorker(
                widget.ServiceEndpoint(self.server, "secret"), output, stop, generation
            )
            worker.run()

        client.list_tuis.assert_not_called()
        client.bootstrap.assert_called_once_with()
        client.request.assert_called_once_with("/api/event", timeout=65)
        events = [output.get_nowait() for _ in range(output.qsize())]
        self.assertEqual([event[0] for event in events], ["bootstrap"])
        self.assertTrue(all(len(event) == 4 for event in events))
        self.assertEqual({event[3] for event in events}, {generation})

    def test_start_worker_starts_one_event_and_one_poll_worker_per_endpoint(self) -> None:
        endpoint = widget.ServiceEndpoint(self.server, "secret")
        with (
            mock.patch.object(widget, "EventWorker") as event_worker,
            mock.patch.object(widget, "TuiPollWorker") as poll_worker,
        ):
            self.window._start_worker(endpoint)
            self.window._start_worker(endpoint)

        event_worker.assert_called_once()
        poll_worker.assert_called_once()
        event_args = event_worker.call_args.args
        poll_args = poll_worker.call_args.args
        self.assertEqual(event_args[:2], (endpoint, self.window.events))
        self.assertEqual(poll_args[:2], (endpoint, self.window.events))
        endpoint_stop = event_args[2]
        self.assertIs(endpoint_stop, poll_args[2])
        self.assertIsNot(endpoint_stop, self.window.stop_event)
        self.assertIs(self.window.worker_stop_events[self.server], endpoint_stop)
        generation = event_args[3]
        self.assertEqual(generation, poll_args[3])
        self.assertIsInstance(generation, str)
        self.assertTrue(generation)
        self.assertEqual(self.window.worker_generations[self.server], generation)
        event_worker.return_value.start.assert_called_once_with()
        poll_worker.return_value.start.assert_called_once_with()

    def _install_workers(self, server_url: str) -> threading.Event:
        endpoint = widget.ServiceEndpoint(server_url, "secret")
        with (
            mock.patch.object(widget, "OpenCodeClient"),
            mock.patch.object(widget, "EventWorker") as event_worker,
            mock.patch.object(widget, "TuiPollWorker") as poll_worker,
        ):
            self.window._start_worker(endpoint)
        stop_event = event_worker.call_args.args[2]
        self.assertIs(stop_event, poll_worker.call_args.args[2])
        generation = event_worker.call_args.args[3]
        self.assertEqual(generation, poll_worker.call_args.args[3])
        self.assertEqual(self.window.worker_generations[server_url], generation)
        return stop_event

    def test_stale_service_retires_workers_clients_sticky_and_roots(self) -> None:
        stale = self.server
        live = self.other_server
        stale_stop = self._install_workers(stale)
        live_stop = self._install_workers(live)
        legacy = widget.TuiRegistration("tui_legacy", 5, r"C:\Legacy", "ses_legacy")
        stale_root = widget.TuiRegistration(
            "tui_stale", 10, r"F:\Projects\Alpha", "ses_stale", stale
        )
        live_root = widget.TuiRegistration(
            "tui_live", 20, r"F:\Projects\Beta", "ses_live", live
        )
        self.window.tui_roots = [stale_root, legacy, live_root]
        self.window.connection_sticky = {
            stale: widget.CONNECTION_RECONNECT_MESSAGE,
            live: widget.NO_PLUGIN_MESSAGE,
        }
        self.window.store._sessions[(stale, "ses_stale")] = widget.SessionState(
            server_url=stale, session_id="ses_stale", active=True
        )
        self.window.store._sessions[(live, "ses_live")] = widget.SessionState(
            server_url=live, session_id="ses_live", active=True
        )
        self.window.active_service_urls = {stale, live}
        self.window.events.put(
            (
                "services",
                "",
                [widget.ServiceEndpoint(live, "secret")],
            )
        )

        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()

        self.assertTrue(stale_stop.is_set())
        self.assertFalse(live_stop.is_set())
        for mapping in (
            self.window.workers,
            self.window.poll_workers,
            self.window.clients,
            self.window.worker_stop_events,
            self.window.worker_generations,
            self.window.connection_sticky,
        ):
            self.assertNotIn(stale, mapping)
            self.assertIn(live, mapping)
        self.assertEqual(self.window.active_service_urls, {live})
        self.assertEqual(self.window.tui_roots, [legacy, live_root])
        self.assertFalse(
            any(registration.server_url == stale for registration in self.window.tui_roots)
        )
        self.assertFalse(
            any(
                row.state.server_url == stale
                for row in self.window.store.visible_rows(self.window.tui_roots)
            )
        )

    def test_retired_service_purges_only_its_store_state_and_cards(self) -> None:
        stale = self.server
        live = self.other_server
        stale_root = widget.TuiRegistration(
            "tui_stale",
            10,
            r"F:\Projects\Stale",
            "ses_open",
            stale,
            open_session_ids=("ses_open", "ses_retained", "ses_tombstone"),
        )
        live_root = widget.TuiRegistration(
            "tui_live",
            20,
            r"F:\Projects\Live",
            "ses_live",
            live,
            open_session_ids=("ses_live",),
        )
        for server_url, session_id in (
            (stale, "ses_open"),
            (stale, "ses_retained"),
            (stale, "ses_tombstone"),
            (live, "ses_live"),
        ):
            self.window.store.apply_event(
                server_url,
                {
                    "type": "session.status",
                    "data": {"sessionID": session_id, "status": "busy"},
                },
            )
        for server_url, session_id, form_id in (
            (stale, "ses_open", "form_open"),
            (stale, "ses_tombstone", "form_tombstone"),
            (live, "ses_live", "form_live"),
        ):
            self.window.store.apply_event(
                server_url,
                {
                    "type": "form.created",
                    "data": {
                        "id": form_id,
                        "sessionID": session_id,
                        "kind": "question",
                    },
                },
            )
        self.window.store.visible_rows([stale_root, live_root])
        stale_current = dataclasses.replace(
            stale_root,
            open_session_ids=("ses_open", "ses_tombstone"),
        )
        self.window.tui_roots = [stale_current, live_root]
        self.window.store.visible_rows(self.window.tui_roots)
        self.window.store.apply_event(
            stale,
            {
                "type": "session.status",
                "data": {"sessionID": "ses_tombstone", "status": "idle"},
            },
        )
        self.window._render()
        self.assertTrue(any(key[0] == stale for key in self.window.cards))
        self.assertIn((live, "ses_live"), self.window.cards)
        self.assertIn(
            (stale, "ses_retained"),
            self.window.store._retained_closed_roots,
        )
        self.assertIn(
            (stale, "ses_tombstone"),
            self.window.store._idle_root_tombstones,
        )
        live_state = self.window.store.get(live, "ses_live")
        store_collection_names = (
            "_sessions",
            "_open_root_keys",
            "_retained_closed_roots",
            "_idle_root_tombstones",
        )
        live_keys_before = [
            {
                key
                for key in getattr(self.window.store, collection_name)
                if key[0] == live
            }
            for collection_name in store_collection_names
        ]
        self.window.active_service_urls = {stale, live}
        self.window.events.put(
            ("services", "", [widget.ServiceEndpoint(live, "secret")])
        )

        with mock.patch.object(self.window, "_start_worker"):
            self.window._drain_events()

        self.assertFalse(any(key[0] == stale for key in self.window.cards))
        self.assertIn((live, "ses_live"), self.window.cards)
        self.assertIs(self.window.store.get(live, "ses_live"), live_state)
        self.assertEqual(live_state.pending_questions, {"form_live"})
        for collection_name, expected_live_keys in zip(
            store_collection_names, live_keys_before
        ):
            collection = getattr(self.window.store, collection_name)
            self.assertFalse(any(key[0] == stale for key in collection))
            self.assertEqual(
                {key for key in collection if key[0] == live},
                expected_live_keys,
            )

    def test_late_events_from_retired_server_are_ignored(self) -> None:
        stale = self.server
        live = self.other_server
        self.window.active_service_urls = {live}
        live_root = widget.TuiRegistration(
            "tui_live", 20, r"F:\Projects\Beta", "ses_live", live
        )
        legacy = widget.TuiRegistration("tui_legacy", 5, r"C:\Legacy", "ses_legacy")
        self.window.tui_roots = [legacy, live_root]
        self.window.connection_sticky = {live: widget.NO_PLUGIN_MESSAGE}
        baseline_sessions = dict(self.window.store._sessions)

        self.window.events.put(
            (
                "tuis",
                stale,
                [
                    widget.TuiRegistration(
                        "tui_ghost", 99, r"F:\Projects\Ghost", "ses_ghost", stale
                    )
                ],
            )
        )
        self.window.events.put(("tuis_error", stale, None))
        self.window.events.put(
            (
                "bootstrap",
                stale,
                ([{"id": "ses_ghost"}], set(), {}, {}),
            )
        )
        self.window.events.put(
            (
                "event",
                stale,
                {
                    "type": "session.status",
                    "data": {"sessionID": "ses_ghost", "status": "busy"},
                },
            )
        )
        self.window.events.put(("connection", stale, "timeout"))

        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()

        self.assertEqual(self.window.tui_roots, [legacy, live_root])
        self.assertEqual(self.window.connection_sticky, {live: widget.NO_PLUGIN_MESSAGE})
        self.assertEqual(self.window.store._sessions, baseline_sessions)

    def test_navigation_from_retired_server_is_ignored(self) -> None:
        stale = self.server
        self.window.active_service_urls = {self.other_server}
        snapshot = self._captured_snapshot()
        self.window.events.put(
            (
                "navigation",
                stale,
                (snapshot, 4242, 99, widget.NAVIGATION_FAILURE_MESSAGE),
            )
        )

        with (
            mock.patch.object(widget, "activate_window", return_value=False),
            mock.patch.object(self.window, "_show_transient") as show,
            mock.patch.object(self.window, "_render"),
        ):
            self.window._drain_events()

        show.assert_not_called()

    def test_reappearing_service_recreates_workers_with_fresh_stop_event(self) -> None:
        stale = self.server
        live = self.other_server
        old_stop = self._install_workers(stale)
        old_generation = self.window.worker_generations[stale]
        self._install_workers(live)
        self.window.active_service_urls = {stale, live}
        self.window.events.put(
            (
                "services",
                "",
                [widget.ServiceEndpoint(live, "secret")],
            )
        )
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        self.assertTrue(old_stop.is_set())
        self.assertNotIn(stale, self.window.workers)
        self.window.active_service_urls = {live}

        with (
            mock.patch.object(widget, "OpenCodeClient"),
            mock.patch.object(widget, "EventWorker") as event_worker,
            mock.patch.object(widget, "TuiPollWorker") as poll_worker,
        ):
            self.window.events.put(
                (
                    "services",
                    "",
                    [
                        widget.ServiceEndpoint(stale, "secret"),
                        widget.ServiceEndpoint(live, "secret"),
                    ],
                )
            )
            with mock.patch.object(self.window, "_render"):
                self.window._drain_events()

        event_worker.assert_called_once()
        poll_worker.assert_called_once()
        new_stop = event_worker.call_args.args[2]
        self.assertIs(new_stop, poll_worker.call_args.args[2])
        self.assertIsNot(new_stop, old_stop)
        self.assertFalse(new_stop.is_set())
        self.assertIs(self.window.worker_stop_events[stale], new_stop)
        self.assertEqual(
            self.window.worker_generations[stale], event_worker.call_args.args[3]
        )
        self.assertNotEqual(self.window.worker_generations[stale], old_generation)
        self.assertEqual(self.window.active_service_urls, {stale, live})

    def test_old_generation_events_are_rejected_after_same_url_reappears(self) -> None:
        stale = self.server
        live = self.other_server
        self._install_workers(stale)
        self._install_workers(live)
        old_generation = self.window.worker_generations[stale]
        self.window.active_service_urls = {stale, live}
        self.window.store.apply_event(
            stale,
            {
                "type": "session.status",
                "data": {"sessionID": "ses_old_state", "status": "busy"},
            },
        )

        self.window.events.put(
            ("services", "", [widget.ServiceEndpoint(live, "secret")])
        )
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        self.assertNotIn(stale, self.window.worker_generations)
        self.assertEqual(self.window.active_service_urls, {live})
        self.assertFalse(
            any(key[0] == stale for key in self.window.store._sessions)
        )

        with (
            mock.patch.object(widget, "OpenCodeClient"),
            mock.patch.object(widget, "EventWorker"),
            mock.patch.object(widget, "TuiPollWorker"),
        ):
            self.window.events.put(
                (
                    "services",
                    "",
                    [
                        widget.ServiceEndpoint(stale, "secret"),
                        widget.ServiceEndpoint(live, "secret"),
                    ],
                )
            )
            with mock.patch.object(self.window, "_render"):
                self.window._drain_events()
        current_generation = self.window.worker_generations[stale]
        self.assertNotEqual(current_generation, old_generation)

        self.window.tui_roots = []
        self.window.connection_sticky = {}
        baseline_sessions = dict(self.window.store._sessions)
        ghost_root = widget.TuiRegistration(
            "tui_ghost", 99, r"F:\Projects\Ghost", "ses_ghost", stale
        )

        def queue_old(kind: str, payload: object) -> None:
            self.window.events.put((kind, stale, payload, old_generation))

        queue_old("tuis_error", None)
        queue_old("tuis", widget.TuiPollObservation((ghost_root,), float("inf")))
        queue_old("bootstrap", ([{"id": "ses_ghost"}], set(), {}, {}))
        queue_old(
            "event",
            {
                "type": "session.status",
                "data": {"sessionID": "ses_ghost", "status": "busy"},
            },
        )
        queue_old("connection", "timeout")
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()

        self.assertEqual(self.window.tui_roots, [])
        self.assertEqual(self.window.connection_sticky, {})
        self.assertEqual(self.window.store._sessions, baseline_sessions)
        self.assertFalse(
            any(key[0] == stale for key in self.window.store._sessions)
        )

        def queue_current(kind: str, payload: object) -> None:
            self.window.events.put((kind, stale, payload, current_generation))

        queue_current("tuis_error", None)
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        self.assertEqual(
            self.window.connection_sticky[stale], widget.CONNECTION_RECONNECT_MESSAGE
        )

        current_root = widget.TuiRegistration(
            "tui_current", 10, r"F:\Projects\Current", "ses_current", stale
        )
        queue_current("tuis", widget.TuiPollObservation((current_root,), 1.0))
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        self.assertEqual(self.window.tui_roots, [current_root])
        self.assertEqual(self.window.connection_sticky[stale], "")

        queue_current("bootstrap", ([{"id": "ses_current"}], set(), {}, {}))
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        self.assertIn((stale, "ses_current"), self.window.store._sessions)

        queue_current(
            "event",
            {
                "type": "session.status",
                "data": {"sessionID": "ses_current", "status": "busy"},
            },
        )
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        self.assertEqual(
            self.window.store.get(stale, "ses_current").status, "busy"
        )

        queue_current("connection", "timeout")
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        self.assertEqual(
            self.window.connection_sticky[stale], widget.CONNECTION_RECONNECT_MESSAGE
        )
        self.assertEqual(
            self.window.connection_message, widget.CONNECTION_RECONNECT_MESSAGE
        )

    def test_generationless_injection_is_accepted_while_url_is_active(self) -> None:
        self._install_workers(self.server)
        self.assertIn(self.server, self.window.worker_generations)
        self.window.events.put(("tuis_error", self.server, None))

        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()

        self.assertEqual(
            self.window.connection_sticky[self.server],
            widget.CONNECTION_RECONNECT_MESSAGE,
        )

    def test_navigation_queue_stays_three_fields_with_generation_tracking(self) -> None:
        self._install_workers(self.server)
        self.assertIn(self.server, self.window.worker_generations)
        snapshot = self._captured_snapshot()
        self.window.events.put(
            ("navigation", self.server, (snapshot, 4242, 99, ""))
        )

        with (
            mock.patch.object(widget, "activate_window", return_value=True),
            mock.patch.object(self.window, "_show_transient") as show,
            mock.patch.object(self.window, "_render"),
        ):
            self.window._drain_events()

        show.assert_called_once_with(widget.NAVIGATION_SUCCESS_MESSAGE)

    def test_close_stops_global_and_all_per_endpoint_events(self) -> None:
        first_stop = self._install_workers(self.server)
        second_stop = self._install_workers(self.other_server)
        self.assertIsNot(first_stop, second_stop)

        for timer in (self.window.drain_timer, self.window.tick_timer, self.window.discovery_timer):
            with mock.patch.object(timer, "stop") as stop_timer:
                self.window.close()
                stop_timer.assert_called_once_with()

        self.assertTrue(self.window.stop_event.is_set())
        self.assertTrue(first_stop.is_set())
        self.assertTrue(second_stop.is_set())
        for stop_event in self.window.worker_stop_events.values():
            self.assertTrue(stop_event.is_set())

    def test_worker_uses_snapshot_without_touching_store_or_clients(self) -> None:
        snapshot = self._captured_snapshot(tui_id="tui_a", tui_pid=4242)
        client = mock.Mock()
        client.list_tuis.return_value = [
            widget.TuiRegistration("tui_other", 11, r"F:\Projects\Alpha", "ses_root"),
            widget.TuiRegistration("tui_a", 4242, r"F:\Projects\Alpha", "ses_root"),
        ]
        snapshot = dataclasses.replace(snapshot, client=client)

        class ExplodingState:
            def __getattr__(self, name):
                raise AssertionError(f"worker touched UI state: {name}")

        self.window.store = ExplodingState()
        self.window.clients = ExplodingState()
        processes = [
            widget.ProcessInfo(4242, 30, "opencode.exe", ""),
            widget.ProcessInfo(30, 1, "WindowsTerminal.exe", ""),
        ]
        windows = [widget.WindowInfo(99, 30, "Alpha - Windows Terminal")]
        with (
            mock.patch.object(widget, "list_processes", return_value=processes),
            mock.patch.object(widget, "list_windows", return_value=windows),
            mock.patch.object(
                widget, "choose_terminal_window", wraps=widget.choose_terminal_window
            ) as choose,
        ):
            self.window._navigate_to_session(snapshot)

        client.select_session.assert_called_once_with(
            "tui_a", "ses_child", snapshot.request_id
        )
        choose.assert_called_once()
        self.assertEqual(choose.call_args.args[2], 4242)
        kind, server_url, payload = self.window.events.get_nowait()
        routed, tui_pid, hwnd, message = payload
        self.assertEqual(
            (kind, server_url, tui_pid, hwnd, message),
            ("navigation", self.server, 4242, 99, ""),
        )
        self.assertEqual(dataclasses.replace(routed, route_acked_at=None), snapshot)
        self.assertIsInstance(routed.route_acked_at, float)

    def test_navigation_transitively_uses_guarded_fast_process_snapshot(self) -> None:
        snapshot = self._captured_snapshot(tui_id="tui_a", tui_pid=4242)
        client = mock.Mock()
        client.list_tuis.return_value = [
            widget.TuiRegistration(
                "tui_a", 4242, r"F:\Projects\Alpha", "ses_root", self.server
            )
        ]
        snapshot = dataclasses.replace(snapshot, client=client)
        processes = [
            widget.ProcessInfo(4242, 30, "opencode.exe"),
            widget.ProcessInfo(30, 1, "WindowsTerminal.exe"),
        ]
        windows = [widget.WindowInfo(99, 30, "Terminal")]
        with (
            mock.patch.object(
                widget, "_list_processes_toolhelp", return_value=processes
            ) as toolhelp,
            mock.patch.object(widget, "list_windows", return_value=windows),
            self._forbid_process_creation() as (
                forbidden,
                create_process,
                shell_execute,
            ),
        ):
            self.window._perform_navigation(snapshot)

        toolhelp.assert_called_once_with()
        forbidden.assert_not_called()
        create_process.assert_not_called()
        shell_execute.assert_not_called()
        client.select_session.assert_called_once_with(
            "tui_a", "ses_child", snapshot.request_id
        )
        _, _, (_, tui_pid, hwnd, message) = self.window.events.get_nowait()
        self.assertEqual((tui_pid, hwnd, message), (4242, 99, ""))

    def test_worker_skips_select_session_when_selected_tui_already_shows_target(self) -> None:
        snapshot = self._captured_snapshot(tui_id="tui_a", tui_pid=4242)
        client = mock.Mock()
        client.list_tuis.return_value = [
            widget.TuiRegistration("tui_a", 5151, r"F:\Projects\Alpha", "ses_child")
        ]
        snapshot = dataclasses.replace(snapshot, client=client)
        processes = [
            widget.ProcessInfo(5151, 30, "opencode.exe", ""),
            widget.ProcessInfo(30, 1, "WindowsTerminal.exe", ""),
        ]
        windows = [widget.WindowInfo(99, 30, "Alpha - Windows Terminal")]
        with (
            mock.patch.object(widget, "list_processes", return_value=processes),
            mock.patch.object(widget, "list_windows", return_value=windows),
            mock.patch.object(
                widget, "choose_terminal_window", wraps=widget.choose_terminal_window
            ) as choose,
        ):
            self.window._navigate_to_session(snapshot)

        client.select_session.assert_not_called()
        choose.assert_called_once()
        self.assertEqual(choose.call_args.args[2], 5151)
        kind, server_url, payload = self.window.events.get_nowait()
        routed, tui_pid, hwnd, message = payload
        self.assertEqual(
            (kind, server_url, tui_pid, hwnd, message),
            ("navigation", self.server, 5151, 99, ""),
        )
        self.assertEqual(
            dataclasses.replace(routed, route_acked_at=None),
            dataclasses.replace(snapshot, tui_pid=5151),
        )
        self.assertIsInstance(routed.route_acked_at, float)

    def test_worker_rejects_when_selected_tui_disappeared(self) -> None:
        snapshot = self._captured_snapshot(tui_id="tui_a", tui_pid=4242)
        client = mock.Mock()
        client.list_tuis.return_value = [
            widget.TuiRegistration("tui_other", 99, r"F:\Projects\Alpha", "ses_root")
        ]
        snapshot = dataclasses.replace(snapshot, client=client)
        with (
            mock.patch.object(widget, "list_processes", return_value=[]),
            mock.patch.object(widget, "list_windows", return_value=[]),
            mock.patch.object(
                widget, "choose_terminal_window", wraps=widget.choose_terminal_window
            ) as choose,
        ):
            self.window._navigate_to_session(snapshot)

        client.select_session.assert_not_called()
        # Only a fresh same-directory registration is eligible. A stale PID
        # cannot provide an acknowledged route and therefore is not resolved.
        choose.assert_called_once_with([], [], 99)
        _, _, payload = self.window.events.get_nowait()
        _, tui_pid, hwnd, message = payload
        self.assertEqual(tui_pid, 4242)
        self.assertEqual(hwnd, 0)
        self.assertEqual(message, widget.NAVIGATION_FAILURE_MESSAGE)

        with (
            mock.patch.object(widget, "activate_window") as activate,
            mock.patch.object(self.window, "_show_transient") as show,
        ):
            self.window._apply_navigation(*payload)
        activate.assert_not_called()
        show.assert_called_once_with(widget.NAVIGATION_FAILURE_MESSAGE)

    def test_worker_rejects_last_known_pid_without_focus_or_process_creation(self) -> None:
        snapshot = self._captured_snapshot(tui_id="tui_a", tui_pid=4242)
        client = mock.Mock()
        client.list_tuis.return_value = []
        snapshot = dataclasses.replace(snapshot, client=client)
        processes = [
            widget.ProcessInfo(4242, 30, "opencode.exe", "opencode.exe"),
            widget.ProcessInfo(30, 1, "WindowsTerminal.exe", "wt.exe"),
        ]
        windows = [widget.WindowInfo(99, 30, "Alpha - Windows Terminal")]
        with (
            mock.patch.object(widget, "list_processes", return_value=processes),
            mock.patch.object(widget, "list_windows", return_value=windows),
            mock.patch.object(
                widget,
                "list_processes_with_command_lines",
                side_effect=AssertionError("navigation must use fast process metadata"),
            ) as enriched,
            mock.patch.object(
                widget,
                "_run_hidden",
                side_effect=AssertionError("navigation must not run subprocesses"),
            ) as run_hidden,
            mock.patch.object(
                widget, "choose_terminal_window", wraps=widget.choose_terminal_window
            ) as choose,
            self._forbid_process_creation() as (
                forbidden,
                create_process,
                shell_execute,
            ),
        ):
            self.window._navigate_to_session(snapshot)

        client.select_session.assert_not_called()
        choose.assert_not_called()
        _, _, payload = self.window.events.get_nowait()
        _, tui_pid, hwnd, message = payload
        self.assertEqual(tui_pid, 4242)
        self.assertEqual(hwnd, 0)
        self.assertEqual(message, widget.NAVIGATION_FAILURE_MESSAGE)
        enriched.assert_not_called()
        run_hidden.assert_not_called()
        forbidden.assert_not_called()
        create_process.assert_not_called()
        shell_execute.assert_not_called()
        with (
            mock.patch.object(widget, "activate_window") as activate,
            mock.patch.object(self.window, "_show_transient") as show,
        ):
            self.window._apply_navigation(*payload)
        activate.assert_not_called()
        show.assert_called_once_with(widget.NAVIGATION_FAILURE_MESSAGE)

    def test_worker_routes_empty_tui_id_through_visible_same_directory_tui(self) -> None:
        snapshot = self._captured_snapshot(tui_id="", tui_pid=None)
        client = mock.Mock()
        client.list_tuis.return_value = [
            widget.TuiRegistration(
                "tui_visible", 4242, r"F:\Projects\Alpha", "ses_root", self.server
            )
        ]
        snapshot = dataclasses.replace(snapshot, client=client)
        processes = [
            widget.ProcessInfo(4242, 30, "opencode.exe", ""),
            widget.ProcessInfo(30, 1, "WindowsTerminal.exe", ""),
        ]
        windows = [widget.WindowInfo(99, 30, "Alpha - Windows Terminal")]
        with (
            mock.patch.object(widget, "list_processes", return_value=processes),
            mock.patch.object(widget, "list_windows", return_value=windows),
            self._forbid_process_creation(),
        ):
            self.window._navigate_to_session(snapshot)

        client.select_session.assert_called_once_with(
            "tui_visible", "ses_child", snapshot.request_id
        )
        _, _, payload = self.window.events.get_nowait()
        routed, tui_pid, hwnd, message = payload
        self.assertEqual(message, "")
        self.assertEqual((tui_pid, hwnd), (4242, 99))
        self.assertEqual(routed.tui_instance_id, "tui_visible")
        self.assertEqual(routed.tui_pid, 4242)

    def test_worker_routes_child_with_empty_directory_using_root_directory(self) -> None:
        snapshot = self._captured_snapshot(tui_id="", tui_pid=None)
        snapshot = dataclasses.replace(snapshot, directory="")
        client = mock.Mock()
        client.list_tuis.return_value = [
            widget.TuiRegistration(
                "tui_visible", 4242, r"F:\Projects\Alpha", "ses_root", self.server
            )
        ]
        snapshot = dataclasses.replace(snapshot, client=client)
        processes = [
            widget.ProcessInfo(4242, 30, "opencode.exe", ""),
            widget.ProcessInfo(30, 1, "WindowsTerminal.exe", ""),
        ]
        windows = [widget.WindowInfo(99, 30, "Alpha - Windows Terminal")]
        with (
            mock.patch.object(widget, "list_processes", return_value=processes),
            mock.patch.object(widget, "list_windows", return_value=windows),
            self._forbid_process_creation(),
        ):
            self.window._navigate_to_session(snapshot)

        client.select_session.assert_called_once_with(
            "tui_visible", "ses_child", snapshot.request_id
        )
        _, _, payload = self.window.events.get_nowait()
        routed, tui_pid, hwnd, message = payload
        self.assertEqual(message, "")
        self.assertEqual((routed.tui_instance_id, tui_pid, hwnd), ("tui_visible", 4242, 99))

    def test_worker_rejects_empty_tui_id_without_a_focusable_tui(self) -> None:
        snapshot = self._captured_snapshot(tui_id="", tui_pid=None)
        client = mock.Mock()
        client.list_tuis.return_value = [
            widget.TuiRegistration(
                "tui_hidden", 11, r"F:\Projects\Alpha", "ses_root", self.server
            )
        ]
        snapshot = dataclasses.replace(snapshot, client=client)
        processes = [
            widget.ProcessInfo(30, 1, "WindowsTerminal.exe", ""),
        ]
        windows = [widget.WindowInfo(99, 30, "Alpha - Windows Terminal")]
        with (
            mock.patch.object(widget, "list_processes", return_value=processes),
            mock.patch.object(widget, "list_windows", return_value=windows),
            self._forbid_process_creation(),
        ):
            self.window._navigate_to_session(snapshot)

        client.select_session.assert_not_called()
        _, _, payload = self.window.events.get_nowait()
        _, tui_pid, hwnd, message = payload
        self.assertIsNone(tui_pid)
        self.assertEqual(hwnd, 0)
        self.assertEqual(message, widget.NAVIGATION_FAILURE_MESSAGE)

    def test_worker_falls_back_when_exact_switch_unavailable(self) -> None:
        snapshot = self._captured_snapshot()
        client = mock.Mock()
        client.list_tuis.side_effect = widget.RpcError("plugin_unavailable")
        snapshot = dataclasses.replace(snapshot, client=client)
        with (
            mock.patch.object(widget, "list_processes", return_value=[]),
            mock.patch.object(widget, "list_windows", return_value=[]),
        ):
            self.window._navigate_to_session(snapshot)

        _, server_url, payload = self.window.events.get_nowait()
        _, tui_pid, hwnd, message = payload
        self.assertEqual(server_url, self.server)
        self.assertIsNone(tui_pid)
        self.assertEqual(hwnd, 0)
        self.assertEqual(message, widget.NAVIGATION_FAILURE_MESSAGE)

    def test_worker_reports_unexpected_list_tuis_error_neutrally(self) -> None:
        snapshot = self._captured_snapshot(tui_id="tui_a", tui_pid=4242)
        client = mock.Mock()
        client.list_tuis.side_effect = ValueError("secret-prompt-text")
        snapshot = dataclasses.replace(snapshot, client=client)
        with (
            mock.patch.object(widget, "list_processes", return_value=[]),
            mock.patch.object(widget, "list_windows", return_value=[]),
        ):
            self.window._navigate_to_session(snapshot)

        _, _, payload = self.window.events.get_nowait()
        _, tui_pid, hwnd, message = payload
        self.assertEqual(tui_pid, 4242)
        self.assertEqual(hwnd, 0)
        self.assertEqual(message, widget.NAVIGATION_FAILURE_MESSAGE)
        self.assertNotIn("secret-prompt-text", str(payload))

    def test_worker_routes_through_visible_alternative_in_same_directory(self) -> None:
        snapshot = self._captured_snapshot(tui_id="tui_hidden", tui_pid=11)
        client = mock.Mock()
        client.list_tuis.return_value = [
            widget.TuiRegistration(
                "tui_hidden", 11, r"F:\Projects\Alpha", "ses_root", self.server
            ),
            widget.TuiRegistration(
                "tui_otherdir", 19, r"F:\Projects\Beta", "ses_other", self.server
            ),
            widget.TuiRegistration(
                "tui_visible", 20, "f:\\projects\\alpha\\", "ses_other", self.server
            ),
        ]
        snapshot = dataclasses.replace(snapshot, client=client)
        processes = [
            widget.ProcessInfo(19, 31, "opencode.exe", ""),
            widget.ProcessInfo(20, 30, "opencode.exe", ""),
            widget.ProcessInfo(30, 1, "WindowsTerminal.exe", ""),
            widget.ProcessInfo(31, 1, "WindowsTerminal.exe", ""),
        ]
        # Window titles are deliberately misleading: only the process ancestry
        # and normalized registration directory may decide the route.
        windows = [
            widget.WindowInfo(77, 31, "Alpha - Windows Terminal"),
            widget.WindowInfo(99, 30, "Beta - Windows Terminal"),
        ]
        with (
            mock.patch.object(
                widget, "list_processes", return_value=processes
            ) as list_processes,
            mock.patch.object(
                widget, "list_windows", return_value=windows
            ) as list_windows,
            self._forbid_process_creation(),
        ):
            self.window._navigate_to_session(snapshot)

        list_processes.assert_called_once_with()
        list_windows.assert_called_once_with()
        client.select_session.assert_called_once_with(
            "tui_visible", "ses_child", snapshot.request_id
        )
        _, server, payload = self.window.events.get_nowait()
        routed, tui_pid, hwnd, message = payload
        self.assertEqual(server, self.server)
        self.assertEqual(message, "")
        self.assertEqual((tui_pid, hwnd), (20, 99))
        self.assertIsInstance(routed, widget.NavigationSnapshot)
        self.assertEqual(routed.tui_instance_id, "tui_visible")
        self.assertEqual(routed.tui_pid, 20)
        self.assertIsNot(routed, snapshot)
        self.assertEqual(snapshot.tui_instance_id, "tui_hidden")
        self.assertEqual(snapshot.tui_pid, 11)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            routed.request_id = "override"

    def test_worker_orders_focusable_alternatives_by_pid_then_instance_id(self) -> None:
        snapshot = self._captured_snapshot(tui_id="tui_hidden", tui_pid=11)
        client = mock.Mock()
        client.list_tuis.return_value = [
            widget.TuiRegistration(
                "tui_hidden", 11, r"F:\Projects\Alpha", "ses_root", self.server
            ),
            widget.TuiRegistration(
                "tui_z", 20, r"F:\Projects\Alpha", "s1", self.server
            ),
            widget.TuiRegistration(
                "tui_later", 25, r"F:\Projects\Alpha", "s2", self.server
            ),
            widget.TuiRegistration(
                "tui_a", 20, r"F:\Projects\Alpha", "s3", self.server
            ),
        ]
        snapshot = dataclasses.replace(snapshot, client=client)
        processes = [
            widget.ProcessInfo(20, 30, "opencode.exe", ""),
            widget.ProcessInfo(25, 31, "opencode.exe", ""),
            widget.ProcessInfo(30, 1, "WindowsTerminal.exe", ""),
            widget.ProcessInfo(31, 1, "WindowsTerminal.exe", ""),
        ]
        windows = [
            widget.WindowInfo(99, 30, "Terminal"),
            widget.WindowInfo(77, 31, "Terminal"),
        ]
        with (
            mock.patch.object(widget, "list_processes", return_value=processes),
            mock.patch.object(widget, "list_windows", return_value=windows),
        ):
            self.window._navigate_to_session(snapshot)

        client.select_session.assert_called_once_with(
            "tui_a", "ses_child", snapshot.request_id
        )
        _, _, (routed, tui_pid, hwnd, message) = self.window.events.get_nowait()
        self.assertEqual(message, "")
        self.assertEqual((routed.tui_instance_id, tui_pid, hwnd), ("tui_a", 20, 99))

    def test_worker_preserves_an_exact_visible_selected_tui(self) -> None:
        snapshot = self._captured_snapshot(tui_id="tui_exact", tui_pid=5151)
        client = mock.Mock()
        client.list_tuis.return_value = [
            widget.TuiRegistration(
                "tui_exact", 5151, r"F:\Projects\Alpha", "ses_child", self.server
            ),
            widget.TuiRegistration(
                "tui_alternative", 20, r"F:\Projects\Alpha", "ses_root", self.server
            ),
        ]
        snapshot = dataclasses.replace(snapshot, client=client)
        processes = [
            widget.ProcessInfo(5151, 30, "opencode.exe", ""),
            widget.ProcessInfo(20, 31, "opencode.exe", ""),
            widget.ProcessInfo(30, 1, "WindowsTerminal.exe", ""),
            widget.ProcessInfo(31, 1, "WindowsTerminal.exe", ""),
        ]
        windows = [
            widget.WindowInfo(99, 30, "Exact terminal"),
            widget.WindowInfo(77, 31, "Alternative terminal"),
        ]
        with (
            mock.patch.object(
                widget, "list_processes", return_value=processes
            ) as list_processes,
            mock.patch.object(
                widget, "list_windows", return_value=windows
            ) as list_windows,
        ):
            self.window._navigate_to_session(snapshot)

        list_processes.assert_called_once_with()
        list_windows.assert_called_once_with()
        client.select_session.assert_not_called()
        _, _, (routed, tui_pid, hwnd, message) = self.window.events.get_nowait()
        self.assertEqual(message, "")
        self.assertEqual((routed.tui_instance_id, tui_pid, hwnd), ("tui_exact", 5151, 99))

    def test_worker_rejects_unfocusable_selection_without_wrong_directory_fallback(
        self,
    ) -> None:
        snapshot = self._captured_snapshot(tui_id="tui_hidden", tui_pid=11)
        client = mock.Mock()
        client.list_tuis.return_value = [
            widget.TuiRegistration(
                "tui_hidden", 11, r"F:\Projects\Alpha", "ses_root", self.server
            ),
            widget.TuiRegistration(
                "tui_otherdir", 19, r"F:\Projects\Beta", "ses_other", self.server
            ),
        ]
        snapshot = dataclasses.replace(snapshot, client=client)
        processes = [
            widget.ProcessInfo(19, 31, "opencode.exe", ""),
            widget.ProcessInfo(31, 1, "WindowsTerminal.exe", ""),
        ]
        windows = [widget.WindowInfo(77, 31, "Alpha - Windows Terminal")]
        with (
            mock.patch.object(widget, "list_processes", return_value=processes),
            mock.patch.object(widget, "list_windows", return_value=windows),
            self._forbid_process_creation(),
        ):
            self.window._navigate_to_session(snapshot)

        client.select_session.assert_not_called()
        _, _, payload = self.window.events.get_nowait()
        routed, tui_pid, hwnd, message = payload
        self.assertEqual(message, widget.NAVIGATION_FAILURE_MESSAGE)
        self.assertEqual((tui_pid, hwnd), (11, 0))
        self.assertEqual(routed.tui_instance_id, "tui_hidden")

        self.window.tui_roots = [
            widget.TuiRegistration(
                "tui_hidden", 11, r"F:\Projects\Alpha", "ses_child", self.server
            )
        ]
        with mock.patch.object(self.window, "_show_transient") as show:
            self.window._apply_navigation(*payload)
        show.assert_called_once_with(widget.NAVIGATION_FAILURE_MESSAGE)
        self.assertEqual(
            self.window.tui_roots[0].current_session_id, "ses_child"
        )

    def _route_to_root_snapshot(self, *, tui_id: str, tui_pid: int) -> Any:
        snapshot = self._captured_snapshot(tui_id=tui_id, tui_pid=tui_pid)
        return dataclasses.replace(
            snapshot,
            session_id="ses_root",
            root_session_id="ses_root",
            title="Root session",
        )

    def test_apply_navigation_updates_routed_root_before_render(self) -> None:
        self.window.tui_roots = [
            widget.TuiRegistration(
                "tui_a", 999, r"F:\Projects\Alpha", "ses_child", self.server
            ),
            widget.TuiRegistration(
                "tui_other", 12, r"F:\Projects\Beta", "ses_root", self.other_server
            ),
        ]
        snapshot = self._route_to_root_snapshot(tui_id="tui_a", tui_pid=10)
        with (
            mock.patch.object(widget, "activate_window", return_value=True) as activate,
            mock.patch.object(self.window, "_show_transient") as show,
            mock.patch.object(self.window, "_render") as render,
        ):
            self.window._apply_navigation(snapshot, 10, 99, "")

        activate.assert_called_once_with(99)
        show.assert_called_once_with(widget.NAVIGATION_SUCCESS_MESSAGE)
        render.assert_not_called()
        routed = next(
            item for item in self.window.tui_roots if item.tui_instance_id == "tui_a"
        )
        self.assertEqual((routed.current_session_id, routed.pid), ("ses_root", 10))
        other = next(
            item for item in self.window.tui_roots if item.tui_instance_id == "tui_other"
        )
        self.assertEqual((other.current_session_id, other.pid), ("ses_root", 12))

        self.window._render()
        self.assertIn((self.server, "ses_root"), self.window.cards)
        self.assertNotIn((self.server, "ses_child"), self.window.cards)

    def test_apply_navigation_failure_never_mutates_roots(self) -> None:
        self.window.tui_roots = [
            widget.TuiRegistration(
                "tui_a", 999, r"F:\Projects\Alpha", "ses_other", self.server
            )
        ]
        snapshot = self._route_to_root_snapshot(tui_id="tui_a", tui_pid=10)
        before = list(self.window.tui_roots)
        with mock.patch.object(self.window, "_show_transient") as show:
            self.window._apply_navigation(
                snapshot, 10, 99, widget.NAVIGATION_FAILURE_MESSAGE
            )
        show.assert_called_once_with(widget.NAVIGATION_FAILURE_MESSAGE)
        self.assertEqual(self.window.tui_roots, before)
        self.assertEqual(self.window.tui_roots[0].current_session_id, "ses_other")

    def test_apply_navigation_keeps_acknowledged_route_when_focus_fails(self) -> None:
        self.window.tui_roots = [
            widget.TuiRegistration(
                "tui_a", 999, r"F:\Projects\Alpha", "ses_child", self.server
            )
        ]
        snapshot = self._route_to_root_snapshot(tui_id="tui_a", tui_pid=10)
        with (
            mock.patch.object(widget, "activate_window", return_value=False),
            mock.patch.object(self.window, "_show_transient") as show,
        ):
            self.window._apply_navigation(snapshot, 10, 99, "")

        show.assert_called_once_with(widget.NAVIGATION_FAILURE_MESSAGE)
        routed = self.window.tui_roots[0]
        self.assertEqual((routed.current_session_id, routed.pid), ("ses_root", 10))

    def test_stale_poll_cannot_rollback_or_remove_acknowledged_route(self) -> None:
        self.window.tui_roots = [
            widget.TuiRegistration("tui_a", 10, "C:/p", "ses_child", self.server)
        ]
        snapshot = self._route_to_root_snapshot(tui_id="tui_a", tui_pid=10)
        with mock.patch.object(widget.time, "monotonic", return_value=100.0):
            self.window._apply_navigation(snapshot, 10, 99, "")

        stale = widget.TuiPollObservation(
            (
                widget.TuiRegistration(
                    "tui_a", 10, "C:/p", "ses_child", self.server
                ),
            ),
            99.0,
        )
        self.window.events.put(("tuis", self.server, stale))
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        routed = next(
            item for item in self.window.tui_roots if item.tui_instance_id == "tui_a"
        )
        self.assertEqual(routed.current_session_id, "ses_root")

        stale_missing = widget.TuiPollObservation((), 99.5)
        self.window.events.put(("tuis", self.server, stale_missing))
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        routed = next(
            item for item in self.window.tui_roots if item.tui_instance_id == "tui_a"
        )
        self.assertEqual(routed.current_session_id, "ses_root")

    def test_newer_poll_takes_authority_after_ack(self) -> None:
        self.window.tui_roots = [
            widget.TuiRegistration("tui_a", 10, "C:/p", "ses_child", self.server)
        ]
        snapshot = self._route_to_root_snapshot(tui_id="tui_a", tui_pid=10)
        with mock.patch.object(widget.time, "monotonic", return_value=100.0):
            self.window._apply_navigation(snapshot, 10, 99, "")

        authoritative = widget.TuiPollObservation(
            (widget.TuiRegistration("tui_a", 11, "C:/p", "ses_other", self.server),),
            101.0,
        )
        self.window.events.put(("tuis", self.server, authoritative))
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        routed = next(
            item for item in self.window.tui_roots if item.tui_instance_id == "tui_a"
        )
        self.assertEqual((routed.current_session_id, routed.pid), ("ses_other", 11))

        disappeared = widget.TuiPollObservation((), 102.0)
        self.window.events.put(("tuis", self.server, disappeared))
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        self.assertFalse(
            any(item.tui_instance_id == "tui_a" for item in self.window.tui_roots)
        )

    def test_worker_ack_time_controls_poll_authority_at_ui_drain(self) -> None:
        self.window.tui_roots = [
            widget.TuiRegistration("tui_a", 4242, "C:/p", "ses_other", self.server)
        ]
        navigation = self._queue_worker_ack(
            tui_id="tui_a", pid=4242, acked_at=10.0
        )
        self.window.events.put(navigation)
        self.window.events.put(
            (
                "tuis",
                self.server,
                widget.TuiPollObservation(
                    (
                        widget.TuiRegistration(
                            "tui_a", 4243, "C:/p", "ses_new", self.server
                        ),
                    ),
                    11.0,
                ),
            )
        )
        with (
            mock.patch.object(widget.time, "monotonic", return_value=20.0),
            mock.patch.object(widget, "activate_window", return_value=True),
            mock.patch.object(self.window, "_show_transient"),
            mock.patch.object(self.window, "_render"),
        ):
            self.window._drain_events()
        routed = next(
            item for item in self.window.tui_roots if item.tui_instance_id == "tui_a"
        )
        self.assertEqual((routed.current_session_id, routed.pid), ("ses_new", 4243))

        navigation = self._queue_worker_ack(
            tui_id="tui_a", pid=4243, acked_at=12.0
        )
        self.window.events.put(navigation)
        self.window.events.put(
            ("tuis", self.server, widget.TuiPollObservation((), 9.0))
        )
        with (
            mock.patch.object(widget.time, "monotonic", return_value=20.0),
            mock.patch.object(widget, "activate_window", return_value=True),
            mock.patch.object(self.window, "_show_transient"),
            mock.patch.object(self.window, "_render"),
        ):
            self.window._drain_events()
        routed = next(
            item for item in self.window.tui_roots if item.tui_instance_id == "tui_a"
        )
        self.assertEqual((routed.current_session_id, routed.pid), ("ses_child", 4243))

    def test_poll_applied_before_older_worker_ack_wins(self) -> None:
        poll_root = widget.TuiRegistration(
            "tui_a", 5151, "C:/p", "ses_new", self.server
        )
        self.window.events.put(self._poll_event((poll_root,), 11.0))
        self.window.events.put(
            self._queue_worker_ack(tui_id="tui_a", pid=4242, acked_at=10.0)
        )
        with self._drain_navigation() as (_, show):
            pass
        routed = self._route_of()
        self.assertEqual((routed.current_session_id, routed.pid), ("ses_new", 5151))
        self.assertNotIn((self.server, "tui_a"), self.window._route_ack_overrides)
        show.assert_called_once_with(widget.NAVIGATION_SUCCESS_MESSAGE)

        later_root = widget.TuiRegistration(
            "tui_a", 6161, "C:/p", "ses_later", self.server
        )
        self.window.events.put(self._poll_event((later_root,), 12.0))
        with self._drain_navigation():
            pass
        routed = self._route_of()
        self.assertEqual((routed.current_session_id, routed.pid), ("ses_later", 6161))

    def test_legacy_unmarked_poll_supersedes_timestamped_ack(self) -> None:
        poll_root = widget.TuiRegistration(
            "tui_a", 5151, "C:/p", "ses_legacy", self.server
        )
        # Explicit unmarked payload: normalization must treat it as inf.
        self.window.events.put(("tuis", self.server, (poll_root,)))
        self.window.events.put(
            self._queue_worker_ack(tui_id="tui_a", pid=4242, acked_at=10.0)
        )
        with self._drain_navigation():
            pass
        routed = self._route_of()
        self.assertEqual((routed.current_session_id, routed.pid), ("ses_legacy", 5151))
        self.assertNotIn((self.server, "tui_a"), self.window._route_ack_overrides)

    def test_poll_starting_exactly_at_ack_is_authoritative_in_both_orders(self) -> None:
        poll_root = widget.TuiRegistration(
            "tui_a", 5151, "C:/p", "ses_boundary", self.server
        )
        self.window.events.put(self._poll_event((poll_root,), 10.0))
        self.window.events.put(
            self._queue_worker_ack(tui_id="tui_a", pid=4242, acked_at=10.0)
        )
        with self._drain_navigation():
            pass
        routed = self._route_of()
        self.assertEqual((routed.current_session_id, routed.pid), ("ses_boundary", 5151))

        self.window.tui_roots = [
            widget.TuiRegistration("tui_a", 4242, "C:/p", "ses_other", self.server)
        ]
        self.window.events.put(
            self._queue_worker_ack(tui_id="tui_a", pid=4242, acked_at=10.0)
        )
        self.window.events.put(self._poll_event((poll_root,), 10.0))
        with self._drain_navigation():
            pass
        routed = self._route_of()
        self.assertEqual((routed.current_session_id, routed.pid), ("ses_boundary", 5151))

    def test_focus_session_tags_navigation_with_current_generation(self) -> None:
        self._install_workers(self.server)
        generation = self.window.worker_generations[self.server]
        snapshot = self._captured_snapshot(tui_id="tui_a", tui_pid=10)
        self.assertEqual(getattr(snapshot, "generation", None), generation)
        self.window._queue_navigation(snapshot, 10, "", hwnd=99)
        event = self.window.events.get_nowait()
        self.assertEqual(len(event), 3)
        self.assertEqual((event[0], event[1]), ("navigation", self.server))
        self.assertEqual(event[2][0], snapshot)
        self.assertEqual(event[2][0].generation, generation)

    def test_stale_generation_navigation_is_ignored_after_service_restart(self) -> None:
        self._install_workers(self.server)
        old_generation = self.window.worker_generations[self.server]
        stale_snapshot = self._captured_snapshot(tui_id="tui_a", tui_pid=10)
        self.window.tui_roots = [
            widget.TuiRegistration("tui_a", 10, "C:/p", "ses_other", self.server)
        ]
        before = list(self.window.tui_roots)

        self.window._retire_service(self.server)
        self._install_workers(self.server)
        current_generation = self.window.worker_generations[self.server]
        self.assertNotEqual(current_generation, old_generation)

        self.window.events.put(
            ("navigation", self.server, (stale_snapshot, 10, 99, ""))
        )
        with self._drain_navigation() as (activate, show):
            pass
        activate.assert_not_called()
        show.assert_not_called()
        self.assertEqual(self.window.tui_roots, before)
        self.assertEqual(self.window._route_ack_overrides, {})

        current_snapshot = self._captured_snapshot(tui_id="tui_a", tui_pid=10)
        self.assertEqual(current_snapshot.generation, current_generation)
        self.window.events.put(
            ("navigation", self.server, (current_snapshot, 10, 99, ""))
        )
        with self._drain_navigation() as (activate, show):
            pass
        activate.assert_called_once_with(99)
        show.assert_called_once_with(widget.NAVIGATION_SUCCESS_MESSAGE)
        self.assertEqual(self._route_of().current_session_id, "ses_child")

    def test_navigation_for_inactive_service_is_ignored(self) -> None:
        self._install_workers(self.server)
        snapshot = self._captured_snapshot(tui_id="tui_a", tui_pid=10)
        self.window.tui_roots = [
            widget.TuiRegistration("tui_a", 10, "C:/p", "ses_other", self.server)
        ]
        before = list(self.window.tui_roots)
        self.window.active_service_urls = {self.other_server}
        self.assertEqual(
            snapshot.generation, self.window.worker_generations[self.server]
        )
        self.window.events.put(
            ("navigation", self.server, (snapshot, 10, 99, ""))
        )
        with self._drain_navigation() as (activate, show):
            pass
        activate.assert_not_called()
        show.assert_not_called()
        self.assertEqual(self.window.tui_roots, before)

    def test_old_generation_poll_marker_does_not_block_new_generation_ack(self) -> None:
        self._install_workers(self.server)
        old_generation = self.window.worker_generations[self.server]
        old_poll = widget.TuiRegistration(
            "tui_a", 10, "C:/p", "ses_old_poll", self.server
        )
        self.window.events.put(
            self._poll_event((old_poll,), 100.0, generation=old_generation)
        )
        with self._drain_navigation():
            pass
        self.assertEqual(self._route_of().current_session_id, "ses_old_poll")

        self.window._retire_service(self.server)
        self._install_workers(self.server)
        self.window.events.put(
            self._queue_worker_ack(tui_id="tui_a", pid=4242, acked_at=10.0)
        )
        with self._drain_navigation():
            pass
        self.assertEqual(self._route_of().current_session_id, "ses_child")

    def test_route_ack_overrides_are_scoped_and_cleared_on_retirement(self) -> None:
        self.window.active_service_urls = {self.server, self.other_server}
        self.window.tui_roots = [
            widget.TuiRegistration("tui_a", 10, "C:/p", "ses_child", self.server),
            widget.TuiRegistration(
                "tui_b", 20, "C:/p", "ses_child", self.other_server
            ),
        ]
        snap_a = self._route_to_root_snapshot(tui_id="tui_a", tui_pid=10)
        snap_b = dataclasses.replace(
            self._route_to_root_snapshot(tui_id="tui_b", tui_pid=20),
            server_url=self.other_server,
        )
        with mock.patch.object(widget.time, "monotonic", side_effect=[100.0, 100.0]):
            self.window._apply_navigation(snap_a, 10, 99, "")
            self.window._apply_navigation(snap_b, 20, 99, "")

        stale_other = widget.TuiPollObservation(
            (widget.TuiRegistration("tui_b", 20, "C:/p", "ses_old", self.other_server),),
            99.0,
        )
        self.window.events.put(("tuis", self.other_server, stale_other))
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        tui_b = next(
            item for item in self.window.tui_roots if item.tui_instance_id == "tui_b"
        )
        self.assertEqual(tui_b.current_session_id, "ses_root")

        self.window.events.put(("services", "", [widget.ServiceEndpoint(self.other_server, "s")]))
        with mock.patch.object(self.window, "_render"):
            self.window._drain_events()
        self.assertNotIn(
            (self.server, "tui_a"), self.window._route_ack_overrides
        )
        self.assertIn((self.other_server, "tui_b"), self.window._route_ack_overrides)

    def test_apply_navigation_only_activates_the_queued_hwnd(self) -> None:
        snapshot = self._captured_snapshot()
        with (
            mock.patch.object(widget, "list_processes") as processes,
            mock.patch.object(widget, "activate_window") as activate,
            mock.patch.object(self.window, "_show_transient") as show,
        ):
            self.window._apply_navigation(snapshot, 4242, 99, "")

        processes.assert_not_called()
        activate.assert_called_once_with(99)
        show.assert_called_once_with(widget.NAVIGATION_SUCCESS_MESSAGE)

    def test_apply_navigation_rejection_never_focuses_or_reports_success(self) -> None:
        snapshot = self._captured_snapshot()
        message = "Exact switch unavailable: plugin not loaded"
        with (
            mock.patch.object(widget, "list_processes") as processes,
            mock.patch.object(widget, "activate_window") as activate,
            mock.patch.object(self.window, "_show_transient") as show,
        ):
            # A last-known PID must not be mistaken for a successful exact switch,
            # and internal reasons must never reach the UI.
            self.window._apply_navigation(snapshot, 4242, 77, message)

        processes.assert_not_called()
        activate.assert_not_called()
        show.assert_called_once_with(widget.NAVIGATION_FAILURE_MESSAGE)

    def test_apply_navigation_activation_exception_is_neutral(self) -> None:
        snapshot = self._captured_snapshot()
        with (
            mock.patch.object(widget, "activate_window", side_effect=RuntimeError("secret-prompt-text")),
            mock.patch.object(self.window, "_show_transient") as show,
        ):
            self.window._apply_navigation(snapshot, 4242, 99, "")

        show.assert_called_once_with(widget.NAVIGATION_FAILURE_MESSAGE)
        self.assertNotIn("secret-prompt-text", str(show.call_args))

    def test_apply_navigation_false_activation_reports_failure(self) -> None:
        snapshot = self._captured_snapshot()
        with (
            mock.patch.object(widget, "activate_window", return_value=False),
            mock.patch.object(self.window, "_show_transient") as show,
        ):
            self.window._apply_navigation(snapshot, 4242, 99, "")

        show.assert_called_once_with(widget.NAVIGATION_FAILURE_MESSAGE)

    def test_drain_events_survives_activation_exception(self) -> None:
        snapshot = self._captured_snapshot()
        self.window.events.put(
            ("navigation", self.server, (snapshot, 4242, 99, ""))
        )
        with (
            mock.patch.object(widget, "activate_window", side_effect=RuntimeError("secret-prompt-text")),
            mock.patch.object(self.window, "_show_transient") as show,
            mock.patch.object(self.window, "_render"),
        ):
            self.window._drain_events()

        show.assert_called_once_with(widget.NAVIGATION_FAILURE_MESSAGE)

    def test_old_transient_timer_does_not_clear_new_message(self) -> None:
        callbacks: list[Any] = []

        def capture(_milliseconds: int, callback: Any) -> None:
            callbacks.append(callback)

        with mock.patch.object(widget.QTimer, "singleShot", side_effect=capture):
            self.window._show_transient(widget.NAVIGATION_FAILURE_MESSAGE)
            self.window._show_transient(widget.NAVIGATION_SUCCESS_MESSAGE)

        self.assertEqual(len(callbacks), 2)
        with mock.patch.object(self.window, "_render") as render:
            callbacks[0]()
            self.assertEqual(
                self.window.transient_message, widget.NAVIGATION_SUCCESS_MESSAGE
            )
            render.assert_not_called()
            callbacks[1]()
            self.assertEqual(self.window.transient_message, "")
            render.assert_called_once()


class SoundWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self) -> None:
        self.server = "http://127.0.0.1:28894"
        patcher = mock.patch("widget.winsound")
        self.winsound = patcher.start()
        self.winsound.SND_FILENAME = 0x00020000
        self.winsound.SND_ASYNC = 0x0001
        self.addCleanup(patcher.stop)

    def make_app(self) -> widget.AuroraWindow:
        window = widget.AuroraWindow(autostart=False)
        window.active_service_urls = {self.server}
        self.addCleanup(window.close)
        return window

    def _root(self, session_id: str = "ses_1") -> list[widget.TuiRegistration]:
        return [
            widget.TuiRegistration(
                "tui_a", 10, r"F:\Projects\Alpha", session_id, self.server
            )
        ]

    def _question_event(
        self, session_id: str = "ses_1", form_id: str = "form_1"
    ) -> tuple[str, str, dict[str, Any]]:
        return (
            "event",
            self.server,
            {
                "type": "form.created",
                "data": {
                    "id": form_id,
                    "sessionID": session_id,
                    "kind": "question",
                },
            },
        )

    def _wav_path(self, kind: str) -> str:
        return _sound_path(kind)

    def _play_flags(self) -> int:
        return self.winsound.SND_FILENAME | self.winsound.SND_ASYNC

    def test_question_event_renders_question_icon_before_deferred_sound(self) -> None:
        app = self.make_app()
        app.tui_roots = self._root()
        event = self._question_event()
        timeline: list[str] = []
        observed: list[tuple[str, str, str]] = []
        original_render = app._render
        original_single_shot = widget.QTimer.singleShot

        def render() -> None:
            timeline.append("render")
            original_render()

        def schedule(milliseconds: int, callback: Any) -> None:
            timeline.append("schedule")
            original_single_shot(milliseconds, callback)

        def play(kind: str, session_id: str) -> bool:
            state = app.store.get(self.server, session_id)
            card = app.cards.get((self.server, session_id))
            observed.append(
                (kind, state.status, card.indicator.status if card else "missing")
            )
            timeline.append("play")
            return True

        with (
            mock.patch.object(app, "_render", side_effect=render) as render_mock,
            mock.patch.object(widget.QTimer, "singleShot", side_effect=schedule),
            mock.patch.object(app.sounds, "play", side_effect=play) as play_mock,
        ):
            app.events.put(event)
            app.events.put(event)
            app._drain_events()

            self.assertEqual(timeline, ["render", "schedule"])
            render_mock.assert_called_once_with()
            play_mock.assert_not_called()
            self.assertEqual(
                app._pending_notification_intents, [("question", "ses_1")]
            )
            self.assertEqual(app.store.get(self.server, "ses_1").status, "question")
            self.assertEqual(
                app.cards[(self.server, "ses_1")].indicator.status, "question"
            )

            self.app.processEvents()

        self.assertEqual(timeline, ["render", "schedule", "play"])
        self.assertEqual(observed, [("question", "question", "question")])
        play_mock.assert_called_once_with("question", "ses_1")

    def test_completed_event_renders_idle_icon_before_deferred_sound(self) -> None:
        app = self.make_app()
        app.tui_roots = self._root()
        timeline: list[str] = []
        observed: list[tuple[str, str, str]] = []
        original_render = app._render
        original_single_shot = widget.QTimer.singleShot

        app.events.put(
            (
                "event",
                self.server,
                {
                    "type": "session.status",
                    "data": {"sessionID": "ses_1", "status": "busy"},
                },
            )
        )
        app.events.put(
            (
                "event",
                self.server,
                {
                    "type": "session.status",
                    "data": {"sessionID": "ses_1", "status": "idle"},
                },
            )
        )

        def render() -> None:
            timeline.append("render")
            original_render()

        def schedule(milliseconds: int, callback: Any) -> None:
            timeline.append("schedule")
            original_single_shot(milliseconds, callback)

        def play(kind: str, session_id: str) -> bool:
            state = app.store.get(self.server, session_id)
            card = app.cards.get((self.server, session_id))
            observed.append(
                (kind, state.status, card.indicator.status if card else "missing")
            )
            timeline.append("play")
            return True

        with (
            mock.patch.object(app, "_render", side_effect=render),
            mock.patch.object(widget.QTimer, "singleShot", side_effect=schedule),
            mock.patch.object(app.sounds, "play", side_effect=play) as play_mock,
        ):
            app._drain_events()

            self.assertEqual(timeline, ["render", "schedule"])
            play_mock.assert_not_called()
            self.assertEqual(
                app._pending_notification_intents, [("completed", "ses_1")]
            )
            self.assertEqual(app.store.get(self.server, "ses_1").status, "idle")
            self.assertEqual(
                app.cards[(self.server, "ses_1")].indicator.status, "idle"
            )

            self.app.processEvents()

        self.assertEqual(timeline, ["render", "schedule", "play"])
        self.assertEqual(observed, [("completed", "idle", "idle")])
        play_mock.assert_called_once_with("completed", "ses_1")

    def test_notification_intents_keep_queue_order_across_multiple_drains(self) -> None:
        app = self.make_app()
        app.tui_roots = [
            *self._root("ses_1"),
            *self._root("ses_2"),
            *self._root("ses_3"),
        ]
        completed_events = (
            (
                "event",
                self.server,
                {
                    "type": "session.status",
                    "data": {"sessionID": "ses_2", "status": "busy"},
                },
            ),
            (
                "event",
                self.server,
                {
                    "type": "session.status",
                    "data": {"sessionID": "ses_2", "status": "idle"},
                },
            ),
        )

        with (
            mock.patch.object(app.sounds, "play") as play,
            mock.patch.object(
                widget.QTimer,
                "singleShot",
                wraps=widget.QTimer.singleShot,
            ) as single_shot,
        ):
            app.events.put(self._question_event("ses_1", "form_1"))
            app._drain_events()
            for event in completed_events:
                app.events.put(event)
            app._drain_events()
            app.events.put(self._question_event("ses_3", "form_3"))
            app._drain_events()

            play.assert_not_called()
            single_shot.assert_called_once()
            self.assertEqual(
                app._pending_notification_intents,
                [
                    ("question", "ses_1"),
                    ("completed", "ses_2"),
                    ("question", "ses_3"),
                ],
            )

            self.app.processEvents()

        self.assertEqual(
            play.call_args_list,
            [
                mock.call("question", "ses_1"),
                mock.call("completed", "ses_2"),
                mock.call("question", "ses_3"),
            ],
        )

    def test_close_cancels_pending_notification_flush(self) -> None:
        app = self.make_app()
        app.tui_roots = self._root()

        with mock.patch.object(app.sounds, "play") as play:
            app.events.put(self._question_event())
            app._drain_events()
            play.assert_not_called()

            app.close()
            self.app.processEvents()

        play.assert_not_called()

    def test_permission_signal_does_not_play(self) -> None:
        app = self.make_app()
        app.tui_roots = self._root()
        app.events.put(
            (
                "event",
                self.server,
                {
                    "type": "permission.asked",
                    "data": {
                        "id": "form_1",
                        "requestID": "req_1",
                        "sessionID": "ses_1",
                    },
                },
            )
        )

        with mock.patch.object(app, "_render"):
            app._drain_events()

        self.winsound.PlaySound.assert_not_called()

    def test_event_without_tui_registration_does_not_play(self) -> None:
        app = self.make_app()
        app.events.put(
            (
                "event",
                self.server,
                {
                    "type": "session.status",
                    "data": {"sessionID": "ses_1", "status": "busy"},
                },
            )
        )
        app.events.put(
            (
                "event",
                self.server,
                {
                    "type": "session.status",
                    "data": {"sessionID": "ses_1", "status": "idle"},
                },
            )
        )

        with mock.patch.object(app, "_render"):
            app._drain_events()

        self.winsound.PlaySound.assert_not_called()

    def test_event_for_registration_of_other_server_does_not_play(self) -> None:
        app = self.make_app()
        app.tui_roots = [
            widget.TuiRegistration(
                "tui_other",
                10,
                r"F:\Projects\Alpha",
                "ses_1",
                "http://127.0.0.1:2",
            )
        ]
        app.events.put(
            (
                "event",
                self.server,
                {
                    "type": "session.status",
                    "data": {"sessionID": "ses_1", "status": "busy"},
                },
            )
        )
        app.events.put(
            (
                "event",
                self.server,
                {
                    "type": "session.status",
                    "data": {"sessionID": "ses_1", "status": "idle"},
                },
            )
        )

        with mock.patch.object(app, "_render"):
            app._drain_events()

        self.winsound.PlaySound.assert_not_called()

    def test_event_without_explicit_session_id_does_not_play(self) -> None:
        app = self.make_app()
        app.tui_roots = self._root()
        app.events.put(
            (
                "event",
                self.server,
                {"type": "session.status", "data": {"id": "ses_1", "status": "busy"}},
            )
        )
        app.events.put(
            (
                "event",
                self.server,
                {"type": "session.status", "data": {"id": "ses_1", "status": "idle"}},
            )
        )

        with mock.patch.object(app, "_render"):
            app._drain_events()

        self.winsound.PlaySound.assert_not_called()

    def test_event_for_session_outside_open_chats_does_not_play(self) -> None:
        app = self.make_app()
        app.tui_roots = self._root("ses_open")
        app.events.put(
            (
                "bootstrap",
                self.server,
                ([{"id": "ses_open"}, {"id": "ses_hidden"}], set(), {}, {}),
            )
        )
        app.events.put(self._question_event("ses_hidden"))

        with mock.patch.object(app, "_render"):
            app._drain_events()

        self.winsound.PlaySound.assert_not_called()

    def test_control_events_never_play(self) -> None:
        app = self.make_app()
        app.sounds = mock.Mock()
        for message in (
            ("bootstrap", self.server, ([], set(), {}, {})),
            ("services", "", []),
            ("tuis", self.server, []),
            ("tuis_error", self.server, None),
            ("connection", self.server, None),
            ("navigation", self.server, (None, None, 0, "")),
        ):
            app.events.put(message)

        with mock.patch.object(app, "_render"):
            app._drain_events()

        app.sounds.play.assert_not_called()

    def test_mute_suppresses_question_sound(self) -> None:
        app = self.make_app()
        app.tui_roots = self._root()
        app.muted = True
        with mock.patch.object(app, "_render"):
            app.events.put(self._question_event())
            app._drain_events()
            self.app.processEvents()

        self.winsound.PlaySound.assert_not_called()

    def test_active_window_plays_question_and_completion_sounds(self) -> None:
        with mock.patch.object(
            widget.AuroraWindow, "isActiveWindow", return_value=True
        ):
            app = self.make_app()
        app.tui_roots = self._root()
        with mock.patch.object(app, "_render"):
            app.events.put(self._question_event())
            app.events.put(
                (
                    "event",
                    self.server,
                    {
                        "type": "session.status",
                        "data": {"sessionID": "ses_1", "status": "busy"},
                    },
                )
            )
            app.events.put(
                (
                    "event",
                    self.server,
                    {
                        "type": "session.status",
                        "data": {"sessionID": "ses_1", "status": "idle"},
                    },
                )
            )
            app._drain_events()
            self.app.processEvents()

        self.assertEqual(
            self.winsound.PlaySound.call_args_list,
            [
                mock.call(self._wav_path("question"), self._play_flags()),
                mock.call(self._wav_path("completed"), self._play_flags()),
            ],
        )

    def test_legacy_message_beep_is_not_used(self) -> None:
        app = self.make_app()
        app.tui_roots = self._root()
        with mock.patch.object(app, "_render"):
            app.events.put(self._question_event())
            app._drain_events()
            self.app.processEvents()

        self.winsound.PlaySound.assert_called_once()
        self.winsound.MessageBeep.assert_not_called()


class SoundPlayerTests(unittest.TestCase):
    def test_plays_each_kind_once_per_session_within_cooldown(self):
        winsound = mock.Mock(SND_FILENAME=0x00020000, SND_ASYNC=0x0001)
        flags = winsound.SND_FILENAME | winsound.SND_ASYNC
        question = _sound_path("question")
        completed = _sound_path("completed")
        player = widget.SoundPlayer(
            paths={"question": question, "completed": completed},
            muted=lambda: False,
            winsound_module=winsound,
        )

        self.assertTrue(player.play("question", "ses_1", now=100.0))
        self.assertFalse(player.play("question", "ses_1", now=100.5))
        self.assertTrue(player.play("question", "ses_2", now=100.5))
        self.assertTrue(player.play("completed", "ses_1", now=100.5))
        self.assertTrue(player.play("question", "ses_1", now=101.0))
        self.assertEqual(
            winsound.PlaySound.call_args_list,
            [
                mock.call(question, flags),
                mock.call(question, flags),
                mock.call(completed, flags),
                mock.call(question, flags),
            ],
        )

    def test_mute_suppresses_sound(self):
        winsound = mock.Mock()
        muted_player = widget.SoundPlayer(
            paths={"question": _sound_path("question")},
            muted=lambda: True,
            winsound_module=winsound,
        )

        self.assertFalse(muted_player.play("question", "ses_1", now=1.0))
        winsound.PlaySound.assert_not_called()

    def test_missing_winsound_does_not_crash(self):
        player = widget.SoundPlayer(
            paths={"question": "q.wav"},
            muted=lambda: False,
            winsound_module=None,
        )

        self.assertFalse(player.play("question", "ses_1", now=1.0))

    def test_play_sound_error_does_not_consume_cooldown(self):
        winsound = mock.Mock(SND_FILENAME=0x00020000, SND_ASYNC=0x0001)
        flags = winsound.SND_FILENAME | winsound.SND_ASYNC
        question = _sound_path("question")
        player = widget.SoundPlayer(
            paths={"question": question},
            muted=lambda: False,
            winsound_module=winsound,
        )

        winsound.PlaySound.side_effect = RuntimeError("no audio device")
        self.assertFalse(player.play("question", "ses_1", now=100.0))
        self.assertEqual(player.last_played, {})

        winsound.PlaySound.side_effect = None
        self.assertTrue(player.play("question", "ses_1", now=100.0))
        self.assertEqual(
            winsound.PlaySound.call_args_list,
            [mock.call(question, flags), mock.call(question, flags)],
        )

    def test_missing_wav_file_does_not_play_or_consume_cooldown(self):
        winsound = mock.Mock(SND_FILENAME=0x00020000, SND_ASYNC=0x0001)
        player = widget.SoundPlayer(
            paths={"question": _sound_path("missing")},
            muted=lambda: False,
            winsound_module=winsound,
        )

        self.assertFalse(player.play("question", "ses_1", now=100.0))
        winsound.PlaySound.assert_not_called()
        self.assertEqual(player.last_played, {})

    def test_uses_current_module_winsound_when_not_injected(self):
        with mock.patch("widget.winsound") as winsound:
            winsound.SND_FILENAME = 0x00020000
            winsound.SND_ASYNC = 0x0001
            question = _sound_path("question")
            player = widget.SoundPlayer(
                paths={"question": question},
                muted=lambda: False,
            )

            self.assertTrue(player.play("question", "ses_1", now=1.0))
            winsound.PlaySound.assert_called_once_with(
                question, winsound.SND_FILENAME | winsound.SND_ASYNC
            )


if __name__ == "__main__":
    unittest.main()
