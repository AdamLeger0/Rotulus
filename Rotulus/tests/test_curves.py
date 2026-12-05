from __future__ import annotations

import math
import unittest

from rotulus.config import StickProfile, TriggerProfile
from rotulus.curves import (
    Direction8Hysteresis,
    SchmittTrigger,
    StickFilter,
    SubPixelAccumulator,
    apply_radial_deadzone,
    apply_response_curve,
)


class TestCurvesAndConditioning(unittest.TestCase):
    def test_radial_deadzone_continuity_and_clamp(self) -> None:
        self.assertEqual(apply_radial_deadzone(0.10, 0.05, 0.15, 0.95), (0.0, 0.0))

        # Just outside inner deadzone should be close to 0 (no jump)
        x_low, y_low = apply_radial_deadzone(0.16, 0.0, 0.15, 0.95)
        self.assertGreater(x_low, 0.0)
        self.assertLess(x_low, 0.05)
        self.assertAlmostEqual(y_low, 0.0)

        # Past outer deadzone on diagonal clamps to unit circle
        x_hi, y_hi = apply_radial_deadzone(0.95, 0.95, 0.15, 0.95)
        self.assertAlmostEqual(math.hypot(x_hi, y_hi), 1.0, places=6)

    def test_response_curves_monotonic(self) -> None:
        for curve in ("linear", "power", "s_curve", "cubic"):
            vals = [apply_response_curve(i / 10.0, curve, 1.6) for i in range(11)]
            self.assertEqual(vals[0], 0.0)
            self.assertAlmostEqual(vals[-1], 1.0, places=6)
            self.assertTrue(all(vals[i] <= vals[i + 1] for i in range(10)), f"Non-monotonic {curve}")

    def test_stick_filter_one_euro_and_ema(self) -> None:
        euro = StickFilter(StickProfile(inner_deadzone=0.1, outer_deadzone=0.95, smoothing_mode="one_euro"))
        # Steady noisy input around 0.5 should remain smooth
        outputs = [euro.process(0.5 + (0.02 if i % 2 else -0.02), 0.0, 1.0 / 120.0)[0] for i in range(20)]
        self.assertLess(max(outputs[-5:]) - min(outputs[-5:]), 0.025)
        euro.reset()
        x0, _ = euro.process(0.0, 0.0, 1.0 / 120.0)
        self.assertEqual(x0, 0.0)

        ema = StickFilter(StickProfile(inner_deadzone=0.0, outer_deadzone=1.0, curve="linear", smoothing_mode="ema", smoothing_alpha=0.5))
        self.assertAlmostEqual(ema.process(0.8, 0.0, 0.01)[0], 0.8, places=6)
        self.assertAlmostEqual(ema.process(0.0, 0.0, 0.01)[0], 0.4, places=6)

    def test_schmitt_trigger_hysteresis(self) -> None:
        trig = SchmittTrigger(TriggerProfile(press_threshold=0.30, release_threshold=0.15))
        self.assertFalse(trig.update(0.25))
        self.assertTrue(trig.update(0.32))
        # Inside hysteresis band remains pressed
        self.assertTrue(trig.update(0.20))
        self.assertFalse(trig.update(0.14))

    def test_subpixel_accumulator_exact_sum(self) -> None:
        acc = SubPixelAccumulator()
        total_x = 0
        total_y = 0
        for _ in range(10):
            dx, dy = acc.accumulate(0.35, -0.25)
            total_x += dx
            total_y += dy
        # 10 * 0.35 = 3.5 -> 3 emitted, 0.5 remaining; 10 * -0.25 = -2.5 -> -2 emitted, -0.5 remaining
        self.assertEqual(total_x, 3)
        self.assertEqual(total_y, -2)
        self.assertAlmostEqual(acc.rem_x, 0.5, places=6)
        self.assertAlmostEqual(acc.rem_y, -0.5, places=6)

    def test_direction8_sector_hysteresis(self) -> None:
        d8 = Direction8Hysteresis(engage_threshold=0.2, sector_hysteresis_deg=6.0)
        # Pure East (0 deg)
        self.assertEqual(d8.update(0.8, 0.0), (False, False, False, True))
        # Move to 25 deg (past 22.5 deg, but within 22.5 + 6.0 = 28.5 deg): stays East!
        rad25 = math.radians(25.0)
        self.assertEqual(d8.update(math.cos(rad25), math.sin(rad25)), (False, False, False, True))
        # Move to 32 deg (past 28.5 deg): switches cleanly to NE
        rad32 = math.radians(32.0)
        self.assertEqual(d8.update(math.cos(rad32), math.sin(rad32)), (True, False, False, True))


if __name__ == "__main__":
    unittest.main()
