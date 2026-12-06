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
        const long min_x = std::min(client_rect_.right - 1, client_rect_.left + margin_px_);
        const long max_x = std::max(min_x, client_rect_.right - margin_px_);
        const long min_y = std::min(client_rect_.bottom - 1, client_rect_.top + margin_px_);
        const long max_y = std::max(min_y, client_rect_.bottom - margin_px_);

        const long next_x = std::clamp(cursor_pos_.x + static_cast<long>(dx), min_x, max_x);
        const long next_y = std::clamp(cursor_pos_.y + static_cast<long>(dy), min_y, max_y);
        dx = static_cast<int>(next_x - cursor_pos_.x);
        dy = static_cast<int>(next_y - cursor_pos_.y);
        cursor_pos_.x = next_x;
        cursor_pos_.y = next_y;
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
RotulusEngine::RotulusEngine(IInputSink& sink, ToggleCallback on_toggle, FreelookCallback on_freelook)
    : sink_(sink),
      on_toggle_(std::move(on_toggle)),
      on_freelook_(std::move(on_freelook)),
      cfg_(RotulusConfig::Defaults()) {
    paused_ = !cfg_.enabled;
}

void RotulusEngine::SetConfig(const RotulusConfig& cfg) {
    cfg_ = cfg;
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
    prev_r3_ = false;
    locked_cursor_needs_recenter_ = false;
    locked_align_hold_ms_ = 0.0f;
    locked_recenter_ms_left_ = 0.0f;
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

void RotulusEngine::UpdateFreelookToggle(const GamepadState& gp) {
    if (!cfg_.locked_camera_mode || !cfg_.right_stick_freelook_toggle || !gp.connected) {
        prev_r3_ = false;
        return;
    }
    const bool r3_now = (gp.buttons & kBtnRightThumb) != 0;
    if (r3_now && !prev_r3_) {
        freelook_ = !freelook_;
        smooth_rx_ = 0.0f;
        smooth_ry_ = 0.0f;
        accum_x_ = 0.0f;
        accum_y_ = 0.0f;
        if (freelook_) {
            locked_cursor_needs_recenter_ = false;
            locked_align_hold_ms_ = 0.0f;
            locked_recenter_ms_left_ = 0.0f;
        } else {
            locked_cursor_needs_recenter_ = true;
            locked_align_hold_ms_ = (cfg_.locked_camera_align_code == kOutNone)
                                        ? 0.0f
                                        : std::max(cfg_.locked_camera_settle_ms, 260.0f);
            locked_recenter_ms_left_ = std::max(cfg_.locked_camera_settle_ms + 120.0f, 380.0f);
        }
        if (on_freelook_) {
            on_freelook_(freelook_);
        }
    }
    prev_r3_ = r3_now;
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

    const bool use_locked_look = cfg_.locked_camera_mode && !freelook_;
    if (!use_locked_look) {
        accum_x_ += smooth_rx_ * cfg_.cursor_speed * dt_s;
        accum_y_ += -smooth_ry_ * cfg_.cursor_speed * dt_s;  // Screen Y+ is down

        const int dx = static_cast<int>(accum_x_);
        const int dy = static_cast<int>(accum_y_);
        accum_x_ -= static_cast<float>(dx);
        accum_y_ -= static_cast<float>(dy);

        if (dx != 0 || dy != 0) {
            sink_.MoveCursorRelative(dx, dy);
        }
        return;
    }

    // Locked-camera look mode: turns Exanima's camera AND steers the character look cursor simultaneously.
    const float dt_ms = dt_s * 1000.0f;
    const bool left_moving = (prev_sector_ >= 0);

    if (cfg_.locked_camera_align_code == kOutMouseMiddle) {
        // Optional MMB Orbit mode: holding Right Stick horizontally drags Middle Mouse Button to orbit camera.
        if (std::fabs(smooth_rx_) > cfg_.camera_turn_threshold) {
            MarkDesiredOutput(kOutMouseMiddle, true);
            accum_x_ += smooth_rx_ * cfg_.cursor_speed * dt_s;
            const int dx = static_cast<int>(accum_x_);
            accum_x_ -= static_cast<float>(dx);
            if (dx != 0) {
                sink_.MoveCursorRelative(dx, 0);
            }
            locked_cursor_needs_recenter_ = true;
            locked_recenter_ms_left_ = std::max(cfg_.locked_camera_settle_ms + 120.0f, 380.0f);
            return;
        }
        accum_x_ = 0.0f;
        if (locked_align_hold_ms_ > 0.0f) {
            MarkDesiredOutput(cfg_.bindings[kActRightStick].output_code, true);
            locked_align_hold_ms_ = std::max(0.0f, locked_align_hold_ms_ - dt_ms);
        }
        if (!left_moving) {
            locked_recenter_ms_left_ = std::max(0.0f, locked_recenter_ms_left_ - dt_ms);
            if (locked_recenter_ms_left_ <= 0.0f && locked_align_hold_ms_ <= 0.0f) {
                locked_cursor_needs_recenter_ = false;
            }
        }
    } else {
        // Default synchronized Align mode: hold Exanima's Align Camera key (default 'V') while steering/moving,
        // plus a brief settle tail so the camera finishes swinging behind the character after release or lock-back.
        if (mag > 0.0f || left_moving) {
            locked_cursor_needs_recenter_ = true;
            locked_recenter_ms_left_ = std::max(cfg_.locked_camera_settle_ms + 120.0f, 380.0f);
            locked_align_hold_ms_ = (cfg_.locked_camera_align_code == kOutNone)
                                        ? 0.0f
                                        : cfg_.locked_camera_settle_ms;
            MarkDesiredOutput(cfg_.locked_camera_align_code, true);
        } else {
            if (locked_align_hold_ms_ > 0.0f) {
                MarkDesiredOutput(cfg_.locked_camera_align_code, true);
                locked_align_hold_ms_ = std::max(0.0f, locked_align_hold_ms_ - dt_ms);
            }
            locked_recenter_ms_left_ = std::max(0.0f, locked_recenter_ms_left_ - dt_ms);
            if (locked_recenter_ms_left_ <= 0.0f && locked_align_hold_ms_ <= 0.0f) {
                locked_cursor_needs_recenter_ = false;
            }
        }
    }

    if (!locked_cursor_needs_recenter_ ||
        client_rect.right <= client_rect.left ||
        client_rect.bottom <= client_rect.top) {
        return;
    }

    const long center_x = (client_rect.left + client_rect.right) / 2;
    const long center_y = (client_rect.top + client_rect.bottom) / 2;
    long goal_x = center_x + static_cast<long>(std::lround(smooth_rx_ * static_cast<float>(cfg_.locked_aim_radius_x)));
    long goal_y = (center_y - cfg_.locked_forward_offset_px) -
                  static_cast<long>(std::lround(smooth_ry_ * static_cast<float>(cfg_.locked_aim_radius_y)));

    if (cfg_.clamp_to_client) {
        const long min_x = std::min(client_rect.right - 1, client_rect.left + cfg_.client_margin_px);
        const long max_x = std::max(min_x, client_rect.right - cfg_.client_margin_px);
        const long min_y = std::min(client_rect.bottom - 1, client_rect.top + cfg_.client_margin_px);
        const long max_y = std::max(min_y, client_rect.bottom - cfg_.client_margin_px);
        goal_x = std::clamp(goal_x, min_x, max_x);
        goal_y = std::clamp(goal_y, min_y, max_y);
    }

    const long err_x = goal_x - cursor_pos.x;
    const long err_y = goal_y - cursor_pos.y;
    if (std::abs(err_x) <= 2 && std::abs(err_y) <= 2) {
        if (mag == 0.0f && !left_moving && std::fabs(smooth_rx_) < 0.01f && std::fabs(smooth_ry_) < 0.01f) {
            locked_cursor_needs_recenter_ = false;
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

void RotulusEngine::UpdateActionBindings(const GamepadState& gp, uint64_t now_ms, float dt_s) {
    const float trig_on = cfg_.trigger_threshold_pct / 100.0f;
    const float trig_off = cfg_.trigger_release_pct / 100.0f;
    lt_pressed_ = lt_pressed_ ? (gp.left_trigger > trig_off) : (gp.left_trigger >= trig_on);
    rt_pressed_ = rt_pressed_ ? (gp.right_trigger > trig_off) : (gp.right_trigger >= trig_on);

    const bool back_raw = (gp.buttons & kBtnBack) != 0;
    const bool start_raw = (gp.buttons & kBtnStart) != 0;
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
    inputs[kActRightShoulder] = (gp.buttons & kBtnRB) != 0;
    inputs[kActLeftShoulder]  = (gp.buttons & kBtnLB) != 0;
    inputs[kActWest]          = (gp.buttons & kBtnX) != 0;
    inputs[kActSouth]         = (gp.buttons & kBtnA) != 0;
    inputs[kActNorth]         = (gp.buttons & kBtnY) != 0;
    inputs[kActEast]          = (gp.buttons & kBtnB) != 0;
    inputs[kActDpadUp]        = (gp.buttons & kBtnDpadUp) != 0;
    inputs[kActDpadDown]      = (gp.buttons & kBtnDpadDown) != 0;
    inputs[kActDpadLeft]      = (gp.buttons & kBtnDpadLeft) != 0;
    inputs[kActDpadRight]     = (gp.buttons & kBtnDpadRight) != 0;
    inputs[kActLeftStick]     = (gp.buttons & kBtnLeftThumb) != 0;
    inputs[kActRightStick]    = (cfg_.locked_camera_mode && cfg_.right_stick_freelook_toggle)
                                    ? false
                                    : ((gp.buttons & kBtnRightThumb) != 0);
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
    float dt_s) {
    UpdateToggleState(gp, is_focused, toggle_key_down, now_ms);

    if (paused_ || !is_focused || !gp.connected) {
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

    UpdateFreelookToggle(gp);
    desired_keys_.fill(false);
    desired_mouse_.fill(false);
    UpdateLeftStickMovement(gp);
    UpdateRightStickCursor(gp, client_rect, cursor_pos, dt_s);
    UpdateActionBindings(gp, now_ms, dt_s);
    CommitDesiredOutputs();
    sink_.Flush();
}

}  // namespace rotulus
