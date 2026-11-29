import base64
import json
import time
import unittest

import widget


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

    def test_indicator_visuals_cover_all_states(self):
        self.assertEqual(widget.indicator_visual("busy").symbol, "")
        self.assertTrue(widget.indicator_visual("busy").animated)
        self.assertEqual(widget.indicator_visual("idle").symbol, "✓")
        self.assertEqual(widget.indicator_visual("permission").symbol, "!")
        self.assertEqual(widget.indicator_visual("retry").symbol, "!")
        self.assertEqual(widget.indicator_visual("error").symbol, "×")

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
        self.assertEqual(state.status, "error")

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


class ProcessSelectionTests(unittest.TestCase):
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

    def test_parse_tui_registrations_keeps_only_routing_metadata(self):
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
            }
        )
        self.assertEqual(len(registrations), 1)
        self.assertEqual(registrations[0].tui_instance_id, "tui_a")
        self.assertEqual(registrations[0].current_session_id, "ses_root")
        self.assertFalse(hasattr(registrations[0], "prompt"))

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


if __name__ == "__main__":
    unittest.main()
