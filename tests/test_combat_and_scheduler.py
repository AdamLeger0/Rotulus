from __future__ import annotations

import ctypes
import sys
import unittest

from rotulus.backends.base import MockBackend, RecordingDispatcher
from rotulus.backends.win32_dispatch import INPUT
from rotulus.backends.xinput import XINPUT_GAMEPAD, XINPUT_STATE
from rotulus.combat import CombatMacroEngine, ExanimaInputMapper
from rotulus.config import ControllerConfig, resolve_vk
from rotulus.types import Button, ControlMode, GamepadState, WindowInfo


class TestCombatAndStructs(unittest.TestCase):
    def test_win32_struct_sizes(self) -> None:
        self.assertEqual(ctypes.sizeof(XINPUT_GAMEPAD), 12)
        self.assertEqual(ctypes.sizeof(XINPUT_STATE), 16)
        if sys.platform == "win32" and ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(INPUT), 40)

    def test_overhead_macro_sequence_and_early_cancel(self) -> None:
        disp = RecordingDispatcher()
        macro = CombatMacroEngine(
            overhead_tap_ms=40,
            overhead_gap_ms=40,
            thrust_alt_lead_ms=20,
            thrust_modifier_vk=resolve_vk("LMENU"),
        )
        dt = 0.02  # 20ms

        # Tick 1: press -> LMB down
        self.assertTrue(macro.step(disp, overhead_pressed=True, thrust_pressed=False, dt_s=dt))
        self.assertEqual(disp.active_mouse_buttons(), {"left"})

        # Tick 2 & 3: reach 40ms -> LMB up (gap)
        macro.step(disp, overhead_pressed=True, thrust_pressed=False, dt_s=dt)
        macro.step(disp, overhead_pressed=True, thrust_pressed=False, dt_s=dt)
        self.assertEqual(disp.active_mouse_buttons(), set())

        # Tick 4 & 5: reach 40ms gap -> second LMB down (hold)
        macro.step(disp, overhead_pressed=True, thrust_pressed=False, dt_s=dt)
        macro.step(disp, overhead_pressed=True, thrust_pressed=False, dt_s=dt)
        self.assertEqual(disp.active_mouse_buttons(), {"left"})

        # Release button -> LMB up
        self.assertFalse(macro.step(disp, overhead_pressed=False, thrust_pressed=False, dt_s=dt))
        self.assertEqual(disp.active_mouse_buttons(), set())

        # Early cancel during tap phase never leaves LMB stuck
        macro.step(disp, overhead_pressed=True, thrust_pressed=False, dt_s=dt)
        self.assertEqual(disp.active_mouse_buttons(), {"left"})
        macro.cancel(disp)
        self.assertEqual(disp.active_mouse_buttons(), set())

    def test_thrust_macro_sequence(self) -> None:
        disp = RecordingDispatcher()
        lmenu = resolve_vk("LMENU")
        macro = CombatMacroEngine(40, 40, thrust_alt_lead_ms=20, thrust_modifier_vk=lmenu)

        macro.step(disp, overhead_pressed=False, thrust_pressed=True, dt_s=0.01)
        self.assertEqual(disp.active_keys(), {lmenu})
        self.assertEqual(disp.active_mouse_buttons(), set())

        macro.step(disp, overhead_pressed=False, thrust_pressed=True, dt_s=0.02)
        self.assertEqual(disp.active_keys(), {lmenu})
        self.assertEqual(disp.active_mouse_buttons(), {"left"})

        macro.step(disp, overhead_pressed=False, thrust_pressed=False, dt_s=0.01)
        self.assertEqual(disp.active_keys(), set())
        self.assertEqual(disp.active_mouse_buttons(), set())

    def test_orbital_combat_cursor_clamped_to_client_rect(self) -> None:
        cfg = ControllerConfig()
        cfg.cursor.dispatch_mode = "absolute_virtual"
        cfg.cursor.orbit_radius_x_px = 500
        cfg.cursor.client_margin_px = 15
        mapper = ExanimaInputMapper(cfg)
        disp = RecordingDispatcher()
        window = WindowInfo(
            hwnd=1,
            pid=100,
            process_name="Exanima.exe",
            title="Exanima",
            is_iconic=False,
            client_rect=(100, 100, 900, 700),
            cursor_pos=(500, 400),
        )
        state = GamepadState(connected=True, right_x=1.0, right_y=0.0)
        mapper.apply(state, ControlMode.GAMEPLAY_COMBAT, window, disp, cfg.deduplication.owned_channels, 1.0 / 120.0)
        self.assertLessEqual(disp.cursor_x, 900 - 15)
        self.assertGreaterEqual(disp.cursor_x, 100 + 15)

    def test_mock_backend_disconnect_releases_all(self) -> None:
        cfg = ControllerConfig()
        mapper = ExanimaInputMapper(cfg)
        disp = RecordingDispatcher()
        window = WindowInfo(
            hwnd=1,
            pid=100,
            process_name="Exanima.exe",
            title="Exanima",
            is_iconic=False,
            client_rect=(0, 0, 1280, 720),
            cursor_pos=(640, 360),
        )
        backend = MockBackend(GamepadState(connected=True, right_trigger=0.9, left_y=0.9))
        st = backend.poll(0)
        mapper.apply(st, ControlMode.GAMEPLAY_EXPLORATION, window, disp, cfg.deduplication.owned_channels, 0.01)
        self.assertIn("left", disp.active_mouse_buttons())
        self.assertIn(resolve_vk("W"), disp.active_keys())

        backend.state = GamepadState(connected=False)
        mapper.apply(backend.poll(0), ControlMode.GAMEPLAY_EXPLORATION, window, disp, cfg.deduplication.owned_channels, 0.01)
        self.assertEqual(disp.active_keys(), set())
        self.assertEqual(disp.active_mouse_buttons(), set())


if __name__ == "__main__":
    unittest.main()
