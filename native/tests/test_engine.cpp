#include <algorithm>
#include <array>
#include <cassert>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <set>
#include <string>

#include "../rotulus_backends.h"
#include "../rotulus_config.h"
#include "../rotulus_engine.h"
#include "../rotulus_exanima_bridge.h"
#include "../rotulus_types.h"

namespace {

constexpr float kTestPi = 3.14159265358979323846f;

class MockInputSink : public rotulus::IInputSink {
public:
    std::set<uint16_t> keys_down;
    std::set<uint16_t> mouse_down;
    POINT cursor_pos{960, 540};
    int total_dx = 0;
    int total_dy = 0;
    int release_all_calls = 0;

    void SetKey(uint16_t vk, bool down) override {
        if (down) keys_down.insert(vk);
        else keys_down.erase(vk);
    }

    void SetMouseButton(uint16_t mouse_code, bool down) override {
        if (down) mouse_down.insert(mouse_code);
        else mouse_down.erase(mouse_code);
    }

    void MoveCursorRelative(int dx, int dy) override {
        total_dx += dx;
        total_dy += dy;
        cursor_pos.x += dx;
        cursor_pos.y += dy;
    }

    void Flush() override {}

    void ReleaseAll() override {
        keys_down.clear();
        mouse_down.clear();
        ++release_all_calls;
    }
};

class MockAlignmentBridge : public rotulus::ICameraAlignmentBridge {
public:
    bool available = true;
    bool ui_open = false;
    bool aligned = false;
    rotulus::CharacterFacingState facing{0.0f, 0.0f, 1.0f, 3.14159f, true};

    int sync_calls = 0;
    bool last_synced_aligned = false;
    rotulus::CharacterFacingState last_synced_facing{};

    int oneshot_align_calls = 0;
    int runtime_state_updates = 0;
    bool last_tie_enabled = false;
    bool last_continuous_tie = false;
    bool last_paused = false;
    bool last_free_cursor = false;
    bool last_manual_orbit = false;
    float last_deadzone_deg = 0.0f;

    int orbit_calls = 0;
    float last_orbit_stick_x = 0.0f;
    float last_orbit_yaw_speed_deg = 0.0f;
    bool last_orbit_invert_x = false;

    bool IsAvailable() const override { return available; }
    bool IsUiOrMenuOpen(bool& out_ui_open) const override {
        if (!available) return false;
        out_ui_open = ui_open;
        return true;
    }
    bool ReadCameraAligned(bool& out_aligned) const override {
        if (!available) return false;
        out_aligned = aligned;
        return true;
    }
    bool ReadCharacterFacing(rotulus::CharacterFacingState& out_facing) const override {
        if (!available) return false;
        out_facing = facing;
        return true;
    }
    bool SyncFacingToCameraAlignment(bool in_aligned, const rotulus::CharacterFacingState& in_facing) override {
        if (!available) return false;
        ++sync_calls;
        last_synced_aligned = in_aligned;
        last_synced_facing = in_facing;
        return true;
    }
    void RequestOneShotCameraAlign() override {
        if (available) {
            ++oneshot_align_calls;
        }
    }
    void SetRuntimeTieState(
        bool direct_tie_enabled,
        bool continuous_tie,
        bool paused,
        bool free_cursor_mode,
        bool manual_orbit_held,
        float deadzone_deg) override {
        ++runtime_state_updates;
        last_tie_enabled = direct_tie_enabled;
        last_continuous_tie = continuous_tie;
        last_paused = paused;
        last_free_cursor = free_cursor_mode;
        last_manual_orbit = manual_orbit_held;
        last_deadzone_deg = deadzone_deg;
    }
    void SetCameraOrbitInput(float stick_x, float yaw_speed_deg, bool invert_x) override {
        ++orbit_calls;
        last_orbit_stick_x = stick_x;
        last_orbit_yaw_speed_deg = yaw_speed_deg;
        last_orbit_invert_x = invert_x;
    }
};

void TestNeutralLatch() {
    MockInputSink sink;
    rotulus::RotulusEngine engine(sink);
    rotulus::RotulusConfig cfg = rotulus::RotulusConfig::Defaults();
    cfg.auto_connect_rest_ms = 200;
    engine.SetConfig(cfg);

    rotulus::GamepadState gp;
    gp.connected = true;
    gp.ly = 0.9f;  // Stick pushed before neutral rest
    engine.Tick(gp, true, false, 1000, 0.01f);
    assert(!engine.IsLatched());
    assert(sink.keys_down.empty());

    // Now hold neutral for >= 200ms
    gp.ly = 0.0f;
    engine.Tick(gp, true, false, 1000, 0.01f);
    engine.Tick(gp, true, false, 1150, 0.01f);
    assert(!engine.IsLatched());
    engine.Tick(gp, true, false, 1210, 0.01f);
    assert(engine.IsLatched());

    // Now forward input works
    gp.ly = 0.9f;
    engine.Tick(gp, true, false, 1220, 0.01f);
    assert(sink.keys_down.count('W') == 1);
}

void TestLeftStick8WayAndHysteresis() {
    MockInputSink sink;
    rotulus::RotulusEngine engine(sink);
    rotulus::RotulusConfig cfg = rotulus::RotulusConfig::Defaults();
    cfg.auto_connect_rest_ms = 0;
    cfg.sector_hysteresis_deg = 6.0f;
    engine.SetConfig(cfg);

    rotulus::GamepadState gp;
    gp.connected = true;
    engine.Tick(gp, true, false, 100, 0.01f);  // latch

    // Pure North (0, 1.0) -> W
    gp.lx = 0.0f;
    gp.ly = 1.0f;
    engine.Tick(gp, true, false, 110, 0.01f);
    assert(sink.keys_down.count('W') == 1 && sink.keys_down.count('D') == 0);

    // Slight tilt to 65 deg (within 22.5 + 6 = 28.5 deg of 90 deg North) -> stays W only
    const float rad65 = 65.0f * kTestPi / 180.0f;
    gp.lx = std::cos(rad65);
    gp.ly = std::sin(rad65);
    engine.Tick(gp, true, false, 120, 0.01f);
    assert(sink.keys_down.count('W') == 1 && sink.keys_down.count('D') == 0);

    // Clear move into NE (45 deg) -> W + D
    const float rad45 = 45.0f * kTestPi / 180.0f;
    gp.lx = std::cos(rad45);
    gp.ly = std::sin(rad45);
    engine.Tick(gp, true, false, 130, 0.01f);
    assert(sink.keys_down.count('W') == 1 && sink.keys_down.count('D') == 1);
}

void TestRightStickCursorAndInvertY() {
    MockInputSink sink;
    rotulus::RotulusEngine engine(sink);
    rotulus::RotulusConfig cfg = rotulus::RotulusConfig::Defaults();
    cfg.auto_connect_rest_ms = 0;
    cfg.locked_camera_mode = false;
    cfg.cursor_smoothing_ms = 0.0f;
    cfg.cursor_speed = 1000.0f;
    cfg.cursor_curve = 1.0f;
    cfg.right_deadzone_pct = 0.0f;
    engine.SetConfig(cfg);

    rotulus::GamepadState gp;
    gp.connected = true;
    engine.Tick(gp, true, false, 100, 0.01f);

    // Push right & up -> positive dx, negative dy (screen up)
    gp.rx = 1.0f;
    gp.ry = 1.0f;
    engine.Tick(gp, true, false, 110, 0.05f);
    assert(sink.total_dx > 30);
    assert(sink.total_dy < -30);

    // Invert Y -> pushing up moves cursor down (positive dy)
    sink.total_dx = 0;
    sink.total_dy = 0;
    cfg.invert_y = true;
    engine.SetConfig(cfg);
    gp.rx = 0.0f;
    gp.ry = 1.0f;
    engine.Tick(gp, true, false, 120, 0.05f);
    assert(sink.total_dy > 40);
}

void TestFreeCursorModeEdgeReachAndUiClicks() {
    // 1. ClampPointToClientRect reaches exact edges [0..1919, 0..1079] with ClientMarginPx=0
    const RECT rc{0, 0, 1920, 1080};
    const POINT tl = rotulus::ClampPointToClientRect(rc, 0, {-50, -50});
    const POINT br = rotulus::ClampPointToClientRect(rc, 0, {5000, 5000});
    assert(tl.x == 0 && tl.y == 0);
    assert(br.x == 1919 && br.y == 1079);

    // 2. Engine + manual toggles (LB+Back & F9) + free cursor reach with zero center snap-back
    MockInputSink sink;
    int toggle_events = 0;
    bool last_free = false;
    rotulus::RotulusEngine engine(sink, nullptr, [&](bool fc) {
        ++toggle_events;
        last_free = fc;
    });
    rotulus::RotulusConfig cfg = rotulus::RotulusConfig::Defaults();
    cfg.auto_connect_rest_ms = 0;
    cfg.cursor_smoothing_ms = 0.0f;
    cfg.cursor_curve = 1.0f;
    cfg.right_deadzone_pct = 0.0f;
    cfg.cursor_speed = 1200.0f;
    engine.SetConfig(cfg);

    rotulus::GamepadState gp;
    gp.connected = true;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 100, 0.01f);

    // Move right stick to far top-right edge -> stays near edge, never snaps back to center, never holds 'V'
    gp.rx = 1.0f;
    gp.ry = 1.0f;
    for (int i = 0; i < 30; ++i) {
        engine.Tick(gp, true, false, rc, sink.cursor_pos, 110 + i * 20, 0.05f);
    }
    assert(sink.keys_down.count('V') == 0);
    sink.cursor_pos = rotulus::ClampPointToClientRect(rc, cfg.client_margin_px, sink.cursor_pos);
    assert(sink.cursor_pos.x == 1919 && sink.cursor_pos.y == 0);

    // Click RT (MOUSE_LEFT) and hold A ('Q' Power) while at edge -> no center snap-back
    gp.rx = 0.0f;
    gp.ry = 0.0f;
    gp.right_trigger = 0.9f;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 450, 0.02f);
    assert(sink.mouse_down.count(rotulus::kOutMouseLeft) == 1);
    assert(sink.cursor_pos.x == 1919 && sink.cursor_pos.y == 0);

    gp.right_trigger = 0.0f;
    gp.buttons = rotulus::kBtnA;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 470, 0.02f);
    assert(sink.mouse_down.count(rotulus::kOutMouseLeft) == 0);
    assert(sink.keys_down.count('Q') == 1);
    gp.buttons = 0;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 490, 0.02f);
    assert(sink.keys_down.count('Q') == 0);

    // Toggle manual Free-Cursor via LB+Back -> must NOT leak LALT (164) or K ('K')
    gp.buttons = rotulus::kBtnLB | rotulus::kBtnBack;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 510, 0.02f);
    assert(engine.IsManualFreeCursorMode());
    assert(engine.IsFreeCursorMode());
    assert(toggle_events == 1 && last_free == true);
    assert(sink.keys_down.count(164) == 0 && sink.keys_down.count('K') == 0);

    gp.buttons = 0;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 530, 0.02f);
    assert(sink.keys_down.count(164) == 0 && sink.keys_down.count('K') == 0);

    // Toggle back off via F9 key
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 550, 0.02f, true);
    assert(!engine.IsManualFreeCursorMode());
    assert(!engine.IsFreeCursorMode());
    assert(toggle_events == 2 && last_free == false);
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 570, 0.02f, false);
}

void TestAutoUiDetectionSwitchesToFreeCursor() {
    MockInputSink sink;
    MockAlignmentBridge bridge;
    bridge.ui_open = true;  // Starting on Main Menu!

    rotulus::RotulusEngine engine(sink, nullptr, nullptr, &bridge);
    rotulus::RotulusConfig cfg = rotulus::RotulusConfig::Defaults();
    cfg.auto_connect_rest_ms = 0;
    cfg.cursor_smoothing_ms = 0.0f;
    cfg.cursor_speed = 1000.0f;
    cfg.right_deadzone_pct = 0.0f;
    engine.SetConfig(cfg);

    const RECT rc{0, 0, 1920, 1080};
    rotulus::GamepadState gp;
    gp.connected = true;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 100, 0.01f);

    // Menu/UI automatically activates free cursor and pauses direct tie!
    assert(engine.IsAutoUiFreeCursorMode());
    assert(engine.IsFreeCursorMode());
    assert(!engine.IsManualFreeCursorMode());
    assert(bridge.last_free_cursor == true);

    // Right stick moves freely in menu without any manual toggle
    gp.rx = -1.0f;
    gp.ry = -0.5f;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 120, 0.05f);
    assert(sink.total_dx < -30 && sink.total_dy > 15);
    assert(sink.keys_down.count('V') == 0);

    // Enter gameplay (UI closes) -> auto free cursor turns off & direct tie resumes
    bridge.ui_open = false;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 140, 0.02f);
    assert(!engine.IsAutoUiFreeCursorMode());
    assert(!engine.IsFreeCursorMode());
    assert(bridge.last_free_cursor == false);
    assert(bridge.last_tie_enabled == true);
}

void TestRBOneShotAlignL3ShiftR3CrouchAndNoVHoldShake() {
    MockInputSink sink;
    MockAlignmentBridge bridge;
    bridge.ui_open = false;
    rotulus::RotulusEngine engine(sink, nullptr, nullptr, &bridge);
    rotulus::RotulusConfig cfg = rotulus::RotulusConfig::Defaults();
    cfg.auto_connect_rest_ms = 0;
    cfg.cursor_smoothing_ms = 0.0f;
    cfg.cursor_curve = 1.0f;
    cfg.right_deadzone_pct = 0.0f;
    cfg.locked_forward_offset_px = 140;
    cfg.locked_servo_gain = 1.0f;
    cfg.locked_servo_max_step_px = 120;
    engine.SetConfig(cfg);

    const RECT rc{0, 0, 1920, 1080};
    rotulus::GamepadState gp;
    gp.connected = true;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 100, 0.01f);

    // Moving Right Stick or Left Stick in 3rd-person gameplay must NEVER hold 'V'
    // and keeps look cursor settled ahead (960, 400) while sending orbit input.
    gp.rx = 0.8f;
    gp.ly = 1.0f;
    for (int i = 0; i < 6; ++i) {
        engine.Tick(gp, true, false, rc, sink.cursor_pos, 110 + i * 20, 0.02f);
    }
    assert(sink.keys_down.count('V') == 0);
    assert(bridge.last_orbit_stick_x > 0.7f);
    assert(std::abs(sink.cursor_pos.x - 960) <= 2);

    gp.rx = 0.0f;
    gp.ly = 0.0f;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 250, 0.02f);
    assert(std::fabs(bridge.last_orbit_stick_x) < 1e-4f);

    // L3 holds LSHIFT (160) cleanly WITHOUT calling RequestOneShotCameraAlign()
    gp.buttons = rotulus::kBtnLeftThumb;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 255, 0.01f);
    assert(sink.keys_down.count(160) == 1);
    assert(bridge.oneshot_align_calls == 0);
    gp.buttons = 0;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 258, 0.01f);
    assert(sink.keys_down.count(160) == 0);

    // R3 toggles Crouch ('X') WITHOUT calling RequestOneShotCameraAlign()
    gp.buttons = rotulus::kBtnRightThumb;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 260, 0.01f);
    assert(sink.keys_down.count('X') == 1);
    assert(bridge.oneshot_align_calls == 0);
    gp.buttons = 0;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 265, 0.01f);
    assert(sink.keys_down.count('X') == 1);
    gp.buttons = rotulus::kBtnRightThumb;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 270, 0.01f);
    assert(sink.keys_down.count('X') == 0);
    gp.buttons = 0;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 275, 0.01f);

    // RB press with available direct bridge invokes RequestOneShotCameraAlign() without 'V' warp
    gp.buttons = rotulus::kBtnRB;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 280, 0.01f);
    assert(bridge.oneshot_align_calls == 1);
    assert(sink.keys_down.count('V') == 0);

    gp.buttons = 0;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 290, 0.02f);

    // When bridge is unavailable (fallback mode), RB emits one-shot 35ms 'V' pulse and releases cleanly
    bridge.available = false;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 310, 0.01f);
    gp.buttons = rotulus::kBtnRB;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 320, 0.01f);
    assert(sink.keys_down.count('V') == 1);
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 370, 0.05f);
    assert(sink.keys_down.count('V') == 0);
}

void TestThirdPersonGameplayOrbitAndUiFreeCursor() {
    MockInputSink sink;
    MockAlignmentBridge bridge;
    bridge.ui_open = false;

    rotulus::RotulusEngine engine(sink, nullptr, nullptr, &bridge);
    rotulus::RotulusConfig cfg = rotulus::RotulusConfig::Defaults();
    cfg.auto_connect_rest_ms = 0;
    cfg.cursor_smoothing_ms = 0.0f;
    cfg.cursor_curve = 1.0f;
    cfg.right_deadzone_pct = 0.0f;
    cfg.locked_forward_offset_px = 140;
    cfg.locked_servo_gain = 1.0f;
    cfg.locked_servo_max_step_px = 120;
    cfg.camera_yaw_speed_deg = 210.0f;
    cfg.invert_camera_x = true;
    engine.SetConfig(cfg);

    const RECT rc{0, 0, 1920, 1080};
    rotulus::GamepadState gp;
    gp.connected = true;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 100, 0.01f);

    // 1. Gameplay: pushing Right Stick X without RT orbits camera & aims straight ahead (960, 400)
    gp.rx = 0.75f;
    for (int i = 0; i < 4; ++i) {
        engine.Tick(gp, true, false, rc, sink.cursor_pos, 110 + i * 20, 0.02f);
    }
    assert(std::fabs(bridge.last_orbit_stick_x - 0.75f) < 1e-4f);
    assert(std::fabs(bridge.last_orbit_yaw_speed_deg - 210.0f) < 1e-3f);
    assert(bridge.last_orbit_invert_x == true);
    assert(std::abs(sink.cursor_pos.x - 960) <= 2);
    assert(std::abs(sink.cursor_pos.y - 400) <= 2);

    // 2. Holding RT + pushing Right Stick adds horizontal weapon swing lead!
    gp.right_trigger = 0.9f;
    for (int i = 0; i < 4; ++i) {
        engine.Tick(gp, true, false, rc, sink.cursor_pos, 200 + i * 20, 0.02f);
    }
    assert(sink.mouse_down.count(rotulus::kOutMouseLeft) == 1);
    assert(sink.cursor_pos.x > 1050);

    // 3. Releasing Right Stick and RT stops orbit cleanly and stops moving cursor once settled
    gp.rx = 0.0f;
    gp.right_trigger = 0.0f;
    for (int i = 0; i < 6; ++i) {
        engine.Tick(gp, true, false, rc, sink.cursor_pos, 300 + i * 35, 0.035f);
    }
    assert(std::fabs(bridge.last_orbit_stick_x) < 1e-4f);
    assert(std::abs(sink.cursor_pos.x - 960) <= 2);
    const int settled_dx = sink.total_dx;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 600, 0.02f);
    assert(sink.total_dx == settled_dx);

    // 4. UI opens or manual Free-Cursor toggled -> orbit input drops to 0 and cursor moves freely to edge!
    bridge.ui_open = true;
    gp.rx = 1.0f;
    for (int i = 0; i < 30; ++i) {
        engine.Tick(gp, true, false, rc, sink.cursor_pos, 700 + i * 20, 0.05f);
    }
    assert(std::fabs(bridge.last_orbit_stick_x) < 1e-4f);
    sink.cursor_pos = rotulus::ClampPointToClientRect(rc, cfg.client_margin_px, sink.cursor_pos);
    assert(sink.cursor_pos.x == 1919);

    bridge.ui_open = false;
    gp.buttons = rotulus::kBtnLB | rotulus::kBtnBack;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 1500, 0.02f);
    assert(engine.IsManualFreeCursorMode());
    assert(std::fabs(bridge.last_orbit_stick_x) < 1e-4f);
}

void TestThirdPersonOrbitMathAndStopNoSpin() {
    // 1. Pure orbit math: rx > 0 turns right (decreases yaw), rx < 0 turns left (increases yaw)
    const float yaw_r = rotulus::ComputeOrbitCameraTargetYaw(0.0f, 0.0f, 1.0f, 2.0f, 0.05f, false);
    const float yaw_l = rotulus::ComputeOrbitCameraTargetYaw(0.0f, 0.0f, -1.0f, 2.0f, 0.05f, false);
    const float yaw_inv = rotulus::ComputeOrbitCameraTargetYaw(0.0f, 0.0f, 1.0f, 2.0f, 0.05f, true);
    assert(yaw_r < -0.09f && yaw_r > -0.11f);
    assert(yaw_l > 0.09f && yaw_l < 0.11f);
    assert(std::fabs(yaw_inv - yaw_l) < 1e-5f);

    // Substep invariance: two 7ms substeps equal one 14ms step (within max lead)
    const float step1 = rotulus::ComputeOrbitCameraTargetYaw(0.5f, 0.5f, 1.0f, 3.0f, 0.007f, false);
    const float step2 = rotulus::ComputeOrbitCameraTargetYaw(0.5f, step1, 1.0f, 3.0f, 0.007f, false);
    const float combined = rotulus::ComputeOrbitCameraTargetYaw(0.5f, 0.5f, 1.0f, 3.0f, 0.014f, false);
    assert(std::fabs(step2 - combined) < 1e-5f);

    // Lead clamp prevents runaway coasting
    const float clamped = rotulus::ComputeOrbitCameraTargetYaw(0.0f, 0.34f, -1.0f, 10.0f, 0.05f, false, 0.35f);
    assert(std::fabs(clamped - 0.35f) < 1e-5f);

    // 2. Mock struct integration: orbit turns smoothly, release stops cleanly, idle writes ZERO (no spin!)
    constexpr uintptr_t kFakeBase = 0x100000000ULL;
    std::array<uint8_t, 0x1400> player_buf{};
    std::array<uint8_t, 0x100> ctrl_buf{};
    std::array<uint8_t, 0x240> cam_buf{};
    auto w64 = [](void* b, size_t o, uint64_t v) { std::memcpy(static_cast<uint8_t*>(b) + o, &v, 8); };
    auto wf32 = [](void* b, size_t o, float v) { std::memcpy(static_cast<uint8_t*>(b) + o, &v, 4); };
    auto rf32 = [](const void* b, size_t o) {
        float v = 0.0f;
        std::memcpy(&v, static_cast<const uint8_t*>(b) + o, 4);
        return v;
    };

    w64(player_buf.data(), 0, kFakeBase + rotulus::ExanimaOffsets::kVmtMotileDynamics);
    wf32(player_buf.data(), rotulus::ExanimaOffsets::kOffPlayerFacing + 8, 1.0f);  // (0,0,1) -> align yaw=pi
    w64(ctrl_buf.data(), 0, kFakeBase + rotulus::ExanimaOffsets::kVmtPlayerControl);
    w64(ctrl_buf.data(), rotulus::ExanimaOffsets::kOffPlayerCtrlNavCam,
        reinterpret_cast<uintptr_t>(cam_buf.data()));
    w64(cam_buf.data(), 0, kFakeBase + rotulus::ExanimaOffsets::kVmtNavCameraControl);
    wf32(cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamForward + 0, 1.0f);  // +X -> cur_yaw=pi/2
    wf32(cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamForward + 8, 0.0f);
    wf32(cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamTargetYaw, kTestPi * 0.5f);

    rotulus::ExanimaLivePointers ptrs;
    ptrs.module_base = kFakeBase;
    ptrs.player = player_buf.data();
    ptrs.player_ctrl = ctrl_buf.data();

    rotulus::ExanimaTieParams params;
    bool orbit_override = false;
    float orbit_base = 0.0f;
    rotulus::ExanimaFrameResult res;

    // Frame A: idle default -> does NOT spin even though facing != camera yaw!
    assert(rotulus::EvaluateAndSyncExanimaPointers(ptrs, params, orbit_override, orbit_base, res));
    assert(!res.wrote_target_yaw);

    // Frame B: orbit right stick (+1.0 for 50ms) -> target_yaw moves below pi/2
    params.orbit_stick_x = 1.0f;
    params.orbit_yaw_speed_rad_s = 3.0f;
    params.dt_s = 0.05f;
    assert(rotulus::EvaluateAndSyncExanimaPointers(ptrs, params, orbit_override, orbit_base, res));
    assert(res.wrote_target_yaw);
    assert(rf32(cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamTargetYaw) < (kTestPi * 0.5f - 0.1f));

    // Frame C: release with stop_orbit_requested -> locks target_yaw == cur_yaw to stop coasting
    params.orbit_stick_x = 0.0f;
    params.stop_orbit_requested = true;
    assert(rotulus::EvaluateAndSyncExanimaPointers(ptrs, params, orbit_override, orbit_base, res));
    assert(res.wrote_target_yaw);
    assert(std::fabs(rf32(cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamTargetYaw) - (kTestPi * 0.5f)) < 1e-4f);

    // Frame D: subsequent idle frames perform ZERO writes
    params.stop_orbit_requested = false;
    assert(rotulus::EvaluateAndSyncExanimaPointers(ptrs, params, orbit_override, orbit_base, res));
    assert(!res.wrote_target_yaw);

    // Frame E: R3 oneshot align aligns behind player facing (+pi)
    params.oneshot_align_requested = true;
    assert(rotulus::EvaluateAndSyncExanimaPointers(ptrs, params, orbit_override, orbit_base, res));
    assert(res.wrote_target_yaw);
    assert(std::fabs(rf32(cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamTargetYaw) - kTestPi) < 1e-4f);
}

void TestAlignmentStateTransitionConnection() {
    MockInputSink sink;
    MockAlignmentBridge bridge;
    bridge.aligned = false;
    bridge.facing = {0.707f, 0.0f, 0.707f, 0.7854f, true};

    rotulus::RotulusEngine engine(sink, nullptr, nullptr, &bridge);
    rotulus::RotulusConfig cfg = rotulus::RotulusConfig::Defaults();
    cfg.auto_connect_rest_ms = 0;
    cfg.bindings[rotulus::kActSouth].output_code = rotulus::kOutMouseLeft;
    engine.SetConfig(cfg);

    rotulus::GamepadState gp;
    gp.connected = true;
    engine.Tick(gp, true, false, 100, 0.01f);  // Initial sync on first read
    assert(bridge.sync_calls == 1);
    assert(!bridge.last_synced_aligned);

    // No change -> no redundant transition sync call
    engine.Tick(gp, true, false, 120, 0.02f);
    assert(bridge.sync_calls == 1);

    // Transition aligned false -> true -> triggers SyncFacingToCameraAlignment with latest facing
    bridge.aligned = true;
    bridge.facing = {-1.0f, 0.0f, 0.0f, -1.5708f, true};
    engine.Tick(gp, true, false, 140, 0.02f);
    assert(bridge.sync_calls == 2);
    assert(bridge.last_synced_aligned == true);
    assert(std::fabs(bridge.last_synced_facing.x + 1.0f) < 1e-4f);
}

void TestDirectExanimaYawMathAndWraparound() {
    float cur = 0.0f, tgt = 0.0f, delta = 0.0f;

    // Facing (0, +1) => desired cam_fwd = (0, -1) => atan2(0, -1) = pi
    // Camera at +X (1, 0) => cur = +pi/2 => shortest delta = +pi/2 => tgt = +pi
    assert(rotulus::ComputeWrappedCameraTargetYaw(1.0f, 0.0f, 0.0f, 1.0f, cur, tgt, delta));
    assert(std::fabs(cur - (kTestPi * 0.5f)) < 1e-4f);
    assert(std::fabs(delta - (kTestPi * 0.5f)) < 1e-4f);
    assert(std::fabs(tgt - kTestPi) < 1e-4f);

    // +/-pi seam wraparound: cam at (-0.1, -0.995) (cur ~ -3.04 rad),
    // facing (-0.1, +0.995) => desired cam_fwd (+0.1, -0.995) (+3.04 rad).
    // Shortest path goes backward by -0.20 rad across -pi, NOT +6.08 rad!
    assert(rotulus::ComputeWrappedCameraTargetYaw(-0.1f, -0.995f, -0.1f, 0.995f, cur, tgt, delta));
    assert(std::fabs(delta) < 0.30f);
    assert(delta < 0.0f);

    // Zero-length vector rejected cleanly
    assert(!rotulus::ComputeWrappedCameraTargetYaw(0.0f, 0.0f, 1.0f, 0.0f, cur, tgt, delta));
    assert(!rotulus::ComputeWrappedCameraTargetYaw(1.0f, 0.0f, 0.0f, 0.0f, cur, tgt, delta));
}

void TestDirectExanimaStructTieAndVmtSafety() {
    constexpr uintptr_t kFakeBase = 0x100000000ULL;

    std::array<uint8_t, 0x1400> player_buf{};
    std::array<uint8_t, 0x100> ctrl_buf{};
    std::array<uint8_t, 0x240> cam_buf{};
    std::array<uint8_t, 0x240> fallback_cam_buf{};
    std::array<uint8_t, 0xC0> gui_mgr_buf{};
    std::array<uint8_t, 0x100> inv_widget{};
    std::array<uint8_t, 0x100> hud_widget{};

    const auto write_u64 = [](void* base, size_t off, uint64_t v) {
        std::memcpy(static_cast<uint8_t*>(base) + off, &v, sizeof(v));
    };
    const auto write_i32 = [](void* base, size_t off, int32_t v) {
        std::memcpy(static_cast<uint8_t*>(base) + off, &v, sizeof(v));
    };
    const auto write_u32 = [](void* base, size_t off, uint32_t v) {
        std::memcpy(static_cast<uint8_t*>(base) + off, &v, sizeof(v));
    };
    const auto write_u8 = [](void* base, size_t off, uint8_t v) {
        std::memcpy(static_cast<uint8_t*>(base) + off, &v, sizeof(v));
    };
    const auto write_f32 = [](void* base, size_t off, float v) {
        std::memcpy(static_cast<uint8_t*>(base) + off, &v, sizeof(v));
    };
    const auto read_f32 = [](const void* base, size_t off) {
        float v = 0.0f;
        std::memcpy(&v, static_cast<const uint8_t*>(base) + off, sizeof(v));
        return v;
    };

    // Valid VMT headers
    write_u64(player_buf.data(), 0, kFakeBase + rotulus::ExanimaOffsets::kVmtMotileDynamics);
    write_u64(ctrl_buf.data(), 0, kFakeBase + rotulus::ExanimaOffsets::kVmtPlayerControl);
    write_u64(ctrl_buf.data(), rotulus::ExanimaOffsets::kOffPlayerCtrlNavCam,
              reinterpret_cast<uintptr_t>(cam_buf.data()));
    write_u8(ctrl_buf.data(), rotulus::ExanimaOffsets::kOffPlayerCtrlCombatMode, 1);

    write_u64(cam_buf.data(), 0, kFakeBase + rotulus::ExanimaOffsets::kVmtNavCameraControl);
    write_f32(cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamForward + 0, 1.0f);
    write_f32(cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamForward + 4, 0.0f);
    write_f32(cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamForward + 8, 0.0f);
    write_f32(cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamCurYaw, 0.0f);
    write_f32(cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamTargetYaw, 0.0f);
    write_u8(cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamAutoAlign, 0);

    // Fallback cam buffer with distinct stale VMT / forward vector to prove player_ctrl+0x48 wins
    write_u64(fallback_cam_buf.data(), 0, kFakeBase + rotulus::ExanimaOffsets::kVmtNavCameraControl);
    write_f32(fallback_cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamForward + 0, 0.0f);
    write_f32(fallback_cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamForward + 8, 1.0f);
    write_f32(fallback_cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamTargetYaw, 9.99f);

    // Character facing (0, 0, +1) -> target camera yaw should become +pi
    write_f32(player_buf.data(), rotulus::ExanimaOffsets::kOffPlayerFacing + 0, 0.0f);
    write_f32(player_buf.data(), rotulus::ExanimaOffsets::kOffPlayerFacing + 4, 0.0f);
    write_f32(player_buf.data(), rotulus::ExanimaOffsets::kOffPlayerFacing + 8, 1.0f);
    const std::array<uint8_t, 0x1400> player_snapshot = player_buf;

    write_u64(inv_widget.data(), 0, kFakeBase + rotulus::ExanimaOffsets::kVmtInventory);
    write_u32(inv_widget.data(), rotulus::ExanimaOffsets::kOffGuiWidgetFlags, 0u);
    write_u64(hud_widget.data(), 0, kFakeBase + 0x2F9999ULL);  // Passive HUD VMT
    write_u32(hud_widget.data(), rotulus::ExanimaOffsets::kOffGuiWidgetFlags, 0u);

    std::array<void*, 2> gui_items{hud_widget.data(), nullptr};
    write_i32(gui_mgr_buf.data(), rotulus::ExanimaOffsets::kOffGuiMgrCount, 1);
    write_u64(gui_mgr_buf.data(), rotulus::ExanimaOffsets::kOffGuiMgrItems,
              reinterpret_cast<uintptr_t>(gui_items.data()));

    rotulus::ExanimaLivePointers ptrs;
    ptrs.module_base = kFakeBase;
    ptrs.player = player_buf.data();
    ptrs.player_ctrl = ctrl_buf.data();
    ptrs.nav_cam = fallback_cam_buf.data();  // player_ctrl + 0x48 must take precedence!
    ptrs.modal_count = 0;
    ptrs.gui_mgr = gui_mgr_buf.data();

    rotulus::ExanimaTieParams params;
    params.continuous_tie = true;
    bool orbit_override = false;
    float orbit_base = 0.0f;
    rotulus::ExanimaFrameResult res;

    // 1. Active gameplay with passive HUD: player_ctrl+0x48 wins, writes BOTH +0xB0 & +0xB4,
    //    leaves +0x223=0 and player untouched, and ui_reason == None!
    assert(rotulus::EvaluateAndSyncExanimaPointers(ptrs, params, orbit_override, orbit_base, res));
    assert(res.valid_gameplay && !res.ui_or_menu_open && res.combat_mode);
    assert(res.ui_reason == rotulus::ExanimaUiReason::None);
    assert(res.wrote_target_yaw);
    assert(std::fabs(read_f32(cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamCurYaw) - (kTestPi * 0.5f)) < 1e-4f);
    assert(std::fabs(read_f32(cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamTargetYaw) - kTestPi) < 1e-4f);
    assert(std::fabs(read_f32(fallback_cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamTargetYaw) - 9.99f) < 1e-4f);
    assert(cam_buf[rotulus::ExanimaOffsets::kOffNavCamAutoAlign] == 0);
    assert(player_buf == player_snapshot);

    // Fallback to ptrs.nav_cam still works when player_ctrl is nullptr
    ptrs.player_ctrl = nullptr;
    assert(rotulus::EvaluateAndSyncExanimaPointers(ptrs, params, orbit_override, orbit_base, res));
    assert(res.valid_gameplay && res.wrote_target_yaw);
    assert(std::fabs(read_f32(fallback_cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamTargetYaw) - kTestPi) < 1e-4f);
    ptrs.player_ctrl = ctrl_buf.data();

    // 2. Open TInventory widget -> ui_or_menu_open = true (GuiWidget + kVmtInventory) & no target yaw write
    write_f32(cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamTargetYaw, 0.25f);
    gui_items[1] = inv_widget.data();
    write_i32(gui_mgr_buf.data(), rotulus::ExanimaOffsets::kOffGuiMgrCount, 2);
    assert(rotulus::EvaluateAndSyncExanimaPointers(ptrs, params, orbit_override, orbit_base, res));
    assert(res.ui_or_menu_open && !res.wrote_target_yaw);
    assert(res.ui_reason == rotulus::ExanimaUiReason::GuiWidget);
    assert(res.ui_vmt_rva == rotulus::ExanimaOffsets::kVmtInventory);
    assert(std::fabs(read_f32(cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamTargetYaw) - 0.25f) < 1e-6f);

    // Marked skip flag (0x1000) -> no false positive
    write_u32(inv_widget.data(), rotulus::ExanimaOffsets::kOffGuiWidgetFlags, rotulus::ExanimaOffsets::kGuiFlagSkip);
    assert(rotulus::EvaluateAndSyncExanimaPointers(ptrs, params, orbit_override, orbit_base, res));
    assert(!res.ui_or_menu_open && res.ui_reason == rotulus::ExanimaUiReason::None && res.wrote_target_yaw);

    // 3. Modal pause or Main Menu (player == nullptr) -> ui_or_menu_open = true with expected reason
    ptrs.modal_count = 1;
    assert(rotulus::EvaluateAndSyncExanimaPointers(ptrs, params, orbit_override, orbit_base, res));
    assert(res.ui_or_menu_open && res.ui_reason == rotulus::ExanimaUiReason::ModalMenu && !res.wrote_target_yaw);
    ptrs.modal_count = 0;

    ptrs.player = nullptr;
    assert(rotulus::EvaluateAndSyncExanimaPointers(ptrs, params, orbit_override, orbit_base, res));
    assert(res.ui_or_menu_open && res.ui_reason == rotulus::ExanimaUiReason::PlayerNull &&
           !res.valid_gameplay && !res.wrote_target_yaw);
    ptrs.player = player_buf.data();

    // 4. Manual orbit override suppresses continuous tie until facing turns > ~8 deg or R3 fires
    write_f32(cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamTargetYaw, 1.23f);
    params.manual_orbit_held = true;
    assert(rotulus::EvaluateAndSyncExanimaPointers(ptrs, params, orbit_override, orbit_base, res));
    assert(orbit_override && !res.wrote_target_yaw);

    params.manual_orbit_held = false;
    assert(rotulus::EvaluateAndSyncExanimaPointers(ptrs, params, orbit_override, orbit_base, res));
    assert(orbit_override && !res.wrote_target_yaw);
    assert(std::fabs(read_f32(cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamTargetYaw) - 1.23f) < 1e-6f);

    // Facing turns ~25 deg -> clears manual orbit override and resumes tie
    write_f32(player_buf.data(), rotulus::ExanimaOffsets::kOffPlayerFacing + 0, 0.4226f);
    write_f32(player_buf.data(), rotulus::ExanimaOffsets::kOffPlayerFacing + 8, 0.9063f);
    assert(rotulus::EvaluateAndSyncExanimaPointers(ptrs, params, orbit_override, orbit_base, res));
    assert(!orbit_override && res.wrote_target_yaw);

    // 5. Bad VMT aborts cleanly without touching nav_cam
    write_u64(cam_buf.data(), 0, kFakeBase + 0x123456ULL);
    write_f32(cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamTargetYaw, 0.77f);
    assert(rotulus::EvaluateAndSyncExanimaPointers(ptrs, params, orbit_override, orbit_base, res));
    assert(!res.valid_gameplay && !res.wrote_target_yaw);
    assert(std::fabs(read_f32(cam_buf.data(), rotulus::ExanimaOffsets::kOffNavCamTargetYaw) - 0.77f) < 1e-6f);
}

void TestHoldPulseToggleModes() {
    MockInputSink sink;
    rotulus::RotulusEngine engine(sink);
    rotulus::RotulusConfig cfg = rotulus::RotulusConfig::Defaults();
    cfg.auto_connect_rest_ms = 0;
    cfg.bindings[rotulus::kActEast].mode = rotulus::ActionMode::Toggle;  // B -> Space toggle
    engine.SetConfig(cfg);

    rotulus::GamepadState gp;
    gp.connected = true;
    engine.Tick(gp, true, false, 100, 0.01f);

    // Hold mode: South (A) -> 'Q' (Use Power) while held
    gp.buttons = rotulus::kBtnA;
    engine.Tick(gp, true, false, 110, 0.01f);
    assert(sink.keys_down.count('Q') == 1);
    gp.buttons = 0;
    engine.Tick(gp, true, false, 120, 0.01f);
    assert(sink.keys_down.count('Q') == 0);

    // Pulse mode: West (X) -> TAB, DpadUp -> 'F' (Flip Weapon), DpadDown -> 'R' (Switch Weapon)
    gp.buttons = rotulus::kBtnX;
    engine.Tick(gp, true, false, 130, 0.010f);
    assert(sink.keys_down.count(9) == 1);
    engine.Tick(gp, true, false, 170, 0.040f);
    assert(sink.keys_down.count(9) == 0);

    gp.buttons = rotulus::kBtnDpadUp;
    engine.Tick(gp, true, false, 172, 0.010f);
    assert(sink.keys_down.count('F') == 1);
    engine.Tick(gp, true, false, 215, 0.045f);
    assert(sink.keys_down.count('F') == 0);

    gp.buttons = rotulus::kBtnDpadDown;
    engine.Tick(gp, true, false, 220, 0.010f);
    assert(sink.keys_down.count('R') == 1);
    engine.Tick(gp, true, false, 265, 0.045f);
    assert(sink.keys_down.count('R') == 0);
    gp.buttons = 0;

    // Toggle mode: R3 -> 'X' (Crouch) toggles on/off cleanly
    gp.buttons = rotulus::kBtnRightThumb;
    engine.Tick(gp, true, false, 270, 0.01f);
    assert(sink.keys_down.count('X') == 1);
    gp.buttons = 0;
    engine.Tick(gp, true, false, 280, 0.01f);
    assert(sink.keys_down.count('X') == 1);
    gp.buttons = rotulus::kBtnRightThumb;
    engine.Tick(gp, true, false, 290, 0.01f);
    assert(sink.keys_down.count('X') == 0);
    gp.buttons = 0;

    // Toggle mode: East (B) -> SPACE toggles on first press, off on second press
    gp.buttons = rotulus::kBtnB;
    engine.Tick(gp, true, false, 300, 0.01f);
    assert(sink.keys_down.count(32) == 1);
    gp.buttons = 0;
    engine.Tick(gp, true, false, 310, 0.01f);
    assert(sink.keys_down.count(32) == 1);
    gp.buttons = rotulus::kBtnB;
    engine.Tick(gp, true, false, 320, 0.01f);
    assert(sink.keys_down.count(32) == 0);
}

void TestZeroUITogglesAndChordSuppression() {
    MockInputSink sink;
    int toggle_events = 0;
    bool last_enabled = true;
    rotulus::RotulusEngine engine(sink, [&](bool enabled) {
        ++toggle_events;
        last_enabled = enabled;
    });
    rotulus::RotulusConfig cfg = rotulus::RotulusConfig::Defaults();
    cfg.auto_connect_rest_ms = 0;
    cfg.bindings[rotulus::kActSouth].output_code = rotulus::kOutMouseLeft;
    engine.SetConfig(cfg);

    rotulus::GamepadState gp;
    gp.connected = true;
    engine.Tick(gp, true, false, 100, 0.01f);

    // Hold RT (LMB) then press F8 -> pauses immediately & releases LMB
    gp.right_trigger = 0.9f;
    engine.Tick(gp, true, false, 110, 0.01f);
    assert(sink.mouse_down.count(rotulus::kOutMouseLeft) == 1);

    engine.Tick(gp, true, true, 120, 0.01f);
    assert(engine.IsPaused());
    assert(!last_enabled);
    assert(sink.mouse_down.empty());

    // Release F8, then press Back+Start chord -> resumes without firing K or ESC!
    gp.right_trigger = 0.0f;
    engine.Tick(gp, true, false, 130, 0.01f);
    gp.buttons = rotulus::kBtnBack | rotulus::kBtnStart;
    engine.Tick(gp, true, false, 140, 0.01f);
    assert(!engine.IsPaused());
    assert(last_enabled);
    assert(toggle_events == 2);
    assert(sink.keys_down.count('K') == 0 && sink.keys_down.count(27) == 0);

    // Release chord, tap Back briefly (40ms) -> fires 'K' (Skill Tree) pulse cleanly!
    gp.buttons = 0;
    engine.Tick(gp, true, false, 150, 0.01f);
    engine.Tick(gp, true, false, 360, 0.01f);  // re-latch after resume
    gp.buttons = rotulus::kBtnBack;
    engine.Tick(gp, true, false, 370, 0.01f);
    gp.buttons = 0;
    engine.Tick(gp, true, false, 400, 0.01f);
    assert(sink.keys_down.count('K') == 1);
    engine.Tick(gp, true, false, 450, 0.05f);
    assert(sink.keys_down.count('K') == 0);
}

void TestFocusLossAndDisconnectReleaseAll() {
    MockInputSink sink;
    rotulus::RotulusEngine engine(sink);
    rotulus::RotulusConfig cfg = rotulus::RotulusConfig::Defaults();
    cfg.auto_connect_rest_ms = 0;
    cfg.bindings[rotulus::kActSouth].output_code = rotulus::kOutMouseLeft;
    engine.SetConfig(cfg);

    rotulus::GamepadState gp;
    gp.connected = true;
    engine.Tick(gp, true, false, 100, 0.01f);

    gp.ly = 1.0f;
    gp.right_trigger = 1.0f;
    engine.Tick(gp, true, false, 110, 0.01f);
    assert(sink.keys_down.count('W') == 1 && sink.mouse_down.count(rotulus::kOutMouseLeft) == 1);

    // Lose window focus -> releases everything
    engine.Tick(gp, false, false, 120, 0.01f);
    assert(sink.keys_down.empty() && sink.mouse_down.empty());

    // Regain focus, latch, hold again, then disconnect controller -> releases everything
    gp.ly = 0.0f;
    gp.right_trigger = 0.0f;
    engine.Tick(gp, true, false, 130, 0.01f);
    gp.ly = 1.0f;
    engine.Tick(gp, true, false, 140, 0.01f);
    assert(sink.keys_down.count('W') == 1);

    gp.connected = false;
    engine.Tick(gp, true, false, 150, 0.01f);
    assert(sink.keys_down.empty());
}

void TestLockedCameraMiddleMouseOrbitMode() {
    MockInputSink sink;
    rotulus::RotulusEngine engine(sink);
    rotulus::RotulusConfig cfg = rotulus::RotulusConfig::Defaults();
    cfg.auto_connect_rest_ms = 0;
    cfg.cursor_smoothing_ms = 0.0f;
    cfg.cursor_curve = 1.0f;
    cfg.right_deadzone_pct = 0.0f;
    cfg.cursor_speed = 1000.0f;
    cfg.locked_camera_align_code = rotulus::kOutMouseMiddle;
    cfg.camera_turn_threshold = 0.15f;
    engine.SetConfig(cfg);

    const RECT rc{0, 0, 1920, 1080};
    rotulus::GamepadState gp;
    gp.connected = true;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 100, 0.01f);  // latch

    // Push Right Stick horizontally -> holds MOUSE_MIDDLE and emits horizontal relative delta
    gp.rx = 0.8f;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 120, 0.05f);
    assert(sink.mouse_down.count(rotulus::kOutMouseMiddle) == 1);
    assert(sink.total_dx > 30);
    assert(sink.total_dy == 0);

    // Release Right Stick -> releases MOUSE_MIDDLE cleanly
    gp.rx = 0.0f;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 140, 0.01f);
    assert(sink.mouse_down.count(rotulus::kOutMouseMiddle) == 0);
}

void TestIniConfigRoundTrip() {
    namespace fs = std::filesystem;
    const fs::path temp_ini = fs::temp_directory_path() / L"rotulus_test_config.ini";
    fs::remove(temp_ini);

    rotulus::RotulusConfig cfg = rotulus::RotulusConfig::Defaults();
    cfg.backend = 2;
    cfg.cursor_speed = 1234.5f;
    cfg.invert_y = true;
    cfg.locked_camera_mode = false;
    cfg.start_in_free_cursor = true;
    cfg.free_cursor_toggle_vk = 121;  // F10
    cfg.free_cursor_toggle_buttons = rotulus::kBtnRB | rotulus::kBtnStart;
    cfg.direct_camera_tie = false;
    cfg.direct_camera_tie_continuous = true;
    cfg.direct_tie_deadzone_deg = 7.5f;
    cfg.camera_yaw_speed_deg = 245.0f;
    cfg.invert_camera_x = true;
    cfg.locked_camera_align_code = 32;  // SPACE
    cfg.locked_camera_settle_ms = 340.0f;
    cfg.camera_turn_threshold = 0.35f;
    cfg.locked_forward_offset_px = 90;
    cfg.bindings[rotulus::kActSouth].output_code = 'F';
    cfg.bindings[rotulus::kActSouth].mode = rotulus::ActionMode::Toggle;

    assert(rotulus::SaveConfigFile(temp_ini.wstring(), cfg));

    rotulus::RotulusConfig loaded;
    assert(rotulus::LoadConfigFile(temp_ini.wstring(), loaded));
    assert(loaded.backend == 2);
    assert(std::fabs(loaded.cursor_speed - 1234.5f) < 0.1f);
    assert(loaded.invert_y == true);
    assert(loaded.locked_camera_mode == false);
    assert(loaded.start_in_free_cursor == true);
    assert(loaded.free_cursor_toggle_vk == 121);
    assert(loaded.free_cursor_toggle_buttons == (rotulus::kBtnRB | rotulus::kBtnStart));
    assert(loaded.direct_camera_tie == false);
    assert(loaded.direct_camera_tie_continuous == true);
    assert(std::fabs(loaded.direct_tie_deadzone_deg - 7.5f) < 0.05f);
    assert(std::fabs(loaded.camera_yaw_speed_deg - 245.0f) < 0.1f);
    assert(loaded.invert_camera_x == true);
    assert(loaded.locked_camera_align_code == 32);
    assert(std::fabs(loaded.locked_camera_settle_ms - 340.0f) < 0.1f);
    assert(std::fabs(loaded.camera_turn_threshold - 0.35f) < 0.01f);
    assert(loaded.locked_forward_offset_px == 90);
    assert(loaded.bindings[rotulus::kActSouth].output_code == 'F');
    assert(loaded.bindings[rotulus::kActSouth].mode == rotulus::ActionMode::Toggle);

    // Verify numeric VK parsing ("9" -> TAB) and button mask formatting
    assert(rotulus::ParseOutputCode("9", 0) == 9);
    assert(rotulus::ParseButtonMask("LB+BACK", 0) == (rotulus::kBtnLB | rotulus::kBtnBack));
    assert(rotulus::FormatButtonMask(rotulus::kBtnLB | rotulus::kBtnBack) == "LB+BACK");

    {
        std::ofstream f(temp_ini, std::ios::app);
        f << "\n[Bindings]\nWest=9\nRightTrigger=256\n";
    }
    rotulus::RotulusConfig numeric_loaded;
    assert(rotulus::LoadConfigFile(temp_ini.wstring(), numeric_loaded));
    assert(numeric_loaded.bindings[rotulus::kActWest].output_code == 9);
    assert(numeric_loaded.bindings[rotulus::kActRightTrigger].output_code == 256);

    fs::remove(temp_ini);
}

void TestLegacyV1IniAutoMigration() {
    namespace fs = std::filesystem;
    const fs::path temp_ini = fs::temp_directory_path() / L"rotulus_test_v1_migrate.ini";
    const fs::path backup_ini = temp_ini.wstring() + L".v1.bak";
    fs::remove(temp_ini);
    fs::remove(backup_ini);

    {
        std::ofstream out(temp_ini, std::ios::trunc);
        out << "[General]\nPollHz=240\n\n"
            << "[Cursor]\nClientMarginPx=8\nCursorSpeed=1350\n\n"
            << "[Bindings]\nSouth=E\nDpadUp=Q\nLeftStick=C\nRightStick=V\n\n"
            << "[Modes]\nRightStick=1\n";
    }

    rotulus::RotulusConfig cfg;
    assert(rotulus::EnsureDefaultConfigFile(temp_ini.wstring(), cfg));
    assert(fs::exists(backup_ini));
    assert(cfg.config_version == rotulus::kCurrentConfigVersion);
    assert(cfg.poll_hz == 240);
    assert(std::fabs(cfg.cursor_speed - 1350.0f) < 0.1f);
    assert(cfg.client_margin_px == 0);
    assert(cfg.bindings[rotulus::kActSouth].output_code == 'Q');
    assert(cfg.bindings[rotulus::kActRightShoulder].output_code == 'V');
    assert(cfg.bindings[rotulus::kActRightShoulder].mode == rotulus::ActionMode::Pulse);
    assert(cfg.bindings[rotulus::kActDpadUp].output_code == 'F');
    assert(cfg.bindings[rotulus::kActDpadDown].output_code == 'R');
    assert(cfg.bindings[rotulus::kActLeftStick].output_code == 160);
    assert(cfg.bindings[rotulus::kActLeftStick].mode == rotulus::ActionMode::Hold);
    assert(cfg.bindings[rotulus::kActRightStick].output_code == 'X');
    assert(cfg.bindings[rotulus::kActRightStick].mode == rotulus::ActionMode::Toggle);
    assert(cfg.bindings[rotulus::kActBack].output_code == 'K');
    assert(cfg.bindings[rotulus::kActBack].mode == rotulus::ActionMode::Pulse);

    // Feed migrated config into engine and verify R3 toggles Crouch ('X') on click and release
    MockInputSink sink;
    rotulus::RotulusEngine engine(sink);
    cfg.auto_connect_rest_ms = 0;
    engine.SetConfig(cfg);
    rotulus::GamepadState gp;
    gp.connected = true;
    engine.Tick(gp, true, false, 100, 0.01f);

    gp.buttons = rotulus::kBtnRightThumb;
    engine.Tick(gp, true, false, 110, 0.01f);
    assert(sink.keys_down.count('X') == 1);
    gp.buttons = 0;
    engine.Tick(gp, true, false, 120, 0.01f);
    assert(sink.keys_down.count('X') == 1);  // Remains held after releasing R3!
    gp.buttons = rotulus::kBtnRightThumb;
    engine.Tick(gp, true, false, 130, 0.01f);
    assert(sink.keys_down.count('X') == 0);  // Second R3 click stands back up!

    // Custom v3 edit must NOT be overwritten on subsequent launches
    {
        std::ofstream out(temp_ini, std::ios::app);
        out << "\n[Bindings]\nRightStick=C\n";
    }
    rotulus::RotulusConfig custom_v3;
    assert(rotulus::EnsureDefaultConfigFile(temp_ini.wstring(), custom_v3));
    assert(custom_v3.config_version == rotulus::kCurrentConfigVersion);
    assert(custom_v3.bindings[rotulus::kActRightStick].output_code == 'C');

    // v2 -> v3 migration creates .v2.bak and preserves CameraYawSpeedDeg
    const fs::path v2_ini = fs::temp_directory_path() / L"rotulus_test_v2_migrate.ini";
    const fs::path v2_backup = v2_ini.wstring() + L".v2.bak";
    fs::remove(v2_ini);
    fs::remove(v2_backup);
    {
        std::ofstream out(v2_ini, std::ios::trunc);
        out << "[General]\nConfigVersion=2\nPollHz=144\n\n"
            << "[Cursor]\nCameraYawSpeedDeg=225\n\n"
            << "[Bindings]\nRightShoulder=SHIFT\nLeftStick=V\nBack=J\n";
    }
    rotulus::RotulusConfig migrated_v2;
    assert(rotulus::EnsureDefaultConfigFile(v2_ini.wstring(), migrated_v2));
    assert(fs::exists(v2_backup));
    assert(migrated_v2.config_version == rotulus::kCurrentConfigVersion);
    assert(migrated_v2.poll_hz == 144);
    assert(std::fabs(migrated_v2.camera_yaw_speed_deg - 225.0f) < 0.1f);
    assert(migrated_v2.bindings[rotulus::kActRightShoulder].output_code == 'V');
    assert(migrated_v2.bindings[rotulus::kActLeftStick].output_code == 160);
    assert(migrated_v2.bindings[rotulus::kActBack].output_code == 'K');

    fs::remove(v2_ini);
    fs::remove(v2_backup);
    fs::remove(temp_ini);
    fs::remove(backup_ini);
}

void TestSharedOutputOrLogic() {
    MockInputSink sink;
    rotulus::RotulusEngine engine(sink);
    rotulus::RotulusConfig cfg = rotulus::RotulusConfig::Defaults();
    cfg.auto_connect_rest_ms = 0;
    cfg.bindings[rotulus::kActSouth].output_code = rotulus::kOutMouseLeft;
    engine.SetConfig(cfg);

    rotulus::GamepadState gp;
    gp.connected = true;
    engine.Tick(gp, true, false, 100, 0.01f);

    // Hold A (MOUSE_LEFT), press RT (also MOUSE_LEFT), release RT -> MOUSE_LEFT must stay held!
    gp.buttons = rotulus::kBtnA;
    engine.Tick(gp, true, false, 110, 0.01f);
    assert(sink.mouse_down.count(rotulus::kOutMouseLeft) == 1);

    gp.right_trigger = 0.9f;
    engine.Tick(gp, true, false, 120, 0.01f);
    assert(sink.mouse_down.count(rotulus::kOutMouseLeft) == 1);

    gp.right_trigger = 0.0f;
    engine.Tick(gp, true, false, 130, 0.01f);
    assert(sink.mouse_down.count(rotulus::kOutMouseLeft) == 1);

    gp.buttons = 0;
    engine.Tick(gp, true, false, 140, 0.01f);
    assert(sink.mouse_down.count(rotulus::kOutMouseLeft) == 0);
}

void TestHotasExclusionFilter() {
    assert(!rotulus::IsAllowedWinMMGamepad(0x06A3, false, true, 6, 32));
    assert(!rotulus::IsAllowedWinMMGamepad(0x06A3, true, false, 4, 14));
    assert(!rotulus::IsAllowedWinMMGamepad(0x044F, false, true, 6, 16));
    assert(!rotulus::IsAllowedWinMMGamepad(0x1234, false, false, 4, 24));
    assert(!rotulus::IsAllowedWinMMGamepad(0x1234, false, true, 4, 14));

    assert(rotulus::IsAllowedWinMMGamepad(0x057E, true, false, 4, 16));
    assert(rotulus::IsAllowedWinMMGamepad(0x20D6, true, false, 4, 14));
    assert(rotulus::IsAllowedWinMMGamepad(0x045E, true, false, 6, 10));
}

}  // namespace

int main() {
    TestNeutralLatch();
    TestLeftStick8WayAndHysteresis();
    TestRightStickCursorAndInvertY();
    TestFreeCursorModeEdgeReachAndUiClicks();
    TestAutoUiDetectionSwitchesToFreeCursor();
    TestRBOneShotAlignL3ShiftR3CrouchAndNoVHoldShake();
    TestThirdPersonGameplayOrbitAndUiFreeCursor();
    TestThirdPersonOrbitMathAndStopNoSpin();
    TestAlignmentStateTransitionConnection();
    TestDirectExanimaYawMathAndWraparound();
    TestDirectExanimaStructTieAndVmtSafety();
    TestHoldPulseToggleModes();
    TestSharedOutputOrLogic();
    TestHotasExclusionFilter();
    TestLockedCameraMiddleMouseOrbitMode();
    TestZeroUITogglesAndChordSuppression();
    TestFocusLossAndDisconnectReleaseAll();
    TestIniConfigRoundTrip();
    TestLegacyV1IniAutoMigration();
    std::printf("ALL_ROTULUS_NATIVE_TESTS_PASSED\n");
    return 0;
}
