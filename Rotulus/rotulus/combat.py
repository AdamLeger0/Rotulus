"""Exanima physics-aware combat macro state machine and input mapper."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum, auto

from rotulus.backends.base import InputDispatcher
from rotulus.config import ControllerConfig, OwnedChannelsConfig, resolve_vk
from rotulus.curves import (
    Direction8Hysteresis,
    SchmittTrigger,
    StickFilter,
    SubPixelAccumulator,
    clamp,
)
from rotulus.types import BindingChord, Button, ControlMode, GamepadState, WindowInfo, parse_binding_expr


class _MacroPhase(Enum):
    IDLE = auto()
    OVERHEAD_TAP_DOWN = auto()
    OVERHEAD_GAP_UP = auto()
    OVERHEAD_HOLD_DOWN = auto()
    THRUST_ALT_LEAD = auto()
    THRUST_HOLD_DOWN = auto()


class CombatMacroEngine:
    """Tick-driven state machine for Exanima's timed overhead and thrust attacks.

    Never uses ``time.sleep``: every transition advances strictly via ``dt_s``
    inside the fixed-timestep loop and emits clean releases on cancellation.
    """

    def __init__(
        self,
        overhead_tap_ms: int,
        overhead_gap_ms: int,
        thrust_alt_lead_ms: int,
        thrust_modifier_vk: int,
    ) -> None:
        self.overhead_tap_s = overhead_tap_ms / 1000.0
        self.overhead_gap_s = overhead_gap_ms / 1000.0
        self.thrust_alt_lead_s = thrust_alt_lead_ms / 1000.0
        self.thrust_modifier_vk = thrust_modifier_vk

        self.phase = _MacroPhase.IDLE
        self._elapsed_s = 0.0
        self._prev_overhead = False
        self._prev_thrust = False
        self._holding_lmb = False
        self._holding_alt = False

    @property
    def is_busy(self) -> bool:
        return self.phase != _MacroPhase.IDLE

    def _set_lmb(self, dispatcher: InputDispatcher, down: bool) -> None:
        if down != self._holding_lmb:
            dispatcher.set_mouse_button("left", down)
            self._holding_lmb = down

    def _set_alt(self, dispatcher: InputDispatcher, down: bool) -> None:
        if down != self._holding_alt:
            dispatcher.set_key(self.thrust_modifier_vk, down)
            self._holding_alt = down

    def cancel(self, dispatcher: InputDispatcher) -> None:
        self._set_lmb(dispatcher, False)
        self._set_alt(dispatcher, False)
        self.phase = _MacroPhase.IDLE
        self._elapsed_s = 0.0
        self._prev_overhead = False
        self._prev_thrust = False

    def step(
        self,
        dispatcher: InputDispatcher,
        overhead_pressed: bool,
        thrust_pressed: bool,
        dt_s: float,
    ) -> bool:
        """Advance macro state for one tick.

        Returns True if the macro currently owns the primary LMB swing channel.
        """
        overhead_rising = overhead_pressed and not self._prev_overhead
        thrust_rising = thrust_pressed and not self._prev_thrust
        self._prev_overhead = overhead_pressed
        self._prev_thrust = thrust_pressed

        if self.phase == _MacroPhase.IDLE:
            if overhead_rising:
                self.phase = _MacroPhase.OVERHEAD_TAP_DOWN
                self._elapsed_s = 0.0
                self._set_lmb(dispatcher, True)
                return True
            if thrust_rising:
                self.phase = _MacroPhase.THRUST_ALT_LEAD
                self._elapsed_s = 0.0
                self._set_alt(dispatcher, True)
                return True
            return False

        self._elapsed_s += max(0.0, dt_s)

        if self.phase == _MacroPhase.OVERHEAD_TAP_DOWN:
            if self._elapsed_s >= self.overhead_tap_s:
                self._set_lmb(dispatcher, False)
                self._elapsed_s -= self.overhead_tap_s
                self.phase = _MacroPhase.OVERHEAD_GAP_UP
            return True

        if self.phase == _MacroPhase.OVERHEAD_GAP_UP:
            if not overhead_pressed:
                self.phase = _MacroPhase.IDLE
                return False
            if self._elapsed_s >= self.overhead_gap_s:
                self._set_lmb(dispatcher, True)
                self.phase = _MacroPhase.OVERHEAD_HOLD_DOWN
            return True

        if self.phase == _MacroPhase.OVERHEAD_HOLD_DOWN:
            if not overhead_pressed:
                self._set_lmb(dispatcher, False)
                self.phase = _MacroPhase.IDLE
                return False
            return True

        if self.phase == _MacroPhase.THRUST_ALT_LEAD:
            if not thrust_pressed:
                self._set_alt(dispatcher, False)
                self.phase = _MacroPhase.IDLE
                return False
            if self._elapsed_s >= self.thrust_alt_lead_s:
                self._set_lmb(dispatcher, True)
                self.phase = _MacroPhase.THRUST_HOLD_DOWN
            return True

        if self.phase == _MacroPhase.THRUST_HOLD_DOWN:
            if not thrust_pressed:
                self._set_lmb(dispatcher, False)
                self._set_alt(dispatcher, False)
                self.phase = _MacroPhase.IDLE
                return False
            return True

        return False


@dataclass(slots=True)
class _ParsedGameplayBindings:
    swing: BindingChord
    move_to_cursor: BindingChord
    overhead_strike: BindingChord
    thrust_strike: BindingChord
    toggle_combat: BindingChord
    crouch: BindingChord
    inventory: BindingChord
    center_camera: BindingChord
    camera_orbit_hold: BindingChord
    interact: BindingChord
    pause_menu: BindingChord
    quick_slot_1: BindingChord
    quick_slot_2: BindingChord
    suspend_chord: BindingChord


@dataclass(slots=True)
class _ParsedUiBindings:
    left_click: BindingChord
    right_click: BindingChord
    back: BindingChord
    scroll_up: BindingChord
    scroll_down: BindingChord
    exit_ui_mode: BindingChord


class ExanimaInputMapper:
    """Translates conditioned gamepad state into Exanima keyboard & mouse inputs."""

    def __init__(self, cfg: ControllerConfig) -> None:
        self.cfg = cfg
        self.left_stick = StickFilter(cfg.sticks.left)
        self.right_stick = StickFilter(cfg.sticks.right)
        self.left_trigger = SchmittTrigger(cfg.triggers.left)
        self.right_trigger = SchmittTrigger(cfg.triggers.right)
        self.dir8 = Direction8Hysteresis(
            cfg.movement.engage_threshold,
            cfg.movement.sector_hysteresis_deg,
        )
        self.cursor_accum = SubPixelAccumulator()

        keys = cfg.bindings.keys
        self.vk_up = resolve_vk(keys.move_up)
        self.vk_left = resolve_vk(keys.move_left)
        self.vk_down = resolve_vk(keys.move_down)
        self.vk_right = resolve_vk(keys.move_right)
        self.vk_toggle_combat = resolve_vk(keys.toggle_combat)
        self.vk_crouch = resolve_vk(keys.crouch)
        self.vk_inventory = resolve_vk(keys.inventory)
        self.vk_center_camera = resolve_vk(keys.center_camera)
        self.vk_thrust_mod = resolve_vk(keys.thrust_modifier)
        self.vk_pause = resolve_vk(keys.pause)
        self.vk_slot1 = resolve_vk(keys.quick_slot_1)
        self.vk_slot2 = resolve_vk(keys.quick_slot_2)

        gp = cfg.bindings.gameplay
        self.gp = _ParsedGameplayBindings(
            swing=parse_binding_expr(gp.swing),
            move_to_cursor=parse_binding_expr(gp.move_to_cursor),
            overhead_strike=parse_binding_expr(gp.overhead_strike),
            thrust_strike=parse_binding_expr(gp.thrust_strike),
            toggle_combat=parse_binding_expr(gp.toggle_combat),
            crouch=parse_binding_expr(gp.crouch),
            inventory=parse_binding_expr(gp.inventory),
            center_camera=parse_binding_expr(gp.center_camera),
            camera_orbit_hold=parse_binding_expr(gp.camera_orbit_hold),
            interact=parse_binding_expr(gp.interact),
            pause_menu=parse_binding_expr(gp.pause_menu),
            quick_slot_1=parse_binding_expr(gp.quick_slot_1),
            quick_slot_2=parse_binding_expr(gp.quick_slot_2),
            suspend_chord=parse_binding_expr(gp.suspend_chord),
        )

        ui = cfg.bindings.ui
        self.ui = _ParsedUiBindings(
            left_click=parse_binding_expr(ui.left_click),
            right_click=parse_binding_expr(ui.right_click),
            back=parse_binding_expr(ui.back),
            scroll_up=parse_binding_expr(ui.scroll_up),
            scroll_down=parse_binding_expr(ui.scroll_down),
            exit_ui_mode=parse_binding_expr(ui.exit_ui_mode),
        )

        self.macros = CombatMacroEngine(
            overhead_tap_ms=cfg.combat.overhead_tap_ms,
            overhead_gap_ms=cfg.combat.overhead_gap_ms,
            thrust_alt_lead_ms=cfg.combat.thrust_alt_lead_ms,
            thrust_modifier_vk=self.vk_thrust_mod,
        )

        self._prev_buttons: dict[str, bool] = {}
        self._crouch_latched = False
        self._last_mode: ControlMode | None = None
        self._was_connected: bool = False

    def is_chord_active(self, chord: BindingChord, state: GamepadState, lt: bool, rt: bool) -> bool:
        if chord.buttons and (state.buttons & chord.buttons) != chord.buttons:
            return False
        if "LT" in chord.triggers and not lt:
            return False
        if "RT" in chord.triggers and not rt:
            return False
        return True

    def _rising(self, name: str, active: bool) -> bool:
        prev = self._prev_buttons.get(name, False)
        self._prev_buttons[name] = active
        return active and not prev

    def reset(self, dispatcher: InputDispatcher) -> None:
        self.left_stick.reset()
        self.right_stick.reset()
        self.left_trigger.reset()
        self.right_trigger.reset()
        self.dir8.reset()
        self.cursor_accum.reset()
        self.macros.cancel(dispatcher)
        self._prev_buttons.clear()
        self._crouch_latched = False
        dispatcher.release_all()

    def _move_cursor_towards(
        self,
        dispatcher: InputDispatcher,
        window: WindowInfo,
        target_x: float,
        target_y: float,
    ) -> None:
        margin = self.cfg.cursor.client_margin_px
        left, top, right, bottom = window.client_rect
        min_x = left + margin
        max_x = max(min_x, right - margin)
        min_y = top + margin
        max_y = max(min_y, bottom - margin)

        clamped_x = clamp(target_x, min_x, max_x)
        clamped_y = clamp(target_y, min_y, max_y)

        if self.cfg.cursor.dispatch_mode == "absolute_virtual":
            dispatcher.move_mouse_absolute(int(round(clamped_x)), int(round(clamped_y)))
            return

        err_x = clamped_x - window.cursor_pos[0]
        err_y = clamped_y - window.cursor_pos[1]
        gain = self.cfg.cursor.servo_gain
        max_step = float(self.cfg.cursor.servo_max_step_px)
        step_x = clamp(err_x * gain, -max_step, max_step)
        step_y = clamp(err_y * gain, -max_step, max_step)
        ix, iy = self.cursor_accum.accumulate(step_x, step_y)
        if ix != 0 or iy != 0:
            dispatcher.move_mouse_relative(ix, iy)

    def _move_cursor_free(
        self,
        dispatcher: InputDispatcher,
        rx: float,
        ry: float,
        speed_px_per_sec: float,
        dt_s: float,
    ) -> None:
        if abs(rx) <= 1e-5 and abs(ry) <= 1e-5:
            return
        # Screen Y grows downward while stick +Y is up.
        ix, iy = self.cursor_accum.accumulate(
            rx * speed_px_per_sec * dt_s,
            -ry * speed_px_per_sec * dt_s,
        )
        if ix != 0 or iy != 0:
            dispatcher.move_mouse_relative(ix, iy)

    def apply(
        self,
        state: GamepadState,
        mode: ControlMode,
        window: WindowInfo,
        dispatcher: InputDispatcher,
        channels: OwnedChannelsConfig,
        dt_s: float,
    ) -> None:
        """Map one tick of controller state into Exanima inputs."""
        if mode.is_suspended or not state.connected:
            if self._last_mode != mode or (self._was_connected and not state.connected):
                self.reset(dispatcher)
            self._last_mode = mode
            self._was_connected = state.connected
            return

        if self._last_mode is not None and self._last_mode != mode and (
            self._last_mode == ControlMode.UI_CURSOR or mode == ControlMode.UI_CURSOR
        ):
            # Cleanly release held movement/combat inputs when toggling UI cursor mode.
            self.macros.cancel(dispatcher)
            dispatcher.release_all()
            self.cursor_accum.reset()

        self._last_mode = mode
        self._was_connected = True

        lt = self.left_trigger.update(state.left_trigger)
        rt = self.right_trigger.update(state.right_trigger)
        lx, ly = self.left_stick.process(state.left_x, state.left_y, dt_s)
        rx, ry = self.right_stick.process(state.right_x, state.right_y, dt_s)

        if mode == ControlMode.UI_CURSOR:
            self._apply_ui_mode(state, lt, rt, lx, ly, rx, ry, dispatcher, channels, dt_s)
        else:
            self._apply_gameplay_mode(state, mode, window, lt, rt, lx, ly, rx, ry, dispatcher, channels, dt_s)

    def _apply_ui_mode(
        self,
        state: GamepadState,
        lt: bool,
        rt: bool,
        lx: float,
        ly: float,
        rx: float,
        ry: float,
        dispatcher: InputDispatcher,
        channels: OwnedChannelsConfig,
        dt_s: float,
    ) -> None:
        if not channels.ui:
            return

        # Use whichever stick has greater deflection for smooth inventory/menu navigation.
        sx, sy = (rx, ry) if math.hypot(rx, ry) >= math.hypot(lx, ly) else (lx, ly)
        if channels.cursor:
            self._move_cursor_free(dispatcher, sx, sy, self.cfg.cursor.ui_speed_px_per_sec, dt_s)

        lmb = self.is_chord_active(self.ui.left_click, state, lt, rt)
        rmb = self.is_chord_active(self.ui.right_click, state, lt, rt)
        back = self.is_chord_active(self.ui.back, state, lt, rt)
        scroll_up = self.is_chord_active(self.ui.scroll_up, state, lt, rt)
        scroll_down = self.is_chord_active(self.ui.scroll_down, state, lt, rt)

        dispatcher.set_mouse_button("left", lmb)
        dispatcher.set_mouse_button("right", rmb)
        dispatcher.set_key(self.vk_pause, back)

        if self._rising("ui_scroll_up", scroll_up):
            dispatcher.scroll_wheel(120)
        if self._rising("ui_scroll_down", scroll_down):
            dispatcher.scroll_wheel(-120)

    def _apply_gameplay_mode(
        self,
        state: GamepadState,
        mode: ControlMode,
        window: WindowInfo,
        lt: bool,
        rt: bool,
        lx: float,
        ly: float,
        rx: float,
        ry: float,
        dispatcher: InputDispatcher,
        channels: OwnedChannelsConfig,
        dt_s: float,
    ) -> None:
        # 1. Camera orbit hold takes priority over weapon aiming while held.
        orbit_hold = channels.camera and self.is_chord_active(self.gp.camera_orbit_hold, state, lt, rt)
        dispatcher.set_mouse_button("middle", orbit_hold)

        center_cam = channels.camera and self.is_chord_active(self.gp.center_camera, state, lt, rt)
        dispatcher.set_key(self.vk_center_camera, center_cam)

        if orbit_hold:
            if channels.cursor:
                self._move_cursor_free(
                    dispatcher,
                    rx,
                    0.0,
                    self.cfg.combat.camera_orbit_speed_px_per_sec,
                    dt_s,
                )
        elif channels.cursor:
            if mode == ControlMode.GAMEPLAY_COMBAT and self.cfg.cursor.combat_mode == "orbital_tether":
                rmag = math.hypot(rx, ry)
                if rmag > 1e-4:
                    cx, cy = window.client_center
                    cx += self.cfg.cursor.center_offset_x_px
                    cy += self.cfg.cursor.center_offset_y_px
                    target_x = cx + rx * self.cfg.cursor.orbit_radius_x_px
                    target_y = cy - ry * self.cfg.cursor.orbit_radius_y_px
                    self._move_cursor_towards(dispatcher, window, target_x, target_y)
            else:
                self._move_cursor_free(dispatcher, rx, ry, self.cfg.cursor.free_speed_px_per_sec, dt_s)

        # 2. Movement channel (WASD 8-way or exploration cursor-guided walk/run).
        move_to_cursor = self.is_chord_active(self.gp.move_to_cursor, state, lt, rt)
        cursor_guided_active = (
            channels.movement
            and self.cfg.movement.mode == "cursor_guided"
            and mode == ControlMode.GAMEPLAY_EXPLORATION
            and math.hypot(lx, ly) >= self.cfg.movement.engage_threshold
        )

        if channels.movement:
            if cursor_guided_active:
                for vk in (self.vk_up, self.vk_left, self.vk_down, self.vk_right):
                    dispatcher.set_key(vk, False)
                cx, cy = window.client_center
                lmag = clamp(math.hypot(lx, ly), 0.0, 1.0)
                walk_r = float(self.cfg.movement.walk_radius_px)
                run_r = float(self.cfg.movement.run_radius_px)
                if lmag >= self.cfg.movement.sprint_threshold:
                    radius = run_r
                else:
                    t = clamp(
                        (lmag - self.cfg.movement.engage_threshold)
                        / max(1e-4, self.cfg.movement.sprint_threshold - self.cfg.movement.engage_threshold),
                        0.0,
                        1.0,
                    )
                    radius = walk_r + t * (run_r - walk_r)
                nx, ny = lx / lmag, ly / lmag
                self._move_cursor_towards(dispatcher, window, cx + nx * radius, cy - ny * radius)
            else:
                up, left, down, right = self.dir8.update(lx, ly)
                dispatcher.set_key(self.vk_up, up)
                dispatcher.set_key(self.vk_left, left)
                dispatcher.set_key(self.vk_down, down)
                dispatcher.set_key(self.vk_right, right)

        # 3. Combat & discrete actions.
        if channels.combat:
            overhead = self.is_chord_active(self.gp.overhead_strike, state, lt, rt)
            thrust = self.is_chord_active(self.gp.thrust_strike, state, lt, rt)
            macro_owns_lmb = self.macros.step(dispatcher, overhead, thrust, dt_s)

            if not macro_owns_lmb:
                swing = self.is_chord_active(self.gp.swing, state, lt, rt)
                interact = self.is_chord_active(self.gp.interact, state, lt, rt)
                dispatcher.set_mouse_button("left", swing or interact)

            dispatcher.set_mouse_button("right", move_to_cursor or cursor_guided_active)

            crouch_btn = self.is_chord_active(self.gp.crouch, state, lt, rt)
            if self.cfg.combat.crouch_toggle:
                if self._rising("crouch", crouch_btn):
                    self._crouch_latched = not self._crouch_latched
                dispatcher.set_key(self.vk_crouch, self._crouch_latched)
            else:
                dispatcher.set_key(self.vk_crouch, crouch_btn)

            dispatcher.set_key(self.vk_toggle_combat, self.is_chord_active(self.gp.toggle_combat, state, lt, rt))
            dispatcher.set_key(self.vk_inventory, self.is_chord_active(self.gp.inventory, state, lt, rt))
            dispatcher.set_key(self.vk_pause, self.is_chord_active(self.gp.pause_menu, state, lt, rt))
            dispatcher.set_key(self.vk_slot1, self.is_chord_active(self.gp.quick_slot_1, state, lt, rt))
            dispatcher.set_key(self.vk_slot2, self.is_chord_active(self.gp.quick_slot_2, state, lt, rt))
        elif channels.movement:
            # Movement channel alone may still need RMB when cursor-guided movement is active.
            dispatcher.set_mouse_button("right", move_to_cursor or cursor_guided_active)
