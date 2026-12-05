"""Deterministic fixed-timestep engine and runtime loop for Rotulus."""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator

from rotulus.backends.base import ControllerBackend, InputDispatcher
from rotulus.combat import ExanimaInputMapper
from rotulus.config import ControllerConfig
from rotulus.dedup import DeduplicationGuard, DedupStatus
from rotulus.focus import FocusDecision, FocusManager, WindowProbe
from rotulus.types import ControlMode, GamepadState


@dataclass(frozen=True, slots=True)
class TickReport:
    mode: ControlMode
    connected: bool
    focus_reason: str
    dedup_status: DedupStatus
    released_all: bool
    active_keys: int
    active_mouse_buttons: int


@contextmanager
def _high_res_timer(enabled: bool) -> Iterator[None]:
    """Scope system multimedia timer resolution inside Rotulus's own process only."""
    if not enabled or sys.platform != "win32":
        yield
        return

    winmm = None
    acquired = False
    try:
        winmm = ctypes.WinDLL("winmm")
        if winmm.timeBeginPeriod(1) == 0:
            acquired = True
    except OSError:
        winmm = None

    try:
        yield
    finally:
        if acquired and winmm is not None:
            winmm.timeEndPeriod(1)


class RotulusEngine:
    """Coordinates backend polling, focus scoping, dedup, and input dispatch."""

    def __init__(
        self,
        cfg: ControllerConfig,
        backend: ControllerBackend,
        dispatcher: InputDispatcher,
        probe: WindowProbe,
        env: dict[str, str] | None = None,
    ) -> None:
        self.cfg = cfg
        self.backend = backend
        self.dispatcher = dispatcher
        self.probe = probe
        self.focus = FocusManager(cfg)
        self.dedup = DeduplicationGuard(cfg.deduplication, env=env)
        self.mapper = ExanimaInputMapper(cfg)
        self._last_connected = False

    def step(self, now_ns: int, dt_s: float) -> TickReport:
        """Execute one deterministic controller tick."""
        state: GamepadState = self.backend.poll(self.cfg.backend.controller_index, now_ns=now_ns)
        procs = self.probe.get_running_process_names()
        ext_tick = self.probe.get_last_input_tick_ms()

        dedup_status = self.dedup.evaluate(state, procs, ext_tick, now_ns)
        decision: FocusDecision = self.focus.evaluate(
            self.probe,
            state,
            now_ns,
            dedup_yielded=dedup_status.yielded,
        )

        released = False
        if decision.should_release_all or (self._last_connected and not state.connected):
            self.mapper.reset(self.dispatcher)
            released = True
        self._last_connected = state.connected

        if not decision.mode.is_suspended and state.connected and decision.window is not None:
            before_keys = self.dispatcher.active_keys()
            before_mouse = self.dispatcher.active_mouse_buttons()
            self.mapper.apply(
                state=state,
                mode=decision.mode,
                window=decision.window,
                dispatcher=self.dispatcher,
                channels=dedup_status.owned_channels,
                dt_s=dt_s,
            )
            after_keys = self.dispatcher.active_keys()
            after_mouse = self.dispatcher.active_mouse_buttons()
            if before_keys != after_keys or before_mouse != after_mouse:
                self.dedup.note_rotulus_dispatch(now_ns)

        return TickReport(
            mode=decision.mode,
            connected=state.connected,
            focus_reason=decision.reason,
            dedup_status=dedup_status,
            released_all=released,
            active_keys=len(self.dispatcher.active_keys()),
            active_mouse_buttons=len(self.dispatcher.active_mouse_buttons()),
        )

    def run_forever(self, stop_event: threading.Event | None = None, max_seconds: float | None = None) -> None:
        """Run the fixed-timestep polling loop until stopped."""
        active_dt_s = 1.0 / self.cfg.timing.tick_rate_hz
        idle_dt_s = 1.0 / self.cfg.timing.idle_poll_hz
        max_catchup = self.cfg.timing.max_catchup_ticks

        start_ns = time.monotonic_ns()
        last_ns = start_ns
        accumulator_s = 0.0

        with _high_res_timer(self.cfg.timing.high_res_timer):
            try:
                while True:
                    if stop_event is not None and stop_event.is_set():
                        break
                    now_ns = time.monotonic_ns()
                    if max_seconds is not None and (now_ns - start_ns) >= int(max_seconds * 1_000_000_000):
                        break

                    frame_dt_s = min(0.25, max(0.0, (now_ns - last_ns) / 1_000_000_000))
                    last_ns = now_ns
                    accumulator_s += frame_dt_s

                    ticks = 0
                    last_report: TickReport | None = None
                    while accumulator_s >= active_dt_s and ticks < max_catchup:
                        last_report = self.step(now_ns, active_dt_s)
                        accumulator_s -= active_dt_s
                        ticks += 1

                    if ticks == max_catchup and accumulator_s > active_dt_s:
                        accumulator_s = 0.0

                    if last_report is None:
                        last_report = self.step(now_ns, active_dt_s)

                    sleep_s = (
                        idle_dt_s
                        if (last_report.mode.is_suspended or not last_report.connected)
                        else max(0.0005, active_dt_s - accumulator_s)
                    )
                    time.sleep(sleep_s)
            finally:
                self.mapper.reset(self.dispatcher)
                self.backend.close()
