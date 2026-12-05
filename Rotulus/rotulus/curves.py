"""Analog stick conditioning, response curves, One-Euro smoothing, and hysteresis."""

from __future__ import annotations

import math
from dataclasses import dataclass

from rotulus.config import StickProfile, TriggerProfile


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def apply_radial_deadzone(x: float, y: float, inner: float, outer: float) -> tuple[float, float]:
    """Apply a C0-continuous scaled radial deadzone and clamp to the unit disk."""
    mag = math.hypot(x, y)
    if mag <= inner or mag <= 1e-9:
        return (0.0, 0.0)

    span = max(1e-6, outer - inner)
    scaled = clamp((mag - inner) / span, 0.0, 1.0)
    scale = scaled / mag
    return (x * scale, y * scale)


def apply_response_curve(magnitude: float, curve: str, exponent: float) -> float:
    """Remap a normalized stick magnitude in ``[0, 1]`` using *curve*."""
    m = clamp(magnitude, 0.0, 1.0)
    if m <= 0.0:
        return 0.0
    if curve == "linear":
        return m
    if curve == "power":
        return m**exponent
    if curve == "cubic":
        # Blend linear precision near center with cubic reach.
        blend = clamp((exponent - 0.5) / 4.5, 0.0, 1.0)
        cubic_val = 0.5 * m + 0.5 * (m**3)
        return (1.0 - blend) * m + blend * cubic_val
    if curve == "s_curve":
        smooth = m * m * (3.0 - 2.0 * m)
        powered = m**exponent
        return 0.5 * smooth + 0.5 * powered
    raise ValueError(f"Unsupported response curve: {curve!r}")


def _low_pass_alpha(cutoff_hz: float, dt_s: float) -> float:
    tau = 1.0 / (2.0 * math.pi * max(1e-4, cutoff_hz))
    return 1.0 / (1.0 + tau / max(1e-5, dt_s))


class _OneEuroAxis:
    """Casiez et al. 1-Euro adaptive low-pass filter for a single axis."""

    def __init__(self, min_cutoff: float, beta: float, d_cutoff: float = 1.0) -> None:
        self.min_cutoff = min_cutoff
        self.beta = beta
        self.d_cutoff = d_cutoff
        self._initialized = False
        self._x_prev = 0.0
        self._dx_prev = 0.0

    def reset(self) -> None:
        self._initialized = False
        self._x_prev = 0.0
        self._dx_prev = 0.0

    def filter(self, value: float, dt_s: float) -> float:
        if not self._initialized:
            self._initialized = True
            self._x_prev = value
            self._dx_prev = 0.0
            return value

        dt = max(1e-5, dt_s)
        dx = (value - self._x_prev) / dt
        alpha_d = _low_pass_alpha(self.d_cutoff, dt)
        dx_hat = alpha_d * dx + (1.0 - alpha_d) * self._dx_prev

        cutoff = self.min_cutoff + self.beta * abs(dx_hat)
        alpha = _low_pass_alpha(cutoff, dt)
        x_hat = alpha * value + (1.0 - alpha) * self._x_prev

        self._x_prev = x_hat
        self._dx_prev = dx_hat
        return x_hat


class StickFilter:
    """Complete per-stick conditioner: inversion, radial deadzone, curve, and smoothing."""

    def __init__(self, profile: StickProfile) -> None:
        self.profile = profile
        self._ema_x = 0.0
        self._ema_y = 0.0
        self._ema_initialized = False
        self._euro_x = _OneEuroAxis(profile.one_euro_min_cutoff, profile.one_euro_beta)
        self._euro_y = _OneEuroAxis(profile.one_euro_min_cutoff, profile.one_euro_beta)

    def reset(self) -> None:
        self._ema_x = 0.0
        self._ema_y = 0.0
        self._ema_initialized = False
        self._euro_x.reset()
        self._euro_y.reset()

    def process(self, raw_x: float, raw_y: float, dt_s: float) -> tuple[float, float]:
        x = -raw_x if self.profile.invert_x else raw_x
        y = -raw_y if self.profile.invert_y else raw_y

        dx, dy = apply_radial_deadzone(x, y, self.profile.inner_deadzone, self.profile.outer_deadzone)
        mag = math.hypot(dx, dy)
        if mag > 0.0:
            curved = apply_response_curve(mag, self.profile.curve, self.profile.exponent)
            scale = curved / mag
            dx *= scale
            dy *= scale

        mode = self.profile.smoothing_mode
        if mode == "none":
            return (dx, dy)

        if mode == "ema":
            if not self._ema_initialized:
                self._ema_initialized = True
                self._ema_x, self._ema_y = dx, dy
            else:
                alpha = clamp(self.profile.smoothing_alpha, 0.05, 1.0)
                self._ema_x = alpha * dx + (1.0 - alpha) * self._ema_x
                self._ema_y = alpha * dy + (1.0 - alpha) * self._ema_y
            return (self._ema_x, self._ema_y)

        if mode == "one_euro":
            return (self._euro_x.filter(dx, dt_s), self._euro_y.filter(dy, dt_s))

        raise ValueError(f"Unsupported smoothing_mode: {mode!r}")


class SchmittTrigger:
    """Analog trigger threshold with hysteresis to eliminate edge chatter."""

    def __init__(self, profile: TriggerProfile) -> None:
        self.press_threshold = profile.press_threshold
        self.release_threshold = profile.release_threshold
        self.pressed = False

    def reset(self) -> None:
        self.pressed = False

    def update(self, value: float) -> bool:
        if self.pressed:
            if value <= self.release_threshold:
                self.pressed = False
        else:
            if value >= self.press_threshold:
                self.pressed = True
        return self.pressed


@dataclass(slots=True)
class SubPixelAccumulator:
    """Preserves fractional mouse deltas across fixed-rate ticks."""

    rem_x: float = 0.0
    rem_y: float = 0.0

    def reset(self) -> None:
        self.rem_x = 0.0
        self.rem_y = 0.0

    def accumulate(self, dx: float, dy: float) -> tuple[int, int]:
        self.rem_x += dx
        self.rem_y += dy
        ix = int(math.trunc(self.rem_x))
        iy = int(math.trunc(self.rem_y))
        self.rem_x -= ix
        self.rem_y -= iy
        return (ix, iy)


class Direction8Hysteresis:
    """Converts an analog stick vector into 8-way WASD directions with angular hysteresis."""

    # Sector 0..7 starting at East (0 deg) counter-clockwise:
    # 0=E, 1=NE, 2=N, 3=NW, 4=W, 5=SW, 6=S, 7=SE
    _SECTOR_KEYS: tuple[tuple[bool, bool, bool, bool], ...] = (
        # (up, left, down, right)
        (False, False, False, True),   # 0: E
        (True, False, False, True),    # 1: NE
        (True, False, False, False),   # 2: N
        (True, True, False, False),    # 3: NW
        (False, True, False, False),   # 4: W
        (False, True, True, False),    # 5: SW
        (False, False, True, False),   # 6: S
        (False, False, True, True),    # 7: SE
    )

    def __init__(self, engage_threshold: float, sector_hysteresis_deg: float) -> None:
        self.engage_threshold = engage_threshold
        self.release_threshold = max(0.05, engage_threshold * 0.72)
        self.hysteresis_deg = sector_hysteresis_deg
        self._active_sector: int | None = None

    def reset(self) -> None:
        self._active_sector = None

    @staticmethod
    def _angle_diff_deg(a: float, b: float) -> float:
        diff = (a - b + 180.0) % 360.0 - 180.0
        return abs(diff)

    def update(self, lx: float, ly: float) -> tuple[bool, bool, bool, bool]:
        """Return ``(up, left, down, right)`` booleans."""
        mag = math.hypot(lx, ly)
        threshold = self.release_threshold if self._active_sector is not None else self.engage_threshold
        if mag < threshold:
            self._active_sector = None
            return (False, False, False, False)

        angle = math.degrees(math.atan2(ly, lx)) % 360.0
        candidate = int(((angle + 22.5) % 360.0) // 45.0)

        if self._active_sector is not None and candidate != self._active_sector:
            current_center = self._active_sector * 45.0
            # Stay in the current sector until we move past half-sector + hysteresis.
            if self._angle_diff_deg(angle, current_center) <= (22.5 + self.hysteresis_deg):
                candidate = self._active_sector

        self._active_sector = candidate
        return self._SECTOR_KEYS[candidate]
