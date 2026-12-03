"""Offscreen Qt tests for the Aurora Compact presentation layer."""

from __future__ import annotations

import contextlib
import dataclasses
import io
import os
from pathlib import Path
import threading
import time
import unittest
from unittest import mock
from typing import Any, Callable
from xml.etree import ElementTree

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import (  # noqa: E402
    QByteArray,
    QEasingCurve,
    QEvent,
    QPointF,
    QPoint,
    QObject,
    QRect,
    QSize,
    Signal,
    Qt,
)
from PySide6.QtGui import QCursor, QImage, QMouseEvent  # noqa: E402
from PySide6.QtSvg import QSvgRenderer  # noqa: E402
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QWidget  # noqa: E402

import widget  # noqa: E402


ROOT = Path(__file__).resolve().parent.parent
ICONS = ROOT / "assets" / "icons"
EXPECTED_ICONS = (
    "logo-flow",
    "chevron-down",
    "chevron-up",
    "volume-2",
    "volume-x",
    "x",
    "check",
    "triangle-alert",
    "terminal",
    "question-mark",
    "pin",
)


class QtTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def make_row(self, session_id: str, depth: int = 0) -> widget.DisplayRow:
        state = widget.SessionState(
            server_url="http://127.0.0.1:28894",
            session_id=session_id,
            title=f"Session {session_id}",
            directory=r"F:\Projects\Alpha",
            active=True,
            run_started=time.time(),
        )
        return widget.DisplayRow(state, depth)

    @staticmethod
    def run_with_timeout(
        target: Callable[..., Any], *args: Any
    ) -> tuple[bool, list[Any]]:
        outcome: list[Any] = []

        def run() -> None:
            try:
                outcome.append(target(*args))
            except BaseException as error:  # surfaced by the caller's assertion
                outcome.append(error)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        thread.join(timeout=1)
        return not thread.is_alive(), outcome

    @staticmethod
    def mouse_release() -> QMouseEvent:
        return QMouseEvent(
            QEvent.MouseButtonRelease,
            QPointF(1, 1),
            QPointF(1, 1),
            Qt.LeftButton,
            Qt.LeftButton,
            Qt.NoModifier,
        )

    @staticmethod
    def mouse_press(x: int, y: int) -> QMouseEvent:
        return QMouseEvent(
            QEvent.MouseButtonPress,
            QPointF(x, y),
            QPointF(x, y),
            Qt.LeftButton,
            Qt.LeftButton,
            Qt.NoModifier,
        )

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

    @staticmethod
    def mouse_move(x: int, y: int) -> QMouseEvent:
        return QMouseEvent(
            QEvent.MouseMove,
            QPointF(x, y),
            QPointF(x, y),
            Qt.NoButton,
            Qt.LeftButton,
            Qt.NoModifier,
        )

    @staticmethod
    def mouse_move_without_buttons(x: int, y: int) -> QMouseEvent:
        return QMouseEvent(
            QEvent.MouseMove,
            QPointF(x, y),
            QPointF(x, y),
            Qt.NoButton,
            Qt.NoButton,
            Qt.NoModifier,
        )

    @staticmethod
    def mouse_release_button(button: Qt.MouseButton) -> QMouseEvent:
        return QMouseEvent(
            QEvent.MouseButtonRelease,
            QPointF(1, 1),
            QPointF(1, 1),
            button,
            Qt.NoButton,
            Qt.NoModifier,
        )


class PinTests(QtTestCase):
    class FakeScreen(QObject):
        geometryChanged = Signal(QRect)
        availableGeometryChanged = Signal(QRect)

        def __init__(
            self, geometry: QRect, available_geometry: QRect | None = None
        ) -> None:
            super().__init__()
            self.full_geometry = QRect(geometry)
            self.available_geometry = QRect(
                available_geometry if available_geometry is not None else geometry
            )

        def geometry(self) -> QRect:
            return QRect(self.full_geometry)

        def availableGeometry(self) -> QRect:
            return QRect(self.available_geometry)

    def make_window(self) -> widget.AuroraWindow:
        window = widget.AuroraWindow(autostart=False)
        self.addCleanup(window.close)
        window.setGeometry(700, 300, 390, 206)
        window.positioned = True
        return window

    def test_pin_button_is_local_control_and_starts_unpinned(self):
        window = self.make_window()

        self.assertFalse(window.pinned)
        self.assertIn(window.pin_button, window.button_targets)
        self.assertNotIn(window.pin_button, window.drag_targets)

    def test_pin_click_snaps_to_nearest_anchor(self):
        window = self.make_window()
        screen = self.FakeScreen(QRect(0, 0, 1920, 1080))

        with (
            mock.patch.object(widget.QGuiApplication, "screens", return_value=[screen]),
            mock.patch.object(window, "move") as move,
        ):
            window.toggle_pin()

        self.assertTrue(window.pinned)
        self.assertEqual(move.call_count, 1)
        self.assertEqual(move.call_args.args, (QPoint(765, 0),))

    def test_second_pin_click_unpins_without_moving(self):
        window = self.make_window()
        screen = self.FakeScreen(QRect(0, 0, 1920, 1080))

        with (
            mock.patch.object(widget.QGuiApplication, "screens", return_value=[screen]),
            mock.patch.object(window, "move") as move,
        ):
            window.toggle_pin()
            move.reset_mock()
            window.toggle_pin()

        self.assertFalse(window.pinned)
        move.assert_not_called()

    def test_pin_button_release_does_not_focus_or_start_drag(self):
        window = self.make_window()
        screen = self.FakeScreen(QRect(0, 0, 1920, 1080))

        with (
            mock.patch.object(widget.QGuiApplication, "screens", return_value=[screen]),
            mock.patch.object(window, "focus_session") as focus,
        ):
            window.eventFilter(window.pin_button, self.mouse_release())

        self.assertTrue(window.pinned)
        self.assertFalse(window.drag.active)
        focus.assert_not_called()

    def test_active_drag_blocks_geometry_resnap(self):
        window = self.make_window()
        window.pinned = True
        window.drag.active = True

        with mock.patch.object(window, "_snap_to_nearest_anchor") as snap:
            window._resnap_pinned_window()

        snap.assert_not_called()

    def test_pinned_window_resnaps_when_screen_geometry_changes(self):
        window = self.make_window()
        screen = self.FakeScreen(QRect(0, 0, 1920, 1080))
        window.pinned = True
        window._pinned_screen = screen

        with (
            mock.patch.object(widget.QGuiApplication, "screens", return_value=[screen]),
            mock.patch.object(window, "_snap_to_nearest_anchor") as snap,
        ):
            window._resnap_pinned_window()

        snap.assert_called_once_with()

    def test_screen_removal_falls_back_to_screen_containing_center(self):
        window = self.make_window()
        old_screen = self.FakeScreen(QRect(0, 0, 800, 600))
        new_screen = self.FakeScreen(QRect(800, 0, 1120, 1080))
        window.pinned = True
        window._pinned_screen = old_screen
        window.setGeometry(900, 300, 390, 206)

        with (
            mock.patch.object(
                widget.QGuiApplication, "screens", return_value=[new_screen]
            ),
            mock.patch.object(window, "move") as move,
        ):
            window._on_screen_removed(old_screen)

        self.assertIs(window._pinned_screen, new_screen)
        move.assert_called_once()

    def test_geometry_signal_resnaps_pinned_window(self):
        window = self.make_window()
        screen = self.FakeScreen(QRect(0, 0, 1920, 1080))
        window.pinned = True
        window._pinned_screen = screen
        window._connect_screen_geometry_signal(screen)

        with (
            mock.patch.object(widget.QGuiApplication, "screens", return_value=[screen]),
            mock.patch.object(window, "move") as move,
        ):
            screen.available_geometry = QRect(0, 0, 1600, 900)
            screen.availableGeometryChanged.emit(screen.available_geometry)

        move.assert_called_once()

    def test_both_screen_geometry_signals_resnap_pinned_window(self):
        window = self.make_window()
        screen = self.FakeScreen(QRect(0, 0, 1920, 1080))
        window.pinned = True
        window._pinned_screen = screen
        window._connect_screen_geometry_signal(screen)

        with (
            mock.patch.object(widget.QGuiApplication, "screens", return_value=[screen]),
            mock.patch.object(window, "move") as move,
        ):
            screen.geometryChanged.emit(screen.geometry())
            self.assertEqual(move.call_count, 1)
            screen.availableGeometryChanged.emit(screen.available_geometry)

        self.assertEqual(move.call_count, 2)

    def test_removed_screen_uses_primary_fallback(self):
        window = self.make_window()
        old_screen = self.FakeScreen(QRect(0, 0, 800, 600))
        primary = self.FakeScreen(QRect(1600, 0, 800, 900))
        window.pinned = True
        window._pinned_screen = old_screen
        window.setGeometry(900, 300, 390, 206)

        with (
            mock.patch.object(
                widget.QGuiApplication, "screens", return_value=[primary]
            ),
            mock.patch.object(
                widget.QGuiApplication, "primaryScreen", return_value=primary
            ),
            mock.patch.object(window, "move") as move,
        ):
            window._on_screen_removed(old_screen)

        self.assertIs(window._pinned_screen, primary)
        move.assert_called_once()

    def test_readding_same_screen_does_not_duplicate_geometry_callback(self):
        window = self.make_window()
        screen = self.FakeScreen(QRect(0, 0, 1920, 1080))

        with mock.patch.object(
            widget.QGuiApplication, "screens", return_value=[screen]
        ):
            window._on_screen_added(screen)
            window._on_screen_added(screen)

            with mock.patch.object(window, "_resnap_pinned_window") as resnap:
                screen.availableGeometryChanged.emit(screen.available_geometry)

        resnap.assert_called_once_with()

    def test_readding_screen_does_not_duplicate_either_geometry_callback(self):
        window = self.make_window()
        screen = self.FakeScreen(QRect(0, 0, 1920, 1080))

        with mock.patch.object(
            widget.QGuiApplication, "screens", return_value=[screen]
        ):
            window._on_screen_added(screen)
            window._on_screen_added(screen)

            with mock.patch.object(window, "_resnap_pinned_window") as resnap:
                screen.geometryChanged.emit(screen.geometry())
                screen.availableGeometryChanged.emit(screen.available_geometry)

        self.assertEqual(resnap.call_count, 2)

    def test_close_disconnects_screen_callbacks_and_stale_emit_is_safe(self):
        window = self.make_window()
        screen = self.FakeScreen(QRect(0, 0, 1920, 1080))
        window._connect_screen_geometry_signal(screen)
        window.close()

        with mock.patch.object(window, "move") as move:
            screen.availableGeometryChanged.emit(screen.available_geometry)

        move.assert_not_called()

    def test_close_disconnects_both_geometry_signals(self):
        window = self.make_window()
        screen = self.FakeScreen(QRect(0, 0, 1920, 1080))
        window._connect_screen_geometry_signal(screen)
        window.close()

        with mock.patch.object(window, "move") as move:
            screen.geometryChanged.emit(screen.geometry())
            screen.availableGeometryChanged.emit(screen.available_geometry)

        move.assert_not_called()

    def test_pinned_resize_cap_uses_secondary_screen_available_geometry(self):
        window = self.make_window()
        screen = self.FakeScreen(
            QRect(1000, 0, 1000, 1000),
            QRect(1000, 0, 1000, 300),
        )
        window.pinned = True
        window._pinned_screen = screen
        key = ("server", "session")
        window.cards[key] = mock.Mock(height=lambda: 1000)
        window.card_order = (key,)

        with mock.patch.object(
            widget, "get_work_area", return_value=(0, 0, 1920, 2000)
        ), mock.patch.object(
            widget.QGuiApplication, "screens", return_value=[screen]
        ), mock.patch.object(window, "resize") as resize:
            window._resize_for_cards()

        self.assertEqual(resize.call_args.args, (window.WIDTH, 284))

    def test_monitor_selection_uses_full_geometry_beyond_available_area(self):
        window = self.make_window()
        screen = self.FakeScreen(
            QRect(0, 0, 1000, 1000),
            QRect(0, 0, 1000, 800),
        )
        other = self.FakeScreen(QRect(1000, 0, 1000, 1000))

        with (
            mock.patch.object(
                widget.QGuiApplication, "screens", return_value=[other, screen]
            ),
            mock.patch.object(
                window, "frameGeometry", return_value=QRect(100, 850, 390, 100)
            ),
        ):
            self.assertIs(window._screen_for_window_center(), screen)

    def test_boundary_prefers_connected_pinned_screen(self):
        window = self.make_window()
        left = self.FakeScreen(
            QRect(0, 0, 1000, 1000),
            QRect(0, 0, 1000, 800),
        )
        right = self.FakeScreen(QRect(1000, 0, 1000, 1000))
        window._pinned_screen = left

        with (
            mock.patch.object(
                widget.QGuiApplication, "screens", return_value=[left, right]
            ),
            mock.patch.object(
                window, "frameGeometry", return_value=QRect(806, 800, 390, 206)
            ),
        ):
            self.assertIs(window._screen_for_window_center(), left)

    def test_disconnected_pinned_screen_uses_deterministic_connected_fallback(self):
        window = self.make_window()
        disconnected = self.FakeScreen(QRect(0, 0, 1000, 1000))
        connected = self.FakeScreen(QRect(1000, 0, 1000, 1000))
        window._pinned_screen = disconnected
        window.setGeometry(1200, 300, 390, 206)

        with mock.patch.object(
            widget.QGuiApplication, "screens", return_value=[connected]
        ):
            self.assertIs(window._screen_for_window_center(), connected)


class SvgAssetTests(QtTestCase):
    def test_every_expected_icon_is_valid_current_color_24px_svg(self) -> None:
        for name in EXPECTED_ICONS:
            with self.subTest(icon=name):
                path = ICONS / f"{name}.svg"
                self.assertTrue(path.exists(), f"missing {path}")
                text = path.read_text(encoding="utf-8")
                root = ElementTree.fromstring(text)
                self.assertEqual(root.tag.rsplit("}", 1)[-1], "svg")
                self.assertEqual(root.attrib.get("viewBox"), "0 0 24 24")
                self.assertIn("currentColor", text)
                self.assertIn('stroke-width="1.75"', text)
                self.assertFalse(
                    any(ord(char) >= 0x1F000 for char in text),
                    f"{name}.svg contains an emoji",
                )
                renderer = QSvgRenderer(
                    QByteArray(text.replace("currentColor", "#8B7CF6").encode("utf-8"))
                )
                self.assertTrue(renderer.isValid(), f"{name}.svg failed to render")
                self.assertEqual(renderer.defaultSize(), QSize(24, 24))

    def test_svg_icon_uses_requested_color_and_size(self) -> None:
        icon = widget.SvgIcon("check", color="#4FD1C5", size=24)
        self.assertTrue(icon.renderer.isValid())
        self.assertEqual(icon.sizeHint(), QSize(24, 24))
        self.assertIn("#4FD1C5", icon.svg_text())
        self.assertNotIn("currentColor", icon.svg_text())

    def test_svg_icon_can_paint_into_an_image(self) -> None:
        icon = widget.SvgIcon("terminal", color="#ECECF1", size=24)
        image = QImage(24, 24, QImage.Format_ARGB32)
        image.fill(0)
        icon.render_into(image)
        self.assertTrue(
            any(image.pixel(x, y) != 0 for x in range(24) for y in range(24))
        )


class StatusVisualTests(QtTestCase):
    def test_status_visual_maps_state_to_icon_glyph_and_animation(self) -> None:
        busy = widget.indicator_visual("busy")
        self.assertTrue(busy.animated)
        self.assertEqual(busy.icon, "")
        self.assertEqual(widget.indicator_visual("idle").icon, "check")
        self.assertEqual(widget.indicator_visual("permission").icon, "triangle-alert")
        self.assertEqual(widget.indicator_visual("retry").icon, "triangle-alert")
        self.assertEqual(widget.indicator_visual("error").icon, "x")

    def test_legacy_symbols_remain_available_for_compatibility(self) -> None:
        self.assertEqual(widget.indicator_visual("idle").symbol, "✓")
        self.assertEqual(widget.indicator_visual("permission").symbol, "!")
        self.assertEqual(widget.indicator_visual("error").symbol, "×")


class StatusRingTests(QtTestCase):
    def test_ring_is_28px_and_uses_required_animation_timings(self) -> None:
        ring = widget.StatusRing(size=28)
        self.assertEqual(ring.sizeHint(), QSize(28, 28))
        self.assertEqual(ring.orbit.duration(), 1100)
        self.assertEqual(ring.pulse.duration(), 1800)
        self.assertEqual(ring.orbit.easingCurve().type(), QEasingCurve.Linear)
        self.assertEqual(ring.pulse.easingCurve().type(), QEasingCurve.InOutSine)
        self.assertEqual(ring.orbit.loopCount(), -1)
        self.assertEqual(ring.pulse.loopCount(), -1)

    def test_status_change_starts_and_stops_only_busy_animation(self) -> None:
        ring = widget.StatusRing()
        ring.set_status("busy")
        self.assertEqual(ring.status, "busy")
        self.assertEqual(ring.orbit.state(), widget.QVariantAnimation.Running)
        ring.set_status("permission")
        self.assertEqual(ring.status, "permission")
        self.assertNotEqual(ring.orbit.state(), widget.QVariantAnimation.Running)

    def test_question_status_shows_question_mark_glyph(self) -> None:
        ring = widget.StatusRing()
        ring.set_status("question")
        self.assertIn("question-mark", ring.glyphs)
        self.assertFalse(ring.glyphs["question-mark"].isHidden())
        for name, glyph in ring.glyphs.items():
            if name != "question-mark":
                self.assertTrue(glyph.isHidden())

    def test_ring_animations_are_independent(self) -> None:
        first = widget.StatusRing()
        second = widget.StatusRing()
        first.set_status("busy")
        second.set_status("busy")
        first.orbit.setCurrentTime(275)
        self.assertNotEqual(first.angle, second.angle)


class SessionCardTests(QtTestCase):
    def test_card_is_52px_and_reuses_its_status_ring(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        row = self.make_row("ses_a")
        card = widget.SessionCard(window, row)
        self.assertEqual(card.sizeHint().height(), 52)
        self.assertIsInstance(card.indicator, widget.StatusRing)
        self.assertEqual(card.indicator.sizeHint(), QSize(28, 28))
        original = (card.name_label, card.detail_label, card.timer_label, card.indicator)
        card.update(row, time.time(), 0)
        self.assertEqual(
            (card.name_label, card.detail_label, card.timer_label, card.indicator),
            original,
        )
        window.close()

    def test_animation_frame_does_not_update_session_cards(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        row = self.make_row("ses_busy")
        card = widget.SessionCard(window, row)
        card.indicator.set_status("busy")
        with mock.patch.object(card, "update", wraps=card.update) as update:
            card.indicator.orbit.setCurrentTime(275)
            self.app.processEvents()
            self.assertEqual(update.call_count, 0)
        window.close()

    def test_card_height_expands_by_dropdown_row_height(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        card = widget.SessionCard(window, self.make_row("ses_root"))
        window.expanded_keys.add(card.key)
        child = widget.DisplayRow(
            widget.SessionState("http://127.0.0.1:28894", "ses_child"), 1
        )

        card.update_children([child])

        self.assertEqual(
            card.height(), widget.CARD_HEIGHT + widget.DROPDOWN_ROW_HEIGHT
        )
        card.setFixedHeight(widget.CARD_HEIGHT)
        self.assertEqual(
            card.sizeHint().height(),
            widget.CARD_HEIGHT + widget.DROPDOWN_ROW_HEIGHT,
        )
        window.close()

    def test_chevron_does_not_trigger_navigation(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        server = "http://127.0.0.1:1"
        window.store.bootstrap(
            server,
            [
                {"id": "ses_root", "title": "Root", "location": {"directory": "C:/p"}},
                {"id": "ses_child", "parentID": "ses_root", "title": "Child"},
            ],
            {"ses_child"},
            {},
            {},
        )
        row = widget.DisplayRow(window.store.get(server, "ses_root"), 0)
        card = widget.SessionCard(window, row)
        card.update_children(window.dropdown_rows(row.state))
        self.assertIn(card.chevron, window.button_targets)

        with mock.patch.object(window, "focus_session") as focus:
            window.eventFilter(card.chevron, self.mouse_press(1, 1))
            window.eventFilter(card.chevron, self.mouse_release())
            focus.assert_not_called()
        self.assertIn(card.key, window.expanded_keys)

        with mock.patch.object(window, "focus_session") as focus:
            window.eventFilter(card.chevron, self.mouse_press(1, 1))
            window.eventFilter(card.chevron, self.mouse_release())
            focus.assert_not_called()
        self.assertNotIn(card.key, window.expanded_keys)
        self.assertEqual(card.height(), widget.CARD_HEIGHT)
        window.close()

    def test_card_body_click_passes_own_tui_id_and_pid(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        window.tui_roots = [
            widget.TuiRegistration("tui_b", 20, r"F:\Projects\Alpha", "ses_root"),
            widget.TuiRegistration("tui_a", 10, r"F:\Projects\Alpha", "ses_root"),
        ]
        row = self.make_row("ses_root")
        card = widget.SessionCard(window, row)

        with mock.patch.object(window, "focus_session") as focus:
            window.eventFilter(card.name_label, self.mouse_press(1, 1))
            window.eventFilter(card.name_label, self.mouse_release())
            focus.assert_called_once_with(
                row.state, tui_id="tui_a", tui_pid=10
            )

        window.close()

    def test_card_click_uses_registration_of_its_own_server(self) -> None:
        server = "http://127.0.0.1:28894"
        other_server = "http://127.0.0.1:28895"
        window = widget.AuroraWindow(autostart=False)
        window.tui_roots = [
            widget.TuiRegistration(
                "tui_other", 9, r"F:\Projects\Alpha", "ses_shared", other_server
            ),
            widget.TuiRegistration(
                "tui_own", 42, r"F:\Projects\Alpha", "ses_shared", server
            ),
        ]
        state = widget.SessionState(
            server_url=server,
            session_id="ses_shared",
            title="Shared",
            directory=r"F:\Projects\Alpha",
        )
        card = widget.SessionCard(window, widget.DisplayRow(state, 0))

        with mock.patch.object(window, "focus_session") as focus:
            window.eventFilter(card.name_label, self.mouse_press(1, 1))
            window.eventFilter(card.name_label, self.mouse_release())
            focus.assert_called_once_with(state, tui_id="tui_own", tui_pid=42)

        window.close()

    def test_child_row_click_targets_child_session(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        window.tui_roots = [
            widget.TuiRegistration("tui_child", 10, r"F:\Projects\Alpha", "ses_child"),
            widget.TuiRegistration("tui_parent", 42, r"F:\Projects\Alpha", "ses_root"),
        ]
        card = widget.SessionCard(window, self.make_row("ses_root"))
        child = self.make_row("ses_child", depth=1)
        child.state.parent_id = "ses_root"
        window.expanded_keys.add(card.key)

        card.update_children([child])

        child_widget = card.child_widgets[0]
        child_target = window.drag_targets[child_widget]
        self.assertEqual(child_target.row.session_id, "ses_child")
        self.assertEqual(
            child_target.key, ("http://127.0.0.1:28894", "ses_child")
        )
        with mock.patch.object(window, "focus_session") as focus:
            window.eventFilter(child_widget, self.mouse_press(1, 1))
            window.eventFilter(child_widget, self.mouse_release())
            focus.assert_called_once_with(
                child.state, tui_id="tui_parent", tui_pid=42
            )
        window.eventFilter(child_widget, QEvent(QEvent.HoverEnter))
        self.assertEqual(window.hover_key, card.key)
        window.close()

    def test_tui_count_suffix_appears_only_for_multiple_registrations(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        row = self.make_row("ses_root")
        window.tui_roots = [
            widget.TuiRegistration("tui_a", 10, r"F:\Projects\Alpha", "ses_root")
        ]
        card = widget.SessionCard(window, row)
        self.assertNotIn("TUI", card.detail_label.text())

        window.tui_roots.append(
            widget.TuiRegistration("tui_b", 11, r"F:\Projects\Alpha", "ses_root")
        )
        card.update(row, time.time(), 0)

        detail = card.detail_label.text()
        self.assertIn("· 2 TUI", detail)
        self.assertNotIn("tui_a", detail)
        self.assertNotIn("tui_b", detail)
        self.assertNotIn("Alpha", detail)
        self.assertEqual(card.height(), widget.CARD_HEIGHT)

        window.tui_roots.append(
            widget.TuiRegistration(
                "tui_other",
                9,
                r"F:\Projects\Alpha",
                "ses_root",
                "http://127.0.0.1:28895",
            )
        )
        card.update(row, time.time(), 0)
        self.assertNotIn("3 TUI", card.detail_label.text())
        window.close()

    def test_two_tabs_in_one_tui_render_two_distinct_cards(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        server = "http://127.0.0.1:28894"
        window.tui_roots = [
            widget.TuiRegistration(
                "tui_a",
                10,
                "C:/p",
                "ses_one",
                server,
                open_session_ids=("ses_one", "ses_two"),
            )
        ]
        window.store.ensure_tui_roots(window.tui_roots)

        window._render()

        self.assertEqual(
            set(window.cards),
            {(server, "ses_one"), (server, "ses_two")},
        )
        window.close()

    def test_open_child_tab_does_not_promote_closed_parent_to_card(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        server = "http://127.0.0.1:28894"
        window.store.bootstrap(
            server,
            [
                {"id": "ses_parent", "title": "Parent"},
                {
                    "id": "ses_child",
                    "parentID": "ses_parent",
                    "title": "Child",
                },
            ],
            set(),
            {},
            {},
        )
        window.tui_roots = [
            widget.TuiRegistration(
                "tui_a",
                10,
                "C:/p",
                "ses_child",
                server,
                open_session_ids=("ses_child",),
            )
        ]

        window._render()

        self.assertEqual(set(window.cards), {(server, "ses_child")})
        window.close()

    def test_shared_tab_has_one_card_and_two_owner_count(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        server = "http://127.0.0.1:28894"
        window.tui_roots = [
            widget.TuiRegistration(
                "tui_a",
                10,
                "C:/p",
                "ses_shared",
                server,
                open_session_ids=("ses_shared",),
            ),
            widget.TuiRegistration(
                "tui_b",
                11,
                "C:/p",
                "ses_other",
                server,
                open_session_ids=("ses_shared", "ses_other"),
            ),
        ]
        window.store.ensure_tui_roots(window.tui_roots)

        window._render()

        shared = window.cards[(server, "ses_shared")]
        self.assertIn("· 2 TUI", shared.detail_label.text())
        self.assertEqual(
            [key for key in window.cards if key == (server, "ses_shared")],
            [(server, "ses_shared")],
        )
        window.close()

    def test_closed_busy_card_is_reused_until_idle_then_removed(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        server = "http://127.0.0.1:28894"
        opened = widget.TuiRegistration(
            "tui_a",
            10,
            "C:/p",
            "ses_busy",
            server,
            open_session_ids=("ses_busy",),
        )
        window.tui_roots = [opened]
        window.store.bootstrap(
            server,
            [{"id": "ses_busy", "title": "Busy"}],
            {"ses_busy"},
            {},
            {},
        )
        window._render()
        card = window.cards[(server, "ses_busy")]

        window.tui_roots = []
        window._render()
        self.assertIs(window.cards[(server, "ses_busy")], card)

        window.store.apply_event(
            server,
            {
                "type": "session.status",
                "data": {"sessionID": "ses_busy", "status": "idle"},
            },
        )
        window._render()
        self.assertNotIn((server, "ses_busy"), window.cards)
        window.close()

    def test_card_click_selects_open_tab_owner_preferring_current_target(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        server = "http://127.0.0.1:28894"
        window.tui_roots = [
            widget.TuiRegistration(
                "tui_other",
                20,
                "C:/p",
                "ses_other",
                server,
                open_session_ids=("ses_target", "ses_other"),
            ),
            widget.TuiRegistration(
                "tui_current",
                30,
                "C:/p",
                "ses_target",
                server,
                open_session_ids=("ses_target",),
            ),
        ]
        state = widget.SessionState(server, "ses_target", title="Target")
        card = widget.SessionCard(window, widget.DisplayRow(state, 0))

        with mock.patch.object(window, "focus_session") as focus:
            window.eventFilter(card.name_label, self.mouse_press(1, 1))
            window.eventFilter(card.name_label, self.mouse_release())

        focus.assert_called_once_with(
            state,
            tui_id="tui_current",
            tui_pid=30,
        )
        window.close()

    def test_question_parent_card_shows_wait_text_and_question_timer(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        server = "http://127.0.0.1:28894"
        now = time.time()
        state = widget.SessionState(
            server_url=server,
            session_id="ses_question",
            title="Worker",
            directory="C:/p",
            pending_questions={"form_1"},
            question_started=now - 5,
        )
        row = widget.DisplayRow(state, 0)
        card = widget.SessionCard(window, row)

        card.update(row, now, 0)

        self.assertEqual(card.detail_label.text(), "ожидает ответа")
        self.assertEqual(card.timer_label.text(), widget.format_duration(5))

        window.tui_roots = [
            widget.TuiRegistration("tui_a", 10, "C:/p", "ses_question", server),
            widget.TuiRegistration("tui_b", 11, "C:/p", "ses_question", server),
        ]
        card.update(row, now, 0)
        self.assertEqual(card.detail_label.text(), "ожидает ответа · 2 TUI")
        window.close()

    def test_question_child_keeps_title_icon_and_timer(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        server = "http://127.0.0.1:28894"
        now = time.time()
        child = widget.DisplayRow(
            widget.SessionState(
                server_url=server,
                session_id="ses_child",
                title="Worker",
                parent_id="ses_root",
                pending_questions={"form_1"},
                question_started=now - 7,
            ),
            1,
        )
        card = widget.SessionCard(window, self.make_row("ses_root"))
        window.expanded_keys.add(card.key)

        card.update_children([child])

        self.assertEqual(card.child_timer_labels[0].text(), widget.format_duration(7))
        self.assertIn("Worker", card.child_widgets[0].findChildren(QLabel)[0].text())
        window.close()

    def test_update_children_reuses_widgets_when_signature_unchanged(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        card = widget.SessionCard(window, self.make_row("ses_root"))
        window.expanded_keys.add(card.key)
        child = self.make_row("ses_child", depth=1)

        card.update_children([child])
        widgets = tuple(card.child_widgets)
        target = window.drag_targets[widgets[0]]
        card.update_children([child])

        self.assertEqual(tuple(card.child_widgets), widgets)
        self.assertIs(window.drag_targets[widgets[0]], target)
        window.close()

    def test_toggle_keeps_transient_message_height(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        server = "http://127.0.0.1:1"
        window.store.bootstrap(
            server,
            [
                {"id": "ses_root", "title": "Root", "location": {"directory": "C:/p"}},
                {"id": "ses_child", "parentID": "ses_root", "title": "Child"},
            ],
            {"ses_child"},
            {},
            {},
        )
        window.tui_roots = [widget.TuiRegistration("t1", 10, "C:/p", "ses_root")]
        row = widget.DisplayRow(window.store.get(server, "ses_root"), 0)
        card = widget.SessionCard(window, row)
        window.cards[card.key] = card
        window.card_order = (card.key,)
        card.update_children(window.dropdown_rows(row.state))
        with mock.patch.object(
            widget.QTimer, "singleShot", side_effect=lambda _ms, _callback: None
        ):
            window._show_transient("Checking…")
        window._resize_for_cards()
        before = window.height()

        window.eventFilter(card.chevron, self.mouse_press(1, 1))
        window.eventFilter(card.chevron, self.mouse_release())

        # A transient message lives in the header while cards exist; it must not
        # add a status row or move the bottom-anchored window.
        self.assertEqual(
            window.height(), before + widget.DROPDOWN_ROW_HEIGHT
        )
        self.assertEqual(window.title_label.text(), "Checking…")
        window.close()

    def test_destroy_removes_child_targets(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        card = widget.SessionCard(window, self.make_row("ses_root"))
        window.expanded_keys.add(card.key)
        card.update_children([self.make_row("ses_child", depth=1)])
        child_widget = card.child_widgets[0]
        chevron = card.chevron
        self.assertIn(child_widget, window.drag_targets)

        card.destroy()

        self.assertNotIn(child_widget, window.drag_targets)
        self.assertNotIn(chevron, window.button_targets)
        window.close()


class CardClickStabilityTests(QtTestCase):
    """Card clicks navigate; only header targets own window dragging."""

    def _leave_with_cursor_over(
        self, window: widget.AuroraWindow, source: QWidget, target: QWidget | None
    ) -> None:
        with (
            mock.patch.object(QCursor, "pos", return_value=QPoint(1, 1)),
            mock.patch.object(
                widget.QApplication, "widgetAt", return_value=target
            ),
        ):
            window.eventFilter(source, QEvent(QEvent.Leave))

    def test_active_header_gesture_preserves_position_during_resize(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        self.addCleanup(window.close)
        window.setGeometry(100, 300, window.WIDTH, 200)
        window.positioned = True

        with (
            mock.patch.object(
                widget, "get_work_area", return_value=(0, 0, 1920, 1000)
            ),
            mock.patch.object(window, "move") as move,
        ):
            window.eventFilter(window.header, self.mouse_press(100, 100))
            self.assertTrue(window.drag.active)
            self.assertFalse(window.drag.dragged)

            window._resize_for_cards()

        self.assertEqual(window.y(), 300)
        move.assert_not_called()

    def test_released_native_drag_preserves_manual_position_on_resize(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        self.addCleanup(window.close)
        window.setGeometry(100, 100, window.WIDTH, 200)
        window.positioned = True

        with mock.patch.object(
            widget, "get_work_area", return_value=(0, 0, 1920, 1000)
        ):
            window.eventFilter(window.header, self.mouse_press(100, 100))
            window.eventFilter(window.header, self.mouse_move(100, 300))
            self.assertTrue(window.drag.dragged)
            window.eventFilter(window.header, self.mouse_release())
            self.assertFalse(window.drag.active)
            self.assertFalse(window.drag.dragged)

            window._resize_for_cards()

        self.assertEqual(window.y(), 300)
        self.assertTrue(window.user_positioned)

    def test_press_without_drag_does_not_mark_manual_position(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        self.addCleanup(window.close)
        window.positioned = True

        window.eventFilter(window.header, self.mouse_press(100, 100))
        window.eventFilter(window.header, self.mouse_release())

        self.assertFalse(window.user_positioned)

    def test_title_leave_to_logo_preserves_drag_during_resize(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        self.addCleanup(window.close)
        window.setGeometry(100, 300, window.WIDTH, 200)
        window.positioned = True

        with (
            mock.patch.object(QCursor, "pos", return_value=QPoint(1, 1)),
            mock.patch.object(
                widget.QApplication, "widgetAt", return_value=window.logo_icon
            ),
            mock.patch.object(
                widget, "get_work_area", return_value=(0, 0, 1920, 1000)
            ),
            mock.patch.object(window, "move") as move,
        ):
            window.eventFilter(window.title_label, self.mouse_press(100, 100))
            window.eventFilter(window.title_label, QEvent(QEvent.Leave))
            self.assertTrue(window.drag.active)
            window._resize_for_cards()

        self.assertEqual(window.y(), 300)
        move.assert_not_called()

    def test_logo_leave_to_blank_header_preserves_drag(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        self.addCleanup(window.close)
        nested_blank = QWidget(window.header)
        nested_blank.setObjectName("nested_blank_header_child")

        with mock.patch.object(
            widget.QApplication, "widgetAt", return_value=nested_blank
        ):
            window.eventFilter(window.logo_icon, self.mouse_press(100, 100))
            window.eventFilter(window.logo_icon, QEvent(QEvent.Leave))

        self.assertTrue(window.drag.active)

    def test_nested_header_child_is_allowed_drag_surface(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        self.addCleanup(window.close)
        nested_title_child = QWidget(window.title_label)
        nested_title_child.setObjectName("nested_title_drag_child")

        with (
            mock.patch.object(QCursor, "pos", return_value=QPoint(1, 1)),
            mock.patch.object(
                widget.QApplication, "widgetAt", return_value=nested_title_child
            ),
        ):
            self.assertTrue(window._cursor_over_drag_surface())
            window.eventFilter(window.title_label, self.mouse_press(100, 100))
            window.eventFilter(window.title_label, QEvent(QEvent.Leave))

        self.assertTrue(window.drag.active)

    def test_header_child_leave_to_button_cancels_drag(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        self.addCleanup(window.close)

        for source in (window.logo_icon, window.title_label):
            with self.subTest(source=source):
                window.eventFilter(source, self.mouse_press(100, 100))
                self._leave_with_cursor_over(window, source, window.mute_button)
                self.assertFalse(window.drag.active)

    def test_nested_button_icon_leave_cancels_drag(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        self.addCleanup(window.close)
        self.assertIs(window.mute_icon.parentWidget(), window.mute_button)

        window.eventFilter(window.header, self.mouse_press(100, 100))
        self._leave_with_cursor_over(window, window.header, window.mute_icon)

        self.assertFalse(window.drag.active)

    def test_nested_card_label_leave_cancels_drag(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        self.addCleanup(window.close)
        card = widget.SessionCard(window, self.make_row("ses_nested"))
        self.assertIs(card.name_label.parentWidget(), card.text_frame)
        self.assertTrue(card.isAncestorOf(card.name_label))

        window.eventFilter(window.header, self.mouse_press(100, 100))
        self._leave_with_cursor_over(window, window.header, card.name_label)

        self.assertFalse(window.drag.active)

    def test_leave_to_button_card_or_outside_cancels_drag(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        self.addCleanup(window.close)
        card = widget.SessionCard(window, self.make_row("ses_root"))

        for target in (window.close_button, card, None):
            with self.subTest(target=target):
                window.eventFilter(window.header, self.mouse_press(100, 100))
                self._leave_with_cursor_over(window, window.header, target)
                self.assertFalse(window.drag.active)

    def test_header_double_click_cancels_stale_drag_origin(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        self.addCleanup(window.close)

        with (
            mock.patch.object(window, "move") as move,
            mock.patch.object(window, "focus_session") as focus,
        ):
            for name, target in (
                ("header", window.header),
                ("logo", window.logo_icon),
                ("title", window.title_label),
            ):
                with self.subTest(target=name):
                    move.reset_mock()
                    window.eventFilter(target, self.mouse_press(100, 100))
                    window.eventFilter(target, self.mouse_move(103, 102))
                    window.eventFilter(
                        target, self.mouse_double_click(102, 102)
                    )
                    window.eventFilter(target, self.mouse_move(105, 103))

                    self.assertFalse(window.drag.active)
                    move.assert_not_called()
            focus.assert_not_called()

    def test_header_drag_release_over_card_cancels_drag(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        self.addCleanup(window.close)
        card = widget.SessionCard(window, self.make_row("ses_root"))

        with (
            mock.patch.object(window, "move") as move,
            mock.patch.object(window, "focus_session") as focus,
        ):
            window.eventFilter(window.header, self.mouse_press(100, 100))
            window.eventFilter(card.name_label, self.mouse_release())
            window.eventFilter(window.header, self.mouse_move(130, 120))

        self.assertFalse(window.drag.active)
        move.assert_not_called()
        focus.assert_not_called()

    def test_header_drag_leave_over_card_cancels_drag(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        self.addCleanup(window.close)
        card = widget.SessionCard(window, self.make_row("ses_root"))

        with mock.patch.object(window, "move") as move:
            window.eventFilter(window.header, self.mouse_press(100, 100))
            window.eventFilter(card.name_label, QEvent(QEvent.Leave))
            window.eventFilter(window.header, self.mouse_move(130, 120))

        self.assertFalse(window.drag.active)
        move.assert_not_called()

    def test_header_drag_buttonless_move_over_card_cancels_drag(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        self.addCleanup(window.close)
        card = widget.SessionCard(window, self.make_row("ses_root"))

        with mock.patch.object(window, "move") as move:
            window.eventFilter(window.header, self.mouse_press(100, 100))
            window.eventFilter(
                card.name_label, self.mouse_move_without_buttons(102, 102)
            )
            window.eventFilter(window.header, self.mouse_move(130, 120))

        self.assertFalse(window.drag.active)
        move.assert_not_called()

    def test_every_card_target_click_focuses_without_moving_the_window(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        row = self.make_row("ses_root")
        card = widget.SessionCard(window, row)
        child = self.make_row("ses_child", depth=1)
        child.state.parent_id = "ses_root"
        window.expanded_keys.add(card.key)
        card.update_children([child])
        targets = list(card.targets) + [card.child_widgets[0]]

        with (
            mock.patch.object(window, "move") as move,
            mock.patch.object(window, "focus_session") as focus,
            mock.patch.object(
                window.drag, "press", wraps=window.drag.press
            ) as tracker_press,
            mock.patch.object(
                window.drag, "move", wraps=window.drag.move
            ) as tracker_move,
        ):
            for target in targets:
                window.eventFilter(target, self.mouse_press(100, 100))
                window.eventFilter(target, self.mouse_move(145, 130))
                window.eventFilter(target, self.mouse_release())

            move.assert_not_called()
            tracker_press.assert_not_called()
            tracker_move.assert_not_called()
            self.assertEqual(focus.call_count, len(targets))
            focus.assert_any_call(row.state, tui_id="", tui_pid=None)
        self.assertFalse(window.drag.dragged)
        window.close()

    def test_header_drag_release_over_card_never_focuses(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        card = widget.SessionCard(window, self.make_row("ses_root"))

        with mock.patch.object(window, "focus_session") as focus:
            window.eventFilter(window.header, self.mouse_press(100, 100))
            window.eventFilter(window.header, self.mouse_move(130, 120))
            window.eventFilter(card.name_label, self.mouse_release())

        focus.assert_not_called()
        window.close()

    def test_press_card_a_release_card_b_does_not_focus(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        row_a = self.make_row("ses_a")
        row_b = self.make_row("ses_b")
        card_a = widget.SessionCard(window, row_a)
        card_b = widget.SessionCard(window, row_b)

        with mock.patch.object(window, "focus_session") as focus:
            window.eventFilter(card_a.name_label, self.mouse_press(1, 1))
            window.eventFilter(card_b.name_label, self.mouse_release())

        focus.assert_not_called()
        window.close()

    def test_same_child_target_press_release_focuses_once(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        server = "http://127.0.0.1:1"
        window.store.bootstrap(
            server,
            [
                {"id": "ses_root", "title": "Root", "location": {"directory": "C:/p"}},
                {"id": "ses_child", "parentID": "ses_root", "title": "Child"},
            ],
            {"ses_child"},
            {},
            {},
        )
        row = widget.DisplayRow(window.store.get(server, "ses_root"), 0)
        card = widget.SessionCard(window, row)
        window.expanded_keys.add(card.key)
        card.update_children(window.dropdown_rows(row.state))
        child_frame = card.child_widgets[0]
        child_label = child_frame.findChildren(QLabel)[0]

        with mock.patch.object(window, "focus_session") as focus:
            window.eventFilter(child_frame, self.mouse_press(1, 1))
            window.eventFilter(child_label, self.mouse_release())

        focus.assert_called_once()
        window.close()

    def test_right_release_cancels_pending_card_press(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        card = widget.SessionCard(window, self.make_row("ses_root"))

        with mock.patch.object(window, "focus_session") as focus:
            window.eventFilter(card.name_label, self.mouse_press(1, 1))
            window.eventFilter(
                card.name_label, self.mouse_release_button(Qt.RightButton)
            )
            window.eventFilter(card.name_label, self.mouse_release())

        focus.assert_not_called()
        window.close()

    def test_chevron_release_cancels_pending_card_press(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        row = self.make_row("ses_root")
        card = widget.SessionCard(window, row)
        child = self.make_row("ses_child", depth=1)
        child.state.parent_id = "ses_root"
        window.expanded_keys.add(card.key)
        card.update_children([child])

        with mock.patch.object(window, "focus_session") as focus:
            window.eventFilter(card.name_label, self.mouse_press(1, 1))
            window.eventFilter(card.chevron, self.mouse_release())
            window.eventFilter(card.name_label, self.mouse_release())

        focus.assert_not_called()
        window.close()

    def test_leave_cancels_pending_card_press(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        card = widget.SessionCard(window, self.make_row("ses_root"))

        with mock.patch.object(window, "focus_session") as focus:
            window.eventFilter(card.name_label, self.mouse_press(1, 1))
            window.eventFilter(card.name_label, QEvent(QEvent.Leave))
            window.eventFilter(card.name_label, self.mouse_release())

        focus.assert_not_called()
        window.close()

    def test_buttonless_move_cancels_pending_card_press(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        card = widget.SessionCard(window, self.make_row("ses_root"))

        with mock.patch.object(window, "focus_session") as focus:
            window.eventFilter(card.name_label, self.mouse_press(1, 1))
            window.eventFilter(card.name_label, self.mouse_move_without_buttons(2, 2))
            window.eventFilter(card.name_label, self.mouse_release())

        focus.assert_not_called()
        window.close()

    def test_card_click_does_not_consult_a_stale_drag_flag(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        card = widget.SessionCard(window, self.make_row("ses_root"))
        window.drag.dragged = True

        with mock.patch.object(window, "focus_session") as focus:
            window.eventFilter(card.name_label, self.mouse_press(1, 1))
            window.eventFilter(card.name_label, self.mouse_release())

        focus.assert_called_once()
        window.close()

    def test_header_logo_and_title_still_drag_over_threshold(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        origin = (window.x(), window.y())

        with (
            mock.patch.object(window, "move") as move,
            mock.patch.object(window, "focus_session") as focus,
        ):
            for target in (window.header, window.logo_icon, window.title_label):
                move.reset_mock()
                window.eventFilter(target, self.mouse_press(100, 100))
                window.eventFilter(target, self.mouse_move(103, 102))
                move.assert_not_called()
                window.eventFilter(target, self.mouse_move(130, 120))
                move.assert_called_once_with(origin[0] + 30, origin[1] + 20)
                window.eventFilter(target, self.mouse_release())
            focus.assert_not_called()
        window.close()

    def test_transient_message_uses_header_and_keeps_geometry_when_cards_exist(
        self,
    ) -> None:
        window = widget.AuroraWindow(autostart=False)
        server = "http://127.0.0.1:28894"
        window.store.bootstrap(
            server,
            [{"id": "root", "title": "Root", "location": {"directory": "C:/p"}}],
            set(),
            {},
            {},
        )
        window.tui_roots = [
            widget.TuiRegistration("t1", 10, "C:/p", "root", server)
        ]
        with mock.patch.object(
            widget, "get_work_area", return_value=(0, 0, 1920, 1000)
        ):
            window.sync_rows(window.store.visible_rows(window.tui_roots))
            geometry = (window.x(), window.y(), window.width(), window.height())
            callbacks: list[Any] = []
            with mock.patch.object(
                widget.QTimer,
                "singleShot",
                side_effect=lambda _ms, callback: callbacks.append(callback),
            ):
                window._show_transient(widget.NAVIGATION_SUCCESS_MESSAGE)

            self.assertEqual(
                (window.x(), window.y(), window.width(), window.height()), geometry
            )
            self.assertEqual(window.title_label.text(), widget.NAVIGATION_SUCCESS_MESSAGE)
            self.assertTrue(window.status_label.isHidden())

            window._render()
            self.assertEqual(
                (window.x(), window.y(), window.width(), window.height()), geometry
            )
            self.assertEqual(window.title_label.text(), widget.NAVIGATION_SUCCESS_MESSAGE)

            self.assertEqual(len(callbacks), 1)
            callbacks[0]()
            self.assertEqual(window.title_label.text(), "OpenCode")
            self.assertEqual(
                (window.x(), window.y(), window.width(), window.height()), geometry
            )
        window.close()

    def test_no_card_connection_error_still_uses_status_label(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        window.connection_sticky[""] = widget.NO_SERVICE_MESSAGE
        window._refresh_connection_message()
        window.sync_rows([])

        self.assertFalse(window.status_label.isHidden())
        self.assertEqual(window.status_label.text(), widget.NO_SERVICE_MESSAGE)
        self.assertEqual(window.title_label.text(), "OpenCode")

        window._show_transient(widget.NAVIGATION_FAILURE_MESSAGE)
        self.assertFalse(window.status_label.isHidden())
        self.assertEqual(window.status_label.text(), widget.NAVIGATION_FAILURE_MESSAGE)
        window.close()


class ChevronDropdownTests(QtTestCase):
    """The chevron is a real 28px button; dropdown rows stay fully clickable."""

    server = "http://127.0.0.1:1"

    def bootstrap(self, window: widget.AuroraWindow, *, active: bool = True) -> Any:
        window.store.bootstrap(
            self.server,
            [
                {"id": "ses_root", "title": "Root", "location": {"directory": "C:/p"}},
                {"id": "ses_child", "parentID": "ses_root", "title": "Child"},
            ],
            {"ses_child"} if active else set(),
            {},
            {},
        )
        row = widget.DisplayRow(window.store.get(self.server, "ses_root"), 0)
        return row

    def test_chevron_is_28px_button_with_mouse_transparent_svg(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        row = self.bootstrap(window)
        card = widget.SessionCard(window, row)
        card.update_children(window.dropdown_rows(row.state))

        chevron = card.chevron
        self.assertIsInstance(chevron, QFrame)
        self.assertEqual(chevron.size(), QSize(28, 28))
        self.assertIn(chevron, window.button_targets)
        icon = card.chevron_icon
        self.assertIsInstance(icon, widget.SvgIcon)
        self.assertEqual(icon.name, "chevron-down")
        self.assertEqual(icon.size(), QSize(14, 14))
        self.assertTrue(icon.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertEqual(chevron.toolTip(), "Развернуть активных агентов")
        self.assertEqual(
            chevron.accessibleName(), "Развернуть активных агентов"
        )
        window.close()

    def test_toggle_updates_icon_and_accessible_text(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        row = self.bootstrap(window)
        card = widget.SessionCard(window, row)
        card.update_children(window.dropdown_rows(row.state))

        window.eventFilter(card.chevron, self.mouse_press(1, 1))
        window.eventFilter(card.chevron, self.mouse_release())
        self.assertIn(card.key, window.expanded_keys)
        self.assertEqual(card.chevron_icon.name, "chevron-up")
        self.assertEqual(card.chevron.toolTip(), "Свернуть активных агентов")
        self.assertEqual(
            card.chevron.accessibleName(), "Свернуть активных агентов"
        )
        self.assertEqual(len(card.child_widgets), 1)

        window.eventFilter(card.chevron, self.mouse_press(1, 1))
        window.eventFilter(card.chevron, self.mouse_release())
        self.assertNotIn(card.key, window.expanded_keys)
        self.assertEqual(card.chevron_icon.name, "chevron-down")
        self.assertEqual(card.chevron.toolTip(), "Развернуть активных агентов")
        self.assertEqual(card.child_widgets, [])
        window.close()

    def test_chevron_button_exists_only_when_rows_available(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        self.bootstrap(window, active=False)
        window.tui_roots = [
            widget.TuiRegistration("t1", 10, "C:/p", "ses_root", self.server)
        ]
        key = (self.server, "ses_root")

        window.sync_rows(window.store.visible_rows(window.tui_roots))
        card = window.cards[key]
        self.assertNotIn(card.chevron, window.button_targets)
        self.assertTrue(card.chevron.isHidden())

        window.store.get(self.server, "ses_child").active = True
        window.sync_rows(window.store.visible_rows(window.tui_roots))
        card = window.cards[key]
        self.assertIn(card.chevron, window.button_targets)
        self.assertFalse(card.chevron.isHidden())

        window.eventFilter(card.chevron, self.mouse_press(1, 1))
        window.eventFilter(card.chevron, self.mouse_release())
        self.assertIn(key, window.expanded_keys)
        self.assertFalse(card.chevron.isHidden())
        self.assertEqual(card.chevron_icon.name, "chevron-up")

        window.store.get(self.server, "ses_child").active = False
        window.sync_rows(window.store.visible_rows(window.tui_roots))
        self.assertNotIn(key, window.expanded_keys)
        self.assertNotIn(card.chevron, window.button_targets)
        self.assertTrue(card.chevron.isHidden())
        self.assertEqual(card.chevron_icon.name, "chevron-down")
        self.assertEqual(card.child_widgets, [])
        window.close()

    def test_every_child_widget_is_clickable_and_cleanup_is_complete(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        row = self.bootstrap(window)
        card = widget.SessionCard(window, row)
        window.expanded_keys.add(card.key)
        card.update_children(window.dropdown_rows(row.state))
        frame = card.child_widgets[0]
        row_targets = [frame, *frame.findChildren(QWidget)]

        self.assertGreaterEqual(len(row_targets), 4)
        for target in row_targets:
            self.assertIsInstance(
                window.drag_targets[target], widget.SessionChildCard
            )
        with mock.patch.object(window, "focus_session") as focus:
            for target in row_targets:
                window.eventFilter(target, self.mouse_press(1, 1))
                window.eventFilter(target, self.mouse_release())
            self.assertEqual(focus.call_count, len(row_targets))

        card.update_children([])
        for target in row_targets:
            self.assertNotIn(target, window.drag_targets)

        card.destroy()
        for target in (*card.targets, card.chevron, card.chevron_icon):
            self.assertNotIn(target, window.drag_targets)
            self.assertNotIn(target, window.button_targets)
        window.close()

    def test_closed_active_child_card_is_retained_until_idle(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        self.bootstrap(window)
        window.tui_roots = [
            widget.TuiRegistration("tui_1", 10, "C:/p", "ses_child", self.server)
        ]
        window.sync_rows(window.store.visible_rows(window.tui_roots))
        self.assertIn((self.server, "ses_child"), window.cards)

        window.tui_roots[0] = dataclasses.replace(
            window.tui_roots[0], current_session_id="ses_root"
        )
        window.sync_rows(window.store.visible_rows(window.tui_roots))
        parent = window.cards[(self.server, "ses_root")]
        self.assertIn((self.server, "ses_child"), window.cards)
        self.assertNotIn(parent.key, window.expanded_keys)

        window.store.get(self.server, "ses_child").active = False
        window.sync_rows(window.store.visible_rows(window.tui_roots))
        self.assertNotIn((self.server, "ses_child"), window.cards)
        self.assertEqual(parent.child_widgets, [])
        self.assertEqual(
            [
                target.key
                for target in window.drag_targets.values()
                if isinstance(target, widget.SessionChildCard)
            ],
            [],
        )
        self.assertNotIn(parent.key, window.expanded_keys)
        self.assertTrue(parent.chevron.isHidden())
        self.assertNotIn(parent.chevron, window.button_targets)
        window.close()

    def test_recreated_card_does_not_inherit_stale_expanded_or_hover_state(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        self.bootstrap(window)
        root = widget.TuiRegistration("t1", 10, "C:/p", "ses_root", self.server)
        window.tui_roots = [root]
        key = (self.server, "ses_root")

        window.sync_rows(window.store.visible_rows(window.tui_roots))
        card = window.cards[key]
        window.eventFilter(card.name_label, QEvent(QEvent.HoverEnter))
        self.assertEqual(window.hover_key, key)
        window.eventFilter(card.chevron, self.mouse_press(1, 1))
        window.eventFilter(card.chevron, self.mouse_release())
        self.assertEqual(len(card.child_widgets), 1)

        window.tui_roots = []
        window.sync_rows(window.store.visible_rows(window.tui_roots))
        self.assertNotIn(key, window.cards)

        window.tui_roots = [root]
        window.sync_rows(window.store.visible_rows(window.tui_roots))
        recreated = window.cards[key]
        self.assertNotIn(key, window.expanded_keys)
        self.assertIsNone(window.hover_key)
        self.assertEqual(recreated.child_widgets, [])
        self.assertEqual(recreated.chevron_icon.name, "chevron-down")
        self.assertEqual(
            [
                target.key
                for target in window.drag_targets.values()
                if isinstance(target, widget.SessionChildCard)
            ],
            [],
        )

        window.eventFilter(recreated.chevron, self.mouse_press(1, 1))
        window.eventFilter(recreated.chevron, self.mouse_release())
        self.assertEqual(len(recreated.child_widgets), 1)
        window.close()


class AuroraWindowTests(QtTestCase):
    def test_initial_resize_places_unpositioned_window_at_work_area_bottom(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        self.addCleanup(window.close)

        with mock.patch.object(
            widget, "get_work_area", return_value=(0, 0, 1920, 1000)
        ):
            window._resize_for_cards()

        self.assertTrue(window.positioned)
        self.assertEqual(window.x(), 1920 - window.WIDTH - 12)
        self.assertEqual(window.y() + window.height(), 1000 - 12)
        self.assertFalse(window.user_positioned)

    def test_window_is_390px_frameless_and_topmost(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        self.assertEqual(window.width(), 390)
        self.assertTrue(window.windowFlags() & Qt.FramelessWindowHint)
        self.assertTrue(window.windowFlags() & Qt.WindowStaysOnTopHint)
        window.close()

    def test_header_uses_svg_icons_instead_of_emoji(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        self.assertIsInstance(window.mute_icon, widget.SvgIcon)
        self.assertIsInstance(window.close_icon, widget.SvgIcon)
        self.assertIn("volume-2", window.mute_icon.name)
        self.assertIn("x", window.close_icon.name)
        for label in window.findChildren(QLabel):
            self.assertNotIn("🔔", label.text())
            self.assertNotIn("🔕", label.text())
        window.close()

    def test_dropdown_current_tui_child_is_scoped_to_its_server(self) -> None:
        server_a = "http://127.0.0.1:28894"
        server_b = "http://127.0.0.1:28895"
        sessions = [
            {"id": "root", "title": "Root", "location": {"directory": "C:/p"}},
            {"id": "child", "parentID": "root", "title": "Idle child"},
        ]
        window = widget.AuroraWindow(autostart=False)
        for server in (server_a, server_b):
            window.store.bootstrap(
                server,
                [dict(item) for item in sessions],
                {"child"} if server == server_b else set(),
                {},
                {},
            )
        window.tui_roots = [
            widget.TuiRegistration("tui_b", 20, "C:/p", "child", server_b)
        ]

        rows_a = window.dropdown_rows(window.store.get(server_a, "root"))
        rows_b = window.dropdown_rows(window.store.get(server_b, "root"))

        self.assertEqual([row.session_id for row in rows_a], [])
        self.assertEqual([row.session_id for row in rows_b], ["child"])
        window.close()

    def test_sync_rows_promotes_current_child_only_on_its_server(self) -> None:
        server_a = "http://127.0.0.1:28894"
        server_b = "http://127.0.0.1:28895"
        sessions = [
            {"id": "root", "title": "Root", "location": {"directory": "C:/p"}},
            {"id": "child", "parentID": "root", "title": "Idle child"},
        ]
        window = widget.AuroraWindow(autostart=False)
        for server in (server_a, server_b):
            window.store.bootstrap(server, [dict(item) for item in sessions], set(), {}, {})
        window.tui_roots = [
            widget.TuiRegistration("tui_b", 20, "C:/p", "child", server_b)
        ]
        rows = [
            widget.DisplayRow(window.store.get(server_a, "root"), 0),
            widget.DisplayRow(window.store.get(server_a, "child"), 1),
            widget.DisplayRow(window.store.get(server_b, "root"), 0),
            widget.DisplayRow(window.store.get(server_b, "child"), 1),
        ]

        window.sync_rows(rows)

        self.assertNotIn((server_a, "child"), window.cards)
        self.assertIn((server_b, "child"), window.cards)
        window.close()

    def test_card_expands_only_active_descendants(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        server = "http://127.0.0.1:1"
        window.store.bootstrap(
            server,
            [
                {"id": "root", "title": "Root", "location": {"directory": "C:/p"}},
                {"id": "child_busy", "parentID": "root", "title": "Busy"},
                {"id": "child_idle", "parentID": "root", "title": "Idle"},
            ],
            {"child_busy"},
            {},
            {},
        )
        window.tui_roots = [widget.TuiRegistration("tui_1", 10, "C:/p", "root")]

        rows = window.dropdown_rows(window.store.get(server, "root"))

        self.assertEqual([row.session_id for row in rows], ["child_busy"])

        window.tui_roots.append(
            widget.TuiRegistration("tui_2", 11, "C:/p", "child_idle")
        )
        rows = window.dropdown_rows(window.store.get(server, "root"))
        self.assertEqual([row.session_id for row in rows], ["child_busy"])
        window.close()

    def test_active_descendants_stops_on_parent_cycle(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        server = "http://127.0.0.1:1"
        window.store.bootstrap(
            server,
            [
                {"id": "root", "title": "Root", "location": {"directory": "C:/p"}},
                {"id": "child", "parentID": "b", "title": "Child"},
                {"id": "b", "parentID": "c", "title": "B"},
                {"id": "c", "parentID": "b", "title": "C"},
            ],
            {"child"},
            {},
            {},
        )
        root = window.store.get(server, "root")

        finished, outcome = self.run_with_timeout(window.dropdown_rows, root)

        self.assertTrue(finished, "parentID cycle kept the UI thread busy")
        self.assertEqual(outcome, [[]])
        window.close()

    def test_sync_rows_stops_on_parent_cycle_outside_cards(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        server = "http://127.0.0.1:1"
        rows = [
            widget.DisplayRow(
                widget.SessionState(server, "child", parent_id="b"), 1
            ),
            widget.DisplayRow(widget.SessionState(server, "b", parent_id="c"), 2),
            widget.DisplayRow(widget.SessionState(server, "c", parent_id="b"), 3),
        ]
        with mock.patch.object(window, "_resize_for_cards"), mock.patch.object(
            window.status_label, "setVisible"
        ), mock.patch.object(window.status_label, "setText"):
            finished, outcome = self.run_with_timeout(window.sync_rows, rows)

        self.assertTrue(finished, "parent cycle kept sync_rows from returning")
        self.assertEqual(outcome, [widget.KeyReconciliation((), (), ())])
        self.assertEqual(window.cards, {})
        window.close()

    def test_active_descendants_sorted_by_depth_and_id(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        server = "http://127.0.0.1:1"
        window.store.bootstrap(
            server,
            [
                {"id": "root", "title": "Root", "location": {"directory": "C:/p"}},
                {"id": "z_child", "parentID": "root", "title": "Z"},
                {"id": "a_child", "parentID": "root", "title": "A"},
                {"id": "grand", "parentID": "a_child", "title": "Grand"},
            ],
            {"z_child", "a_child", "grand"},
            {},
            {},
        )

        rows = window.dropdown_rows(window.store.get(server, "root"))

        self.assertEqual(
            [row.session_id for row in rows], ["a_child", "z_child", "grand"]
        )
        window.close()

    def test_resize_keeps_window_bottom_unless_dragging(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        server = "http://127.0.0.1:1"
        window.store.bootstrap(
            server,
            [
                {"id": "root", "title": "Root", "location": {"directory": "C:/p"}},
                {"id": "child", "parentID": "root", "title": "Busy"},
            ],
            {"child"},
            {},
            {},
        )
        window.tui_roots = [widget.TuiRegistration("tui_1", 10, "C:/p", "root")]
        rows = window.store.visible_rows(window.tui_roots)
        key = (server, "root")

        with mock.patch.object(widget, "get_work_area", return_value=(0, 0, 1920, 1000)):
            window.sync_rows(rows)
            bottom = window.y() + window.height()
            window.expanded_keys.add(key)
            window.sync_rows(rows)
            self.assertEqual(window.y() + window.height(), bottom)

            window.move(400, 300)
            window.sync_rows(rows)
            self.assertEqual((window.x(), window.y()), (400, 300))

            window.drag.dragged = True
            window.expanded_keys.discard(key)
            window.sync_rows(rows)
            self.assertEqual(window.y(), 300)
            window.drag.dragged = False
        window.close()

    def test_child_target_follows_its_card_across_roots(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        server = "http://127.0.0.1:1"
        window.store.bootstrap(
            server,
            [
                {"id": "r1", "title": "R1", "location": {"directory": "C:/one"}},
                {"id": "r2", "title": "R2", "location": {"directory": "C:/two"}},
                {"id": "child", "parentID": "r1", "title": "Child"},
            ],
            {"child"},
            {},
            {},
        )
        window.tui_roots = [
            widget.TuiRegistration("t1", 10, "C:/one", "r1"),
            widget.TuiRegistration("t2", 11, "C:/two", "r2"),
        ]
        window.expanded_keys.add((server, "r1"))
        window.expanded_keys.add((server, "r2"))
        child_key = (server, "child")

        def owners() -> dict[tuple[str, str], tuple[str, str]]:
            return {
                target.key: target.parent_key
                for target in window.drag_targets.values()
                if isinstance(target, widget.SessionChildCard)
            }

        window._render()
        self.assertEqual(set(window.cards), {(server, "r1"), (server, "r2")})
        self.assertEqual(owners()[child_key], (server, "r1"))

        window.store.get(server, "child").parent_id = "r2"
        window._render()

        self.assertEqual(owners()[child_key], (server, "r2"))
        window.close()

    def test_expansion_survives_render(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        server = "http://127.0.0.1:1"
        window.store.bootstrap(
            server,
            [
                {"id": "root", "title": "Root", "location": {"directory": "C:/p"}},
                {"id": "child", "parentID": "root", "title": "Busy"},
            ],
            {"child"},
            {},
            {},
        )
        window.tui_roots = [widget.TuiRegistration("t1", 10, "C:/p", "root")]
        window.sync_rows(window.store.visible_rows(window.tui_roots))
        key = (server, "root")
        card = window.cards[key]

        window.eventFilter(card.chevron, self.mouse_press(1, 1))
        window.eventFilter(card.chevron, self.mouse_release())
        child_keys = {
            target.key
            for target in window.drag_targets.values()
            if isinstance(target, widget.SessionChildCard)
        }
        window._render()

        self.assertIn(key, window.expanded_keys)
        self.assertEqual(card.height(), widget.CARD_HEIGHT + widget.DROPDOWN_ROW_HEIGHT)
        self.assertEqual(child_keys, {(server, "child")})
        self.assertEqual(
            {
                target.key
                for target in window.drag_targets.values()
                if isinstance(target, widget.SessionChildCard)
            },
            child_keys,
        )
        window.close()

    def test_open_child_is_not_duplicated_with_closed_parent_card(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        server = "http://127.0.0.1:1"
        window.store.bootstrap(
            server,
            [
                {"id": "root", "title": "Root", "location": {"directory": "C:/p"}},
                {"id": "child", "parentID": "root", "title": "Idle child"},
            ],
            set(),
            {},
            {},
        )
        window.tui_roots = [widget.TuiRegistration("t1", 10, "C:/p", "child")]
        window.expanded_keys.add((server, "root"))

        window.sync_rows(window.store.visible_rows(window.tui_roots))

        self.assertEqual(set(window.cards), {(server, "child")})
        window.close()

    def test_sync_rows_reuses_cards_by_session_key(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        first = self.make_row("ses_a")
        second = self.make_row("ses_b")
        third = self.make_row("ses_c")
        server = "http://127.0.0.1:28894"
        window.tui_roots = [
            widget.TuiRegistration(
                "tui_a",
                10,
                "C:/p",
                "ses_a",
                server,
                open_session_ids=("ses_a", "ses_b"),
            )
        ]
        window.sync_rows([first, second])
        key_a = ("http://127.0.0.1:28894", "ses_a")
        key_b = ("http://127.0.0.1:28894", "ses_b")
        key_c = ("http://127.0.0.1:28894", "ses_c")
        card_b = window.cards[key_b]
        window.tui_roots = [
            dataclasses.replace(
                window.tui_roots[0],
                current_session_id="ses_b",
                open_session_ids=("ses_b", "ses_c"),
            )
        ]

        reconciliation = window.sync_rows([second, third])

        self.assertNotIn(key_a, window.cards)
        self.assertIs(window.cards[key_b], card_b)
        self.assertIn(key_c, window.cards)
        self.assertEqual(reconciliation.reused, (key_b,))
        self.assertEqual(reconciliation.added, (key_c,))
        self.assertEqual(window.card_order, (key_b, key_c))
        window.close()

    def test_reordering_rows_keeps_existing_card_objects(self) -> None:
        window = widget.AuroraWindow(autostart=False)
        first = self.make_row("ses_a")
        second = self.make_row("ses_b")
        window.tui_roots = [
            widget.TuiRegistration(
                "tui_a",
                10,
                "C:/p",
                "ses_a",
                "http://127.0.0.1:28894",
                open_session_ids=("ses_a", "ses_b"),
            )
        ]
        window.sync_rows([first, second])
        key_a = ("http://127.0.0.1:28894", "ses_a")
        key_b = ("http://127.0.0.1:28894", "ses_b")
        card_a = window.cards[key_a]
        card_b = window.cards[key_b]
        window.sync_rows([second, first])
        self.assertIs(window.cards[key_a], card_a)
        self.assertIs(window.cards[key_b], card_b)
        self.assertEqual(window.card_order, (key_b, key_a))
        window.close()

    def test_cli_probe_and_dump_state_remain_available(self) -> None:
        with mock.patch.object(widget, "discover_services", return_value=[]):
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                self.assertEqual(widget.main(["--probe"]), 1)
            self.assertIn("No authenticated OpenCode servers found", stdout.getvalue())
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                self.assertEqual(widget.main(["--dump-state"]), 1)
            self.assertEqual(stdout.getvalue().strip(), "[]")


if __name__ == "__main__":
    unittest.main()
