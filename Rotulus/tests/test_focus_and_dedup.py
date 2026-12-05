from __future__ import annotations

import unittest

from rotulus.config import ControllerConfig
from rotulus.dedup import DeduplicationGuard
from rotulus.focus import FocusManager
from rotulus.types import Button, ControlMode, GamepadState, WindowInfo


class FakeWindowProbe:
    def __init__(self) -> None:
        self.window: WindowInfo | None = None
        self.vk_down: set[int] = set()
        self.processes: set[str] = set()
        self.last_input_tick_ms: int | None = 1000

    def get_foreground_window(self) -> WindowInfo | None:
        return self.window

    def is_vk_down(self, vk: int) -> bool:
        return vk in self.vk_down

    def get_running_process_names(self) -> set[str]:
        return set(self.processes)

    def get_last_input_tick_ms(self) -> int | None:
        return self.last_input_tick_ms


class TestFocusAndDedup(unittest.TestCase):
    def _exanima_win(self, hwnd: int = 42) -> WindowInfo:
        return WindowInfo(
            hwnd=hwnd,
            pid=9001,
            process_name="Exanima.exe",
            title="Exanima",
            is_iconic=False,
            client_rect=(0, 0, 1920, 1080),
            cursor_pos=(960, 540),
            cursor_clipped=True,
        )

    def test_focus_scoping_attach_delay_and_excluded_launcher(self) -> None:
        cfg = ControllerConfig()
        cfg.target.attach_delay_ms = 500
        fm = FocusManager(cfg)
        probe = FakeWindowProbe()
        gp = GamepadState(connected=True)

        # Co-op launcher focused -> always suspended
        probe.window = WindowInfo(10, 100, "Exanima Co-op.exe", "Launcher", False, (0, 0, 800, 600), (100, 100))
        d0 = fm.evaluate(probe, gp, now_ns=1_000_000_000)
        self.assertEqual(d0.mode, ControlMode.SUSPENDED_FOCUS)
        self.assertIn("excluded_process", d0.reason)

        # Exanima focused -> waits attach_delay_ms
        probe.window = self._exanima_win()
        d1 = fm.evaluate(probe, gp, now_ns=2_000_000_000)
        self.assertEqual(d1.mode, ControlMode.SUSPENDED_FOCUS)
        self.assertEqual(d1.reason, "attach_delay_pending")

        d2 = fm.evaluate(probe, gp, now_ns=2_600_000_000)
        self.assertEqual(d2.mode, ControlMode.GAMEPLAY_EXPLORATION)

        # Alt-tab to Steam Overlay triggers immediate release_all
        probe.window = WindowInfo(99, 200, "GameOverlayUI.exe", "Overlay", False, (0, 0, 1920, 1080), (500, 500))
        d3 = fm.evaluate(probe, gp, now_ns=2_700_000_000)
        self.assertEqual(d3.mode, ControlMode.SUSPENDED_FOCUS)
        self.assertTrue(d3.should_release_all)

    def test_chat_open_and_close_suspends_gameplay(self) -> None:
        cfg = ControllerConfig()
        cfg.target.attach_delay_ms = 0
        fm = FocusManager(cfg)
        probe = FakeWindowProbe()
        probe.window = self._exanima_win()
        gp = GamepadState(connected=True)

        self.assertEqual(fm.evaluate(probe, gp, now_ns=1_000_000).mode, ControlMode.GAMEPLAY_EXPLORATION)

        # User presses RETURN (0x0D) to open co-op chat
        probe.vk_down.add(0x0D)
        d_chat = fm.evaluate(probe, gp, now_ns=2_000_000)
        self.assertEqual(d_chat.mode, ControlMode.SUSPENDED_CHAT)
        self.assertTrue(d_chat.should_release_all)

        # Release RETURN; still in chat mode
        probe.vk_down.clear()
        self.assertEqual(fm.evaluate(probe, gp, now_ns=3_000_000).mode, ControlMode.SUSPENDED_CHAT)

        # Press RETURN again to submit chat and resume gameplay
        probe.vk_down.add(0x0D)
        d_resume = fm.evaluate(probe, gp, now_ns=4_000_000)
        self.assertEqual(d_resume.mode, ControlMode.GAMEPLAY_EXPLORATION)

    def test_inventory_toggles_ui_cursor_on_release(self) -> None:
        cfg = ControllerConfig()
        cfg.target.attach_delay_ms = 0
        fm = FocusManager(cfg)
        probe = FakeWindowProbe()
        probe.window = self._exanima_win()

        # Press BACK (inventory) -> stays in gameplay while pressed so 'I' key fires
        d_down = fm.evaluate(probe, GamepadState(connected=True, buttons=Button.BACK), now_ns=1_000_000)
        self.assertEqual(d_down.mode, ControlMode.GAMEPLAY_EXPLORATION)

        # Release BACK -> transitions cleanly to UI_CURSOR
        d_up = fm.evaluate(probe, GamepadState(connected=True, buttons=Button.NONE), now_ns=2_000_000)
        self.assertEqual(d_up.mode, ControlMode.UI_CURSOR)

    def test_dedup_detects_steam_input_conflicts_and_recovers(self) -> None:
        cfg = ControllerConfig()
        cfg.deduplication.conflict_threshold = 3
        cfg.deduplication.conflict_decay_s = 1.0
        guard = DeduplicationGuard(cfg.deduplication, env={"SteamAppId": "362490"})

        # Prime baseline tick
        guard.evaluate(GamepadState(connected=True), {"GameOverlayUI.exe"}, 1000, now_ns=0)

        # Three correlated button presses + external OS input without note_rotulus_dispatch
        for i in range(1, 4):
            t = i * 100_000_000
            status = guard.evaluate(
                GamepadState(connected=True, buttons=Button.A),
                {"GameOverlayUI.exe"},
                1000 + i * 100,
                now_ns=t,
            )
            guard.evaluate(GamepadState(connected=True, buttons=Button.NONE), {"GameOverlayUI.exe"}, 1000 + i * 100, now_ns=t + 20_000_000)

        self.assertTrue(status.steam_input_detected)
        self.assertTrue(status.yielded)
        self.assertEqual(status.conflict_hits, 3)

        # After conflict_decay_s elapses without new conflicts, auto-recovers
        recovered = guard.evaluate(GamepadState(connected=True), set(), 1300, now_ns=2_000_000_000)
        self.assertFalse(recovered.yielded)


if __name__ == "__main__":
    unittest.main()
