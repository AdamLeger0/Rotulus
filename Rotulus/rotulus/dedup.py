"""Steam Input & external remapper deduplication guard."""

from __future__ import annotations

import os
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass

from rotulus.config import DeduplicationConfig, OwnedChannelsConfig
from rotulus.types import Button, GamepadState

STEAM_ENV_KEYS: tuple[str, ...] = (
    "SteamTenfoot",
    "SteamController",
    "STEAM_CONTROLLER_CONFIG",
    "SteamGameId",
    "SteamAppId",
)


@dataclass(frozen=True, slots=True)
class DedupStatus:
    yielded: bool
    steam_input_detected: bool
    detected_remappers: tuple[str, ...]
    conflict_hits: int
    owned_channels: OwnedChannelsConfig
    reason: str


class DeduplicationGuard:
    """Detects concurrent Steam Input or remapper output and prevents double inputs."""

    def __init__(
        self,
        cfg: DeduplicationConfig,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.cfg = cfg
        self._env = os.environ if env is None else env
        self._remapper_names_lower = {name.lower(): name for name in cfg.known_remappers}
        self._conflict_timestamps_ns: deque[int] = deque()
        self._last_buttons: Button = Button.NONE
        self._last_gamepad_edge_ns: int = 0
        self._last_external_tick_ms: int | None = None
        self._last_rotulus_dispatch_ns: int = 0
        self._yielded: bool = False

    def detect_environment(self, running_processes: set[str]) -> tuple[bool, tuple[str, ...]]:
        steam_env = any(bool(self._env.get(k, "").strip()) for k in STEAM_ENV_KEYS)
        lower_procs = {p.lower(): p for p in running_processes}
        steam_overlay = "gameoverlayui.exe" in lower_procs and steam_env
        remappers = tuple(
            orig_name
            for lower_key, orig_name in self._remapper_names_lower.items()
            if lower_key in lower_procs
        )
        return (steam_env or steam_overlay, remappers)

    def note_rotulus_dispatch(self, now_ns: int) -> None:
        self._last_rotulus_dispatch_ns = now_ns

    def evaluate(
        self,
        state: GamepadState,
        running_processes: set[str],
        external_last_input_tick_ms: int | None,
        now_ns: int,
    ) -> DedupStatus:
        steam_detected, remappers = self.detect_environment(running_processes)
        mode = self.cfg.mode

        if mode == "off":
            self._yielded = False
            return DedupStatus(
                yielded=False,
                steam_input_detected=steam_detected,
                detected_remappers=remappers,
                conflict_hits=0,
                owned_channels=self.cfg.owned_channels,
                reason="dedup_off",
            )

        if mode == "passthrough_native":
            self._yielded = False
            return DedupStatus(
                yielded=False,
                steam_input_detected=steam_detected,
                detected_remappers=remappers,
                conflict_hits=0,
                owned_channels=self.cfg.owned_channels,
                reason="passthrough_native",
            )

        if mode == "yield_to_steam_input" and (steam_detected or remappers):
            self._yielded = True
            return DedupStatus(
                yielded=True,
                steam_input_detected=steam_detected,
                detected_remappers=remappers,
                conflict_hits=len(self._conflict_timestamps_ns),
                owned_channels=self.cfg.owned_channels,
                reason="yielded_by_policy",
            )

        # Correlation window check: if a gamepad button rising edge coincides with
        # OS input activity that Rotulus did NOT just dispatch, count a conflict hit.
        decay_ns = int(self.cfg.conflict_decay_s * 1_000_000_000)
        while self._conflict_timestamps_ns and (now_ns - self._conflict_timestamps_ns[0]) > decay_ns:
            self._conflict_timestamps_ns.popleft()

        if state.connected:
            rising = state.buttons & ~self._last_buttons
            self._last_buttons = state.buttons
            if rising:
                self._last_gamepad_edge_ns = now_ns
        else:
            self._last_buttons = Button.NONE

        window_ns = self.cfg.correlation_window_ms * 1_000_000
        if (
            external_last_input_tick_ms is not None
            and self._last_external_tick_ms is not None
            and external_last_input_tick_ms != self._last_external_tick_ms
        ):
            recently_dispatched = (now_ns - self._last_rotulus_dispatch_ns) <= window_ns
            near_gamepad_edge = (now_ns - self._last_gamepad_edge_ns) <= window_ns
            if near_gamepad_edge and not recently_dispatched:
                self._conflict_timestamps_ns.append(now_ns)

        self._last_external_tick_ms = external_last_input_tick_ms
        hits = len(self._conflict_timestamps_ns)

        if hits >= self.cfg.conflict_threshold and mode in {"auto", "suppress_duplicates"}:
            self._yielded = True
            return DedupStatus(
                yielded=True,
                steam_input_detected=steam_detected,
                detected_remappers=remappers,
                conflict_hits=hits,
                owned_channels=self.cfg.owned_channels,
                reason="conflict_threshold_exceeded",
            )

        # Recover automatically once the decay window clears.
        if self._yielded and hits == 0 and not remappers:
            self._yielded = False

        return DedupStatus(
            yielded=self._yielded,
            steam_input_detected=steam_detected,
            detected_remappers=remappers,
            conflict_hits=hits,
            owned_channels=self.cfg.owned_channels,
            reason="active_no_conflict" if not self._yielded else "yielded_cooldown",
        )
