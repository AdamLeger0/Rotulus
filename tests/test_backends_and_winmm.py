from __future__ import annotations

import unittest
from unittest.mock import patch

from rotulus.backends import AutoBackend, MockBackend
from rotulus.backends.winmm_gamepad import (
    JOYCAPS_HASPOV,
    JOYCAPS_HASR,
    JOYCAPS_HASU,
    JOYCAPS_HASV,
    JOYCAPS_HASZ,
    WinMMDeviceInfo,
    WinMMGamepadBackend,
    map_winmm_buttons_and_triggers,
    normalize_winmm_axis,
    pov_to_dpad,
    rank_winmm_devices,
)
from rotulus.config import ControllerConfig, validate_config
from rotulus.types import Button, GamepadState


def _make_dev(slot: int, vid: int, pid: int, axes: int = 4, btns: int = 14) -> WinMMDeviceInfo:
    return WinMMDeviceInfo(
        slot=slot,
        vid=vid,
        pid=pid,
        num_axes=axes,
        num_buttons=btns,
        caps=JOYCAPS_HASZ | JOYCAPS_HASR | JOYCAPS_HASPOV,
        x_min=0,
        x_max=65535,
        y_min=0,
        y_max=65535,
        z_min=0,
        z_max=65535,
        r_min=0,
        r_max=65535,
        u_min=0,
        u_max=65535,
        v_min=0,
        v_max=65535,
    )


class TestBackendsAndWinMM(unittest.TestCase):
    def test_rank_winmm_devices_prefers_hid_gamepad_over_hotas(self) -> None:
        hotas = _make_dev(slot=0, vid=0x06A3, pid=0x075C, axes=6, btns=32)
        powera = _make_dev(slot=2, vid=0x20D6, pid=0xA711, axes=4, btns=14)
        ranked = rank_winmm_devices(
            [hotas, powera],
            hid_gamepads={(0x20D6, 0xA711)},
            hid_joysticks={(0x06A3, 0x075C)},
        )
        self.assertEqual([d.slot for d in ranked], [2, 0])

    def test_normalize_winmm_axis_bounds_and_invert(self) -> None:
        self.assertAlmostEqual(normalize_winmm_axis(32767, 0, 65535), 0.0, places=3)
        self.assertEqual(normalize_winmm_axis(0, 0, 65535), -1.0)
        self.assertEqual(normalize_winmm_axis(65535, 0, 65535), 1.0)
        self.assertEqual(normalize_winmm_axis(0, 0, 65535, invert=True), 1.0)
        self.assertEqual(normalize_winmm_axis(65535, 0, 65535, invert=True), -1.0)

    def test_pov_to_dpad_cardinals_diagonals_and_center(self) -> None:
        self.assertEqual(pov_to_dpad(65535), Button.NONE)
        self.assertEqual(pov_to_dpad(0), Button.DPAD_UP)
        self.assertEqual(pov_to_dpad(4500), Button.DPAD_UP | Button.DPAD_RIGHT)
        self.assertEqual(pov_to_dpad(9000), Button.DPAD_RIGHT)
        self.assertEqual(pov_to_dpad(13500), Button.DPAD_DOWN | Button.DPAD_RIGHT)
        self.assertEqual(pov_to_dpad(18000), Button.DPAD_DOWN)
        self.assertEqual(pov_to_dpad(22500), Button.DPAD_DOWN | Button.DPAD_LEFT)
        self.assertEqual(pov_to_dpad(27000), Button.DPAD_LEFT)
        self.assertEqual(pov_to_dpad(31500), Button.DPAD_UP | Button.DPAD_LEFT)

    def test_map_winmm_buttons_and_triggers_switch_and_generic(self) -> None:
        # PowerA / Switch VID 0x20D6: bit 1 = A (B on Switch label / South), bit 6 = ZL, bit 7 = ZR
        btns, lt, rt = map_winmm_buttons_and_triggers(
            vid=0x20D6,
            raw_buttons=(1 << 1) | (1 << 4) | (1 << 6) | (1 << 7) | (1 << 9),
            caps=JOYCAPS_HASZ | JOYCAPS_HASR,
            u_pos=0,
            u_min=0,
            u_max=65535,
            v_pos=0,
            v_min=0,
            v_max=65535,
        )
        self.assertEqual(btns, Button.A | Button.LB | Button.START)
        self.assertEqual(lt, 1.0)
        self.assertEqual(rt, 1.0)

        # Generic D-Input with analog U/V triggers
        btns2, lt2, rt2 = map_winmm_buttons_and_triggers(
            vid=0x1234,
            raw_buttons=(1 << 0) | (1 << 5),
            caps=JOYCAPS_HASU | JOYCAPS_HASV,
            u_pos=32767,
            u_min=0,
            u_max=65535,
            v_pos=65535,
            v_min=0,
            v_max=65535,
        )
        self.assertEqual(btns2, Button.A | Button.RB)
        self.assertAlmostEqual(lt2, 0.5, places=3)
        self.assertEqual(rt2, 1.0)

    def test_auto_backend_falls_back_and_hot_switches(self) -> None:
        xinput_mock = MockBackend(GamepadState(connected=False, backend_name="xinput:xinput1_4.dll"))
        winmm_mock = MockBackend(
            GamepadState(connected=True, buttons=Button.A, backend_name="winmm:slot2(20d6:a711)")
        )
        auto = AutoBackend([xinput_mock, winmm_mock])

        st1 = auto.poll(0, now_ns=1_000)
        self.assertTrue(st1.connected)
        self.assertEqual(st1.backend_name, "winmm:slot2(20d6:a711)")
        self.assertEqual(auto.name, "winmm:slot2(20d6:a711)")

        # Simulate unplugging WinMM pad and plugging in XInput pad
        winmm_mock.state = GamepadState(connected=False, backend_name="winmm")
        xinput_mock.state = GamepadState(connected=True, buttons=Button.Y, backend_name="xinput:xinput1_4.dll")
        st2 = auto.poll(0, now_ns=2_000)
        self.assertTrue(st2.connected)
        self.assertEqual(st2.backend_name, "xinput:xinput1_4.dll")
        auto.close()

    def test_winmm_retries_unavailable_selected_slot_after_reconnect_interval(self) -> None:
        backend = WinMMGamepadBackend.__new__(WinMMGamepadBackend)
        backend._ranked_devices = [_make_dev(slot=0, vid=0x20D6, pid=0xA711)]
        backend._next_scan_ns = 100
        backend._reconnect_ns = 50
        backend.name = "winmm"

        with patch.object(backend, "_scan_devices", return_value=backend._ranked_devices) as scan:
            missing = backend.poll(controller_index=1, now_ns=150)
            self.assertFalse(missing.connected)
            scan.assert_called_once()

            waiting = backend.poll(controller_index=1, now_ns=175)
            self.assertFalse(waiting.connected)
            scan.assert_called_once()

            backend.poll(controller_index=1, now_ns=200)
            self.assertEqual(scan.call_count, 2)

    def test_validate_config_accepts_winmm_driver(self) -> None:
        cfg = ControllerConfig()
        cfg.backend.driver = "winmm"
        validate_config(cfg)


if __name__ == "__main__":
    unittest.main()
