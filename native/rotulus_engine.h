#pragma once

#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <array>
#include <cstdint>
#include <functional>
#include <vector>

#include "rotulus_types.h"

namespace rotulus {

struct CharacterFacingState {
    float x = 0.0f;
    float y = 0.0f;
    float z = 0.0f;
    float yaw_rad = 0.0f;
    bool valid = false;
};

class ICameraAlignmentBridge {
public:
    virtual ~ICameraAlignmentBridge() = default;
    virtual bool IsAvailable() const = 0;
    virtual bool ReadCameraAligned(bool& out_aligned) const = 0;
    virtual bool ReadCharacterFacing(CharacterFacingState& out_facing) const = 0;
    virtual bool SyncFacingToCameraAlignment(bool aligned, const CharacterFacingState& facing) = 0;

    virtual bool IsUiOrMenuOpen(bool& out_ui_open) const {
        (void)out_ui_open;
        return false;
    }
    virtual void RequestOneShotCameraAlign() {}
    virtual void SetRuntimeTieState(
        bool /*direct_tie_enabled*/,
        bool /*continuous_tie*/,
        bool /*paused*/,
        bool /*free_cursor_mode*/,
        bool /*manual_orbit_held*/,
        float /*deadzone_deg*/) {}
    virtual void SetCameraOrbitInput(
        float /*stick_x*/,
        float /*yaw_speed_deg*/,
        bool /*invert_x*/) {}
};

POINT ClampPointToClientRect(const RECT& client_rect, int margin_px, POINT pt);

class IInputSink {
public:
    virtual ~IInputSink() = default;
    virtual void SetKey(uint16_t vk, bool down) = 0;
    virtual void SetMouseButton(uint16_t mouse_code, bool down) = 0;
    virtual void MoveCursorRelative(int dx, int dy) = 0;
    virtual void Flush() = 0;
    virtual void ReleaseAll() = 0;
};

class Win32InputSink : public IInputSink {
public:
    Win32InputSink();

    void SetClampRect(bool enabled, const RECT& client_rect, const POINT& cursor_pos, int margin_px);
    void SetKey(uint16_t vk, bool down) override;
    void SetMouseButton(uint16_t mouse_code, bool down) override;
    void MoveCursorRelative(int dx, int dy) override;
    void Flush() override;
    void ReleaseAll() override;

private:
    std::array<bool, 256> key_down_{};
    std::array<bool, 5> mouse_down_{};
    std::vector<INPUT> queue_;

    bool clamp_enabled_ = false;
    RECT client_rect_{};
    POINT cursor_pos_{};
    int margin_px_ = 0;
};

class RotulusEngine {
public:
    using ToggleCallback = std::function<void(bool enabled)>;
    using FreeCursorCallback = std::function<void(bool free_cursor)>;
    using FreelookCallback = FreeCursorCallback;

    explicit RotulusEngine(
        IInputSink& sink,
        ToggleCallback on_toggle = nullptr,
        FreeCursorCallback on_free_cursor = nullptr,
        ICameraAlignmentBridge* alignment_bridge = nullptr);

    void SetConfig(const RotulusConfig& cfg);
    const RotulusConfig& Config() const { return cfg_; }

    bool IsPaused() const { return paused_; }
    bool IsLatched() const { return latched_; }
    bool IsFreeCursorMode() const { return manual_free_cursor_ || auto_ui_free_cursor_; }
    bool IsManualFreeCursorMode() const { return manual_free_cursor_; }
    bool IsAutoUiFreeCursorMode() const { return auto_ui_free_cursor_; }
    void SetPaused(bool paused, bool notify = false);
    void SetFreeCursorMode(bool enabled, bool notify = false);
    void SetAlignmentBridge(ICameraAlignmentBridge* bridge);

    void Tick(
        const GamepadState& gp,
        bool is_focused,
        bool toggle_key_down,
        const RECT& client_rect,
        const POINT& cursor_pos,
        uint64_t now_ms,
        float dt_s,
        bool free_cursor_key_down = false);

    void Tick(
        const GamepadState& gp,
        bool is_focused,
        bool toggle_key_down,
        uint64_t now_ms,
        float dt_s,
        bool free_cursor_key_down = false) {
        RECT empty_rc = {};
        POINT empty_pt = {};
        Tick(gp, is_focused, toggle_key_down, empty_rc, empty_pt, now_ms, dt_s, free_cursor_key_down);
    }

private:
    struct ActionRuntime {
        bool prev_input = false;
        bool output_down = false;
        bool toggle_state = false;
        float pulse_ms_left = 0.0f;
    };

    void MarkDesiredOutput(uint16_t output_code, bool down);
    void CommitDesiredOutputs();
    void UpdateToggleState(const GamepadState& gp, bool is_focused, bool toggle_key_down, uint64_t now_ms);
    void UpdateFreeCursorToggle(const GamepadState& gp, bool is_focused, bool free_cursor_key_down);
    void UpdateAlignmentBridge(const GamepadState& gp);
    void UpdateLeftStickMovement(const GamepadState& gp);
    void UpdateRightStickCursor(
        const GamepadState& gp,
        const RECT& client_rect,
        const POINT& cursor_pos,
        float dt_s);
    void UpdateActionBindings(const GamepadState& gp, uint64_t now_ms, float dt_s);
    void ResetRuntimeAndRelease();

    IInputSink& sink_;
    ToggleCallback on_toggle_;
    FreeCursorCallback on_free_cursor_;
    ICameraAlignmentBridge* alignment_bridge_ = nullptr;
    RotulusConfig cfg_;

    bool paused_ = false;
    bool latched_ = false;
    uint64_t rest_since_ms_ = 0;

    // Toggle tracking
    bool prev_toggle_key_ = false;
    bool prev_free_cursor_key_ = false;
    bool prev_free_cursor_combo_ = false;
    uint32_t free_cursor_suppress_mask_ = 0;
    bool prev_back_ = false;
    bool prev_start_ = false;
    uint64_t back_down_ms_ = 0;
    uint64_t start_down_ms_ = 0;
    bool chord_triggered_ = false;
    bool suppress_back_until_up_ = false;
    bool suppress_start_until_up_ = false;
    bool back_pending_tap_ = false;
    bool start_pending_tap_ = false;

    // Movement, cursor & camera-alignment state
    int prev_sector_ = -1;
    float smooth_rx_ = 0.0f;
    float smooth_ry_ = 0.0f;
    float accum_x_ = 0.0f;
    float accum_y_ = 0.0f;
    float gameplay_aim_settle_ms_left_ = 0.0f;
    bool manual_free_cursor_ = false;
    bool auto_ui_free_cursor_ = false;
    bool prev_align_btn_ = false;
    bool suppress_align_key_fallback_ = false;
    bool has_alignment_state_ = false;
    bool last_camera_aligned_ = false;

    // Trigger hysteresis
    bool lt_pressed_ = false;
    bool rt_pressed_ = false;

    std::array<bool, 256> desired_keys_{};
    std::array<bool, 5> desired_mouse_{};
    std::array<ActionRuntime, kActionCount> actions_{};
};

}  // namespace rotulus
