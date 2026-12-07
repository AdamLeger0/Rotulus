#include "rotulus_engine.h"

#include <algorithm>
#include <cmath>

namespace rotulus {

namespace {

constexpr float kPi = 3.14159265358979323846f;
constexpr float kPulseDurationMs = 35.0f;
constexpr uint64_t kChordHoldGraceMs = 95;

bool IsExtendedVk(uint16_t vk) {
    switch (vk) {
        case 0x21:  // PRIOR
        case 0x22:  // NEXT
        case 0x23:  // END
        case 0x24:  // HOME
        case 0x25:  // LEFT
        case 0x26:  // UP
        case 0x27:  // RIGHT
        case 0x28:  // DOWN
        case 0x2D:  // INSERT
        case 0x2E:  // DELETE
        case 0x5B:  // LWIN
        case 0x5C:  // RWIN
        case 0xA3:  // RCONTROL
        case 0xA5:  // RMENU
            return true;
        default:
            return false;
    }
}

float WrapAngleDeltaDeg(float a, float b) {
    float diff = std::fmod(a - b + 540.0f, 360.0f) - 180.0f;
    return std::fabs(diff);
}

void ConditionStick(float x, float y, float deadzone, float& out_x, float& out_y, float& out_mag) {
    const float raw_mag = std::hypot(x, y);
    if (raw_mag <= deadzone || deadzone >= 0.999f) {
        out_x = 0.0f;
        out_y = 0.0f;
        out_mag = 0.0f;
        return;
    }
    const float norm = std::min(1.0f, (raw_mag - deadzone) / (1.0f - deadzone));
    const float scale = norm / raw_mag;
    out_x = x * scale;
    out_y = y * scale;
    out_mag = norm;
}

}  // namespace

POINT ClampPointToClientRect(const RECT& client_rect, int margin_px, POINT pt) {
    if (client_rect.right <= client_rect.left || client_rect.bottom <= client_rect.top) {
        return pt;
    }
    const int margin = std::max(0, margin_px);
    const long min_x = std::min(client_rect.right - 1, client_rect.left + margin);
    const long max_x = std::max(min_x, (client_rect.right - 1) - margin);
    const long min_y = std::min(client_rect.bottom - 1, client_rect.top + margin);
    const long max_y = std::max(min_y, (client_rect.bottom - 1) - margin);
    return {
        std::clamp(pt.x, min_x, max_x),
        std::clamp(pt.y, min_y, max_y),
    };
}

// ---------------------------------------------------------------------------
// Win32InputSink
// ---------------------------------------------------------------------------
Win32InputSink::Win32InputSink() {
    queue_.reserve(64);
}

void Win32InputSink::SetClampRect(bool enabled, const RECT& client_rect, const POINT& cursor_pos, int margin_px) {
    clamp_enabled_ = enabled;
    client_rect_ = client_rect;
    cursor_pos_ = cursor_pos;
    margin_px_ = margin_px;
}

void Win32InputSink::SetKey(uint16_t vk, bool down) {
    if (vk == 0 || vk >= 255) return;
    if (key_down_[vk] == down) return;
    key_down_[vk] = down;

    INPUT ev = {};
    ev.type = INPUT_KEYBOARD;
    ev.ki.dwExtraInfo = kRotulusExtraInfo;

    const UINT scan = MapVirtualKeyW(vk, MAPVK_VK_TO_VSC);
    if (scan != 0) {
        ev.ki.wScan = static_cast<WORD>(scan);
        ev.ki.dwFlags = KEYEVENTF_SCANCODE;
        if (IsExtendedVk(vk)) {
            ev.ki.dwFlags |= KEYEVENTF_EXTENDEDKEY;
        }
    } else {
        ev.ki.wVk = vk;
    }
    if (!down) {
        ev.ki.dwFlags |= KEYEVENTF_KEYUP;
    }
    queue_.push_back(ev);
}

void Win32InputSink::SetMouseButton(uint16_t mouse_code, bool down) {
    if (mouse_code < kOutMouseLeft || mouse_code > kOutMouseX2) return;
    const size_t idx = static_cast<size_t>(mouse_code - kOutMouseLeft);
    if (mouse_down_[idx] == down) return;
    mouse_down_[idx] = down;

    INPUT ev = {};
    ev.type = INPUT_MOUSE;
    ev.mi.dwExtraInfo = kRotulusExtraInfo;
    switch (mouse_code) {
        case kOutMouseLeft:
            ev.mi.dwFlags = down ? MOUSEEVENTF_LEFTDOWN : MOUSEEVENTF_LEFTUP;
            break;
        case kOutMouseRight:
            ev.mi.dwFlags = down ? MOUSEEVENTF_RIGHTDOWN : MOUSEEVENTF_RIGHTUP;
            break;
        case kOutMouseMiddle:
            ev.mi.dwFlags = down ? MOUSEEVENTF_MIDDLEDOWN : MOUSEEVENTF_MIDDLEUP;
            break;
        case kOutMouseX1:
            ev.mi.dwFlags = down ? MOUSEEVENTF_XDOWN : MOUSEEVENTF_XUP;
            ev.mi.mouseData = XBUTTON1;
            break;
        case kOutMouseX2:
            ev.mi.dwFlags = down ? MOUSEEVENTF_XDOWN : MOUSEEVENTF_XUP;
            ev.mi.mouseData = XBUTTON2;
            break;
        default:
            return;
    }
    queue_.push_back(ev);
}

void Win32InputSink::MoveCursorRelative(int dx, int dy) {
    if (dx == 0 && dy == 0) return;

    if (clamp_enabled_ && client_rect_.right > client_rect_.left && client_rect_.bottom > client_rect_.top) {
        const POINT raw_next = {
            cursor_pos_.x + static_cast<long>(dx),
            cursor_pos_.y + static_cast<long>(dy),
        };
        const POINT clamped = ClampPointToClientRect(client_rect_, margin_px_, raw_next);
        dx = static_cast<int>(clamped.x - cursor_pos_.x);
        dy = static_cast<int>(clamped.y - cursor_pos_.y);
        cursor_pos_ = clamped;
        if (dx == 0 && dy == 0) return;
    }

    INPUT ev = {};
    ev.type = INPUT_MOUSE;
    ev.mi.dx = dx;
    ev.mi.dy = dy;
    ev.mi.dwFlags = MOUSEEVENTF_MOVE;
    ev.mi.dwExtraInfo = kRotulusExtraInfo;
    queue_.push_back(ev);
}

void Win32InputSink::Flush() {
    if (queue_.empty()) return;
    SendInput(static_cast<UINT>(queue_.size()), queue_.data(), sizeof(INPUT));
    queue_.clear();
}

void Win32InputSink::ReleaseAll() {
    for (uint16_t vk = 1; vk < 255; ++vk) {
        if (key_down_[vk]) {
            SetKey(vk, false);
        }
    }
    for (uint16_t mc = kOutMouseLeft; mc <= kOutMouseX2; ++mc) {
        if (mouse_down_[mc - kOutMouseLeft]) {
            SetMouseButton(mc, false);
        }
    }
    Flush();
}

// ---------------------------------------------------------------------------
// RotulusEngine
// ---------------------------------------------------------------------------
RotulusEngine::RotulusEngine(
    IInputSink& sink,
    ToggleCallback on_toggle,
    FreeCursorCallback on_free_cursor,
    ICameraAlignmentBridge* alignment_bridge)
    : sink_(sink),
      on_toggle_(std::move(on_toggle)),
      on_free_cursor_(std::move(on_free_cursor)),
      alignment_bridge_(alignment_bridge),
      cfg_(RotulusConfig::Defaults()) {
    paused_ = !cfg_.enabled;
    manual_free_cursor_ = cfg_.start_in_free_cursor;
}

void RotulusEngine::SetConfig(const RotulusConfig& cfg) {
    const bool start_free_changed = (cfg.start_in_free_cursor != cfg_.start_in_free_cursor);
    cfg_ = cfg;
    if (start_free_changed) {
        manual_free_cursor_ = cfg_.start_in_free_cursor;
    }
    if (!cfg_.enabled && !paused_) {
        paused_ = true;
        ResetRuntimeAndRelease();
    } else if (cfg_.enabled && paused_) {
        paused_ = false;
    }
}

void RotulusEngine::SetPaused(bool paused, bool notify) {
    if (paused_ == paused) return;
    paused_ = paused;
    if (paused_) {
        ResetRuntimeAndRelease();
    } else {
        latched_ = false;
        rest_since_ms_ = 0;
    }
    if (notify && on_toggle_) {
        on_toggle_(!paused_);
    }
}

void RotulusEngine::SetFreeCursorMode(bool enabled, bool notify) {
    if (manual_free_cursor_ == enabled) return;
    manual_free_cursor_ = enabled;
    smooth_rx_ = 0.0f;
    smooth_ry_ = 0.0f;
    accum_x_ = 0.0f;
    accum_y_ = 0.0f;
    gameplay_aim_settle_ms_left_ = 0.0f;
    if (notify && on_free_cursor_) {
        on_free_cursor_(IsFreeCursorMode());
    }
}

void RotulusEngine::SetAlignmentBridge(ICameraAlignmentBridge* bridge) {
    alignment_bridge_ = bridge;
    has_alignment_state_ = false;
    last_camera_aligned_ = false;
    auto_ui_free_cursor_ = false;
}

void RotulusEngine::MarkDesiredOutput(uint16_t output_code, bool down) {
    if (!down || output_code == kOutNone) return;
    if (output_code >= kOutMouseLeft && output_code <= kOutMouseX2) {
        desired_mouse_[output_code - kOutMouseLeft] = true;
    } else if (output_code < 255) {
        desired_keys_[output_code] = true;
    }
}

void RotulusEngine::CommitDesiredOutputs() {
    for (uint16_t vk = 1; vk < 255; ++vk) {
        sink_.SetKey(vk, desired_keys_[vk]);
    }
    for (uint16_t mc = kOutMouseLeft; mc <= kOutMouseX2; ++mc) {
        sink_.SetMouseButton(mc, desired_mouse_[mc - kOutMouseLeft]);
    }
}

void RotulusEngine::ResetRuntimeAndRelease() {
    latched_ = false;
    rest_since_ms_ = 0;
    prev_sector_ = -1;
    smooth_rx_ = 0.0f;
    smooth_ry_ = 0.0f;
    accum_x_ = 0.0f;
    accum_y_ = 0.0f;
    gameplay_aim_settle_ms_left_ = 0.0f;
    prev_free_cursor_key_ = false;
    prev_free_cursor_combo_ = false;
    free_cursor_suppress_mask_ = 0;
    prev_align_btn_ = false;
    suppress_align_key_fallback_ = false;
    has_alignment_state_ = false;
    last_camera_aligned_ = false;
    auto_ui_free_cursor_ = false;
    lt_pressed_ = false;
    rt_pressed_ = false;
    desired_keys_.fill(false);
    desired_mouse_.fill(false);
    for (auto& act : actions_) {
        act.prev_input = false;
        act.output_down = false;
        act.toggle_state = false;
        act.pulse_ms_left = 0.0f;
    }
    sink_.ReleaseAll();
}

void RotulusEngine::UpdateToggleState(
    const GamepadState& gp, bool is_focused, bool toggle_key_down, uint64_t now_ms) {
    const bool key_edge = is_focused && toggle_key_down && !prev_toggle_key_;
    prev_toggle_key_ = is_focused && toggle_key_down;

    bool chord_edge = false;
    const bool back_now = gp.connected && ((gp.buttons & kBtnBack) != 0);
    const bool start_now = gp.connected && ((gp.buttons & kBtnStart) != 0);

    if (cfg_.toggle_chord_back_start && gp.connected) {
        if (back_now && !prev_back_) {
            back_down_ms_ = now_ms;
            back_pending_tap_ = true;
        }
        if (start_now && !prev_start_) {
            start_down_ms_ = now_ms;
            start_pending_tap_ = true;
        }

        if (back_now && start_now) {
            if (!chord_triggered_) {
                chord_triggered_ = true;
                chord_edge = true;
            }
            back_pending_tap_ = false;
            start_pending_tap_ = false;
            suppress_back_until_up_ = true;
            suppress_start_until_up_ = true;
        }
        if (!back_now) {
            suppress_back_until_up_ = false;
        }
        if (!start_now) {
            suppress_start_until_up_ = false;
        }
        if (!back_now && !start_now) {
            chord_triggered_ = false;
        }
    } else {
        chord_triggered_ = false;
        back_pending_tap_ = false;
        start_pending_tap_ = false;
        suppress_back_until_up_ = false;
        suppress_start_until_up_ = false;
    }
    prev_back_ = back_now;
    prev_start_ = start_now;

    if (key_edge || chord_edge) {
        SetPaused(!paused_, true);
    }
}

void RotulusEngine::UpdateFreeCursorToggle(
    const GamepadState& gp, bool is_focused, bool free_cursor_key_down) {
    const bool key_edge = is_focused && free_cursor_key_down && !prev_free_cursor_key_;
    prev_free_cursor_key_ = is_focused && free_cursor_key_down;

    const uint32_t combo_mask = cfg_.free_cursor_toggle_buttons;
    const bool combo_now =
        gp.connected && (combo_mask != 0u) && ((gp.buttons & combo_mask) == combo_mask);
    const bool combo_edge = combo_now && !prev_free_cursor_combo_;
    prev_free_cursor_combo_ = combo_now;

    if (!gp.connected) {
        free_cursor_suppress_mask_ = 0;
    } else {
        free_cursor_suppress_mask_ &= gp.buttons;
    }

    if (combo_edge) {
        free_cursor_suppress_mask_ |= combo_mask;
        if ((combo_mask & kBtnBack) != 0u) {
            back_pending_tap_ = false;
            suppress_back_until_up_ = true;
        }
        if ((combo_mask & kBtnStart) != 0u) {
            start_pending_tap_ = false;
            suppress_start_until_up_ = true;
        }
    }

    if (key_edge || combo_edge) {
        SetFreeCursorMode(!manual_free_cursor_, true);
    }
}

void RotulusEngine::UpdateAlignmentBridge(const GamepadState& gp) {
    const bool align_now = gp.connected && ((gp.buttons & kBtnRB) != 0);
    const bool align_rising = align_now && !prev_align_btn_;
    prev_align_btn_ = align_now;
    suppress_align_key_fallback_ = false;

    if (!alignment_bridge_ || !alignment_bridge_->IsAvailable()) {
        auto_ui_free_cursor_ = false;
        has_alignment_state_ = false;
        last_camera_aligned_ = false;
        return;
    }

    bool ui_open = false;
    if (alignment_bridge_->IsUiOrMenuOpen(ui_open)) {
        auto_ui_free_cursor_ = ui_open;
    } else {
        auto_ui_free_cursor_ = false;
    }

    bool aligned = false;
    if (alignment_bridge_->ReadCameraAligned(aligned)) {
        if (!has_alignment_state_ || aligned != last_camera_aligned_) {
            has_alignment_state_ = true;
            last_camera_aligned_ = aligned;
            CharacterFacingState facing;
            if (alignment_bridge_->ReadCharacterFacing(facing)) {
                alignment_bridge_->SyncFacingToCameraAlignment(aligned, facing);
            }
        }
    }

    if (cfg_.direct_camera_tie && !IsFreeCursorMode()) {
        if (align_rising) {
            alignment_bridge_->RequestOneShotCameraAlign();
        }
        if (align_now) {
            suppress_align_key_fallback_ = true;
        }
    }
}

void RotulusEngine::UpdateLeftStickMovement(const GamepadState& gp) {
    const float dz = cfg_.left_deadzone_pct / 100.0f;
    const float thresh = cfg_.move_threshold_pct / 100.0f;

    float cx = 0.0f, cy = 0.0f, mag = 0.0f;
    ConditionStick(gp.lx, gp.ly, dz, cx, cy, mag);

    int sector = -1;
    if (mag >= thresh) {
        float deg = std::atan2(cy, cx) * (180.0f / kPi);
        if (deg < 0.0f) deg += 360.0f;

        if (prev_sector_ >= 0) {
            const float prev_center = static_cast<float>(prev_sector_) * 45.0f;
            if (WrapAngleDeltaDeg(deg, prev_center) <= (22.5f + cfg_.sector_hysteresis_deg)) {
                sector = prev_sector_;
            }
        }
        if (sector < 0) {
            sector = static_cast<int>(std::fmod(deg + 22.5f, 360.0f) / 45.0f) & 7;
        }
    }
    prev_sector_ = sector;

    const bool fwd   = (sector == 1 || sector == 2 || sector == 3);
    const bool left  = (sector == 3 || sector == 4 || sector == 5);
    const bool back  = (sector == 5 || sector == 6 || sector == 7);
    const bool right = (sector == 7 || sector == 0 || sector == 1);

    MarkDesiredOutput(cfg_.bindings[kActMoveForward].output_code, fwd);
    MarkDesiredOutput(cfg_.bindings[kActMoveLeft].output_code, left);
    MarkDesiredOutput(cfg_.bindings[kActMoveBack].output_code, back);
    MarkDesiredOutput(cfg_.bindings[kActMoveRight].output_code, right);
}

void RotulusEngine::UpdateRightStickCursor(
    const GamepadState& gp, const RECT& client_rect, const POINT& cursor_pos, float dt_s) {
    const float dz = cfg_.right_deadzone_pct / 100.0f;
    float cx = 0.0f, cy = 0.0f, mag = 0.0f;
    ConditionStick(gp.rx, gp.ry, dz, cx, cy, mag);

    float target_x = 0.0f;
    float target_y = 0.0f;
    if (mag > 0.0f) {
        const float curved = std::pow(mag, cfg_.cursor_curve);
        const float dir_x = cx / mag;
        const float dir_y = cy / mag;
        target_x = dir_x * curved;
        target_y = (cfg_.invert_y ? -dir_y : dir_y) * curved;
    }

    if (cfg_.cursor_smoothing_ms > 0.0f && dt_s > 0.0f) {
        const float tau_s = cfg_.cursor_smoothing_ms / 1000.0f;
        const float alpha = 1.0f - std::exp(-dt_s / tau_s);
        smooth_rx_ += (target_x - smooth_rx_) * alpha;
        smooth_ry_ += (target_y - smooth_ry_) * alpha;
        if (mag == 0.0f && std::fabs(smooth_rx_) < 1e-3f && std::fabs(smooth_ry_) < 1e-3f) {
            smooth_rx_ = 0.0f;
            smooth_ry_ = 0.0f;
        }
    } else {
        smooth_rx_ = target_x;
        smooth_ry_ = target_y;
    }

    const bool bridge_available = (alignment_bridge_ && alignment_bridge_->IsAvailable());
    const bool use_direct_3p_camera =
        cfg_.direct_camera_tie &&
        !IsFreeCursorMode() &&
        bridge_available &&
        (cfg_.locked_camera_align_code != kOutMouseMiddle);

    if (use_direct_3p_camera) {
        alignment_bridge_->SetCameraOrbitInput(
            smooth_rx_, cfg_.camera_yaw_speed_deg, cfg_.invert_camera_x);

        const float dt_ms = dt_s * 1000.0f;
        if (mag > 0.0f || rt_pressed_) {
            gameplay_aim_settle_ms_left_ = 160.0f;
        } else if (gameplay_aim_settle_ms_left_ > 0.0f) {
            gameplay_aim_settle_ms_left_ = std::max(0.0f, gameplay_aim_settle_ms_left_ - dt_ms);
        }

        if (gameplay_aim_settle_ms_left_ > 0.0f &&
            client_rect.right > client_rect.left &&
            client_rect.bottom > client_rect.top) {
            const long center_x = (client_rect.left + client_rect.right) / 2;
            const long center_y = (client_rect.top + client_rect.bottom) / 2;
            const long swing_lead_x = rt_pressed_ ? static_cast<long>(std::lround(smooth_rx_ * 160.0f)) : 0;
            const long aim_y_offset = static_cast<long>(std::lround(smooth_ry_ * 120.0f));
            const POINT raw_goal{
                center_x + swing_lead_x,
                (center_y - cfg_.locked_forward_offset_px) - aim_y_offset,
            };
            const POINT goal = ClampPointToClientRect(client_rect, cfg_.client_margin_px, raw_goal);
            const long err_x = goal.x - cursor_pos.x;
            const long err_y = goal.y - cursor_pos.y;
            if (std::abs(err_x) <= 2 && std::abs(err_y) <= 2) {
                if (mag == 0.0f && !rt_pressed_) {
                    gameplay_aim_settle_ms_left_ = 0.0f;
                }
                return;
            }

            int step_x = std::clamp(
                static_cast<int>(std::lround(static_cast<float>(err_x) * cfg_.locked_servo_gain)),
                -cfg_.locked_servo_max_step_px,
                cfg_.locked_servo_max_step_px);
            int step_y = std::clamp(
                static_cast<int>(std::lround(static_cast<float>(err_y) * cfg_.locked_servo_gain)),
                -cfg_.locked_servo_max_step_px,
                cfg_.locked_servo_max_step_px);
            if (step_x == 0 && std::abs(err_x) > 2) step_x = (err_x > 0) ? 1 : -1;
            if (step_y == 0 && std::abs(err_y) > 2) step_y = (err_y > 0) ? 1 : -1;
            if (step_x != 0 || step_y != 0) {
                sink_.MoveCursorRelative(step_x, step_y);
            }
        }
        return;
    }

    if (bridge_available) {
        alignment_bridge_->SetCameraOrbitInput(
            0.0f, cfg_.camera_yaw_speed_deg, cfg_.invert_camera_x);
    }
    gameplay_aim_settle_ms_left_ = 0.0f;

    const bool use_mmb_orbit =
        cfg_.locked_camera_mode &&
        !IsFreeCursorMode() &&
        (cfg_.locked_camera_align_code == kOutMouseMiddle) &&
        (std::fabs(smooth_rx_) > cfg_.camera_turn_threshold);

    if (use_mmb_orbit) {
        MarkDesiredOutput(kOutMouseMiddle, true);
        accum_x_ += smooth_rx_ * cfg_.cursor_speed * dt_s;
        const int dx = static_cast<int>(accum_x_);
        accum_x_ -= static_cast<float>(dx);
        if (dx != 0) {
            sink_.MoveCursorRelative(dx, 0);
        }
        return;
    }

    accum_x_ += smooth_rx_ * cfg_.cursor_speed * dt_s;
    accum_y_ += -smooth_ry_ * cfg_.cursor_speed * dt_s;  // Screen Y+ is down

    const int dx = static_cast<int>(accum_x_);
    const int dy = static_cast<int>(accum_y_);
    accum_x_ -= static_cast<float>(dx);
    accum_y_ -= static_cast<float>(dy);

    if (dx != 0 || dy != 0) {
        sink_.MoveCursorRelative(dx, dy);
    }
}

void RotulusEngine::UpdateActionBindings(const GamepadState& gp, uint64_t now_ms, float dt_s) {
    const uint32_t active_buttons = gp.buttons & ~free_cursor_suppress_mask_;
    const bool back_raw = (active_buttons & kBtnBack) != 0;
    const bool start_raw = (active_buttons & kBtnStart) != 0;
    bool back_ready = false;
    bool start_ready = false;
    if (!cfg_.toggle_chord_back_start) {
        back_ready = back_raw;
        start_ready = start_raw;
    } else {
        if (back_raw && !suppress_back_until_up_ && (now_ms - back_down_ms_) >= kChordHoldGraceMs) {
            back_ready = true;
            back_pending_tap_ = false;
        } else if (!back_raw && back_pending_tap_) {
            back_ready = true;
            back_pending_tap_ = false;
        }
        if (start_raw && !suppress_start_until_up_ && (now_ms - start_down_ms_) >= kChordHoldGraceMs) {
            start_ready = true;
            start_pending_tap_ = false;
        } else if (!start_raw && start_pending_tap_) {
            start_ready = true;
            start_pending_tap_ = false;
        }
    }

    bool inputs[kActionCount] = {};
    inputs[kActRightTrigger]  = rt_pressed_;
    inputs[kActLeftTrigger]   = lt_pressed_;
    inputs[kActRightShoulder] = ((active_buttons & kBtnRB) != 0) && !suppress_align_key_fallback_;
    inputs[kActLeftShoulder]  = (active_buttons & kBtnLB) != 0;
    inputs[kActWest]          = (active_buttons & kBtnX) != 0;
    inputs[kActSouth]         = (active_buttons & kBtnA) != 0;
    inputs[kActNorth]         = (active_buttons & kBtnY) != 0;
    inputs[kActEast]          = (active_buttons & kBtnB) != 0;
    inputs[kActDpadUp]        = (active_buttons & kBtnDpadUp) != 0;
    inputs[kActDpadDown]      = (active_buttons & kBtnDpadDown) != 0;
    inputs[kActDpadLeft]      = (active_buttons & kBtnDpadLeft) != 0;
    inputs[kActDpadRight]     = (active_buttons & kBtnDpadRight) != 0;
    inputs[kActLeftStick]     = (active_buttons & kBtnLeftThumb) != 0;
    inputs[kActRightStick]    = (active_buttons & kBtnRightThumb) != 0;
    inputs[kActBack]          = back_ready;
    inputs[kActStart]         = start_ready;

    const float dt_ms = dt_s * 1000.0f;
    for (size_t i = kActRightTrigger; i < kActionCount; ++i) {
        const ActionBinding& bind = cfg_.bindings[i];
        ActionRuntime& rt = actions_[i];
        const bool cur = inputs[i];
        const bool rising = cur && !rt.prev_input;

        if (bind.output_code == kOutNone) {
            rt.prev_input = cur;
            continue;
        }

        switch (bind.mode) {
            case ActionMode::Hold: {
                rt.output_down = cur;
                break;
            }
            case ActionMode::Pulse: {
                if (rising) {
                    rt.pulse_ms_left = kPulseDurationMs;
                    rt.output_down = true;
                } else if (rt.output_down) {
                    rt.pulse_ms_left -= dt_ms;
                    if (rt.pulse_ms_left <= 0.0f) {
                        rt.pulse_ms_left = 0.0f;
                        rt.output_down = false;
                    }
                }
                break;
            }
            case ActionMode::Toggle: {
                if (rising) {
                    rt.toggle_state = !rt.toggle_state;
                    rt.output_down = rt.toggle_state;
                }
                break;
            }
        }
        MarkDesiredOutput(bind.output_code, rt.output_down);
        rt.prev_input = cur;
    }
}

void RotulusEngine::Tick(
    const GamepadState& gp,
    bool is_focused,
    bool toggle_key_down,
    const RECT& client_rect,
    const POINT& cursor_pos,
    uint64_t now_ms,
    float dt_s,
    bool free_cursor_key_down) {
    UpdateToggleState(gp, is_focused, toggle_key_down, now_ms);

    if (paused_ || !is_focused || !gp.connected) {
        if (alignment_bridge_ && alignment_bridge_->IsAvailable()) {
            alignment_bridge_->SetCameraOrbitInput(
                0.0f, cfg_.camera_yaw_speed_deg, cfg_.invert_camera_x);
            alignment_bridge_->SetRuntimeTieState(
                cfg_.direct_camera_tie,
                cfg_.direct_camera_tie_continuous,
                true,
                IsFreeCursorMode(),
                false,
                cfg_.direct_tie_deadzone_deg);
        }
        ResetRuntimeAndRelease();
        return;
    }

    if (!latched_) {
        const bool at_rest =
            std::fabs(gp.lx) < 0.25f &&
            std::fabs(gp.ly) < 0.25f &&
            std::fabs(gp.rx) < 0.25f &&
            std::fabs(gp.ry) < 0.25f &&
            gp.left_trigger < 0.25f &&
            gp.right_trigger < 0.25f &&
            gp.buttons == 0;
        if (at_rest) {
            if (rest_since_ms_ == 0) {
                rest_since_ms_ = now_ms;
            }
            if ((now_ms - rest_since_ms_) >= static_cast<uint64_t>(cfg_.auto_connect_rest_ms)) {
                latched_ = true;
            }
        } else {
            rest_since_ms_ = 0;
        }
        if (!latched_) {
            return;
        }
    }

    UpdateFreeCursorToggle(gp, is_focused, free_cursor_key_down);
    UpdateAlignmentBridge(gp);
    desired_keys_.fill(false);
    desired_mouse_.fill(false);

    const float trig_on = cfg_.trigger_threshold_pct / 100.0f;
    const float trig_off = cfg_.trigger_release_pct / 100.0f;
    lt_pressed_ = lt_pressed_ ? (gp.left_trigger > trig_off) : (gp.left_trigger >= trig_on);
    rt_pressed_ = rt_pressed_ ? (gp.right_trigger > trig_off) : (gp.right_trigger >= trig_on);

    UpdateLeftStickMovement(gp);
    UpdateRightStickCursor(gp, client_rect, cursor_pos, dt_s);
    UpdateActionBindings(gp, now_ms, dt_s);
    if (alignment_bridge_ && alignment_bridge_->IsAvailable()) {
        const bool manual_orbit_held =
            ((gp.buttons & (kBtnDpadLeft | kBtnDpadRight)) != 0) ||
            desired_mouse_[kOutMouseMiddle - kOutMouseLeft];
        alignment_bridge_->SetRuntimeTieState(
            cfg_.direct_camera_tie,
            cfg_.direct_camera_tie_continuous,
            paused_,
            IsFreeCursorMode(),
            manual_orbit_held,
            cfg_.direct_tie_deadzone_deg);
    }
    CommitDesiredOutputs();
    sink_.Flush();
}

}  // namespace rotulus
