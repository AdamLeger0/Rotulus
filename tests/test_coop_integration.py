from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from rotulus.backends.base import MockBackend, RecordingDispatcher
from rotulus.config import ControllerConfig, resolve_vk
from rotulus.launcher_bridge import inspect_coop_mod_dir
from rotulus.scheduler import RotulusEngine
from rotulus.types import Button, ControlMode, GamepadState, WindowInfo
from tests.test_focus_and_dedup import FakeWindowProbe


def _create_mock_coop_mod_tree(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "Exanima Co-op.exe").write_bytes(b"MOCK_PYTHON_LAUNCHER")
    (root / "Exanima Co-op._pth").write_text("gui\n", encoding="utf-8")
    (root / "gui").mkdir(parents=True, exist_ok=True)
    (root / "gui" / "coop_launcher.dll").write_bytes(b"MOCK_COOP_LAUNCHER_DLL")
    gui_pkg = root / "gui" / "exanima_coop_gui"
    gui_pkg.mkdir(parents=True, exist_ok=True)
    (gui_pkg / "__init__.py").write_text("", encoding="utf-8")
    (gui_pkg / "steamjoin.py").write_text("# mock steamjoin\n", encoding="utf-8")
    (gui_pkg / "handoff.py").write_text("# mock handoff\n", encoding="utf-8")
    game_files = root / "gui" / "game-files"
    game_files.mkdir(parents=True, exist_ok=True)
    (game_files / "winmm.dll").write_bytes(b"MOCK_WINMM_PROXY")
    (game_files / "exanima_coop.dll").write_bytes(b"MOCK_EXANIMA_COOP_DLL")


class TestCoopIntegration(unittest.TestCase):
    def test_simulated_coop_session_and_payload_immutability(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp) / "UnofficialExanimaMPMod"
            _create_mock_coop_mod_tree(mod_dir)
            before_report = inspect_coop_mod_dir(mod_dir)
            self.assertTrue(before_report.is_valid_layout)
            self.assertTrue(before_report.steamjoin_present)
            self.assertTrue(before_report.handoff_present)

            cfg = ControllerConfig()
            cfg.target.attach_delay_ms = 200
            cfg.coop_safety.mod_dir = str(mod_dir)

            backend = MockBackend(GamepadState(connected=True, left_y=0.9))
            disp = RecordingDispatcher()
            probe = FakeWindowProbe()
            engine = RotulusEngine(cfg, backend, disp, probe, env={})

            dt = 1.0 / 120.0
            vk_w = resolve_vk("W")
            vk_tab = resolve_vk("TAB")
            vk_lmenu = resolve_vk("LMENU")

            # 1. Co-op launcher focused -> zero input dispatched
            probe.window = WindowInfo(10, 100, "Exanima Co-op.exe", "Exanima Co-op", False, (0, 0, 800, 600), (100, 100))
            r1 = engine.step(now_ns=1_000_000_000, dt_s=dt)
            self.assertEqual(r1.mode, ControlMode.SUSPENDED_FOCUS)
            self.assertEqual(disp.events, [])

            # 2. Exanima.exe opens; wait out 200ms attach delay
            probe.window = WindowInfo(20, 200, "Exanima.exe", "Exanima", False, (0, 0, 1920, 1080), (960, 540))
            r2 = engine.step(now_ns=1_100_000_000, dt_s=dt)
            self.assertEqual(r2.focus_reason, "attach_delay_pending")
            self.assertEqual(disp.events, [])

            # 3. Past attach delay -> local player walks forward (W)
            r3 = engine.step(now_ns=1_350_000_000, dt_s=dt)
            self.assertEqual(r3.mode, ControlMode.GAMEPLAY_EXPLORATION)
            self.assertIn(vk_w, disp.active_keys())

            # 4. Toggle combat (Y -> TAB) and start thrust (LB -> LMENU + LMB)
            backend.state = GamepadState(connected=True, buttons=Button.Y | Button.LB, right_x=0.8)
            r4 = engine.step(now_ns=1_360_000_000, dt_s=dt)
            self.assertEqual(r4.mode, ControlMode.GAMEPLAY_COMBAT)
            self.assertIn(vk_tab, disp.active_keys())
            self.assertIn(vk_lmenu, disp.active_keys())

            # Advance 25ms for thrust LMB engage
            r5 = engine.step(now_ns=1_385_000_000, dt_s=0.025)
            self.assertIn("left", disp.active_mouse_buttons())

            # 5. Open chat (RETURN) -> suspends and releases all held keys & mouse buttons
            probe.vk_down.add(0x0D)
            r6 = engine.step(now_ns=1_400_000_000, dt_s=dt)
            self.assertEqual(r6.mode, ControlMode.SUSPENDED_CHAT)
            self.assertTrue(r6.released_all)
            self.assertEqual(disp.active_keys(), set())
            self.assertEqual(disp.active_mouse_buttons(), set())

            # 6. Close chat -> resumes combat; then unplug controller mid-swing -> zero stuck inputs
            probe.vk_down.clear()
            engine.step(now_ns=1_410_000_000, dt_s=dt)
            probe.vk_down.add(0x0D)
            backend.state = GamepadState(connected=True, right_trigger=0.9)
            r7 = engine.step(now_ns=1_420_000_000, dt_s=dt)
            self.assertEqual(r7.mode, ControlMode.GAMEPLAY_COMBAT)
            self.assertIn("left", disp.active_mouse_buttons())

            backend.state = GamepadState(connected=False)
            r8 = engine.step(now_ns=1_430_000_000, dt_s=dt)
            self.assertFalse(r8.connected)
            self.assertTrue(r8.released_all)
            self.assertEqual(disp.active_keys(), set())
            self.assertEqual(disp.active_mouse_buttons(), set())

            # 7. Verify gui/game-files payloads were completely untouched
            after_report = inspect_coop_mod_dir(mod_dir)
            self.assertEqual(before_report.payload_sha256, after_report.payload_sha256)


if __name__ == "__main__":
    unittest.main()
