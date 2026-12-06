#include <cassert>
#include <cmath>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <set>
#include <string>

#include "../rotulus_backends.h"
#include "../rotulus_config.h"
#include "../rotulus_engine.h"
#include "../rotulus_types.h"

namespace {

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

    // Slight tilt to 65 deg (within 22.5 + 6 = 28.5 deg of 90 deg North) -> stays W only (no chatter)
    const float rad65 = 65.0f * 3.14159265f / 180.0f;
    gp.lx = std::cos(rad65);
    gp.ly = std::sin(rad65);
    engine.Tick(gp, true, false, 120, 0.01f);
    assert(sink.keys_down.count('W') == 1 && sink.keys_down.count('D') == 0);

    // Clear move into NE (45 deg) -> W + D
    const float rad45 = 45.0f * 3.14159265f / 180.0f;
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
    cfg.locked_camera_mode = false;  // Free cursor mode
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

    // Hold mode: South (A) -> MOUSE_LEFT (slider drag / menu click)
    gp.buttons = rotulus::kBtnA;
    engine.Tick(gp, true, false, 110, 0.01f);
    assert(sink.mouse_down.count(rotulus::kOutMouseLeft) == 1);
    gp.buttons = 0;
    engine.Tick(gp, true, false, 120, 0.01f);
    assert(sink.mouse_down.count(rotulus::kOutMouseLeft) == 0);

    // Pulse mode: West (X) -> TAB for ~35ms then auto-releases even while held
    gp.buttons = rotulus::kBtnX;
    engine.Tick(gp, true, false, 130, 0.010f);
    assert(sink.keys_down.count(9) == 1);
    engine.Tick(gp, true, false, 170, 0.040f);
    assert(sink.keys_down.count(9) == 0);

    // Toggle mode: East (B) -> SPACE toggles on first press, off on second press
    gp.buttons = rotulus::kBtnB;
    engine.Tick(gp, true, false, 180, 0.01f);
    assert(sink.keys_down.count(32) == 1);
    gp.buttons = 0;
    engine.Tick(gp, true, false, 190, 0.01f);
    assert(sink.keys_down.count(32) == 1);
    gp.buttons = rotulus::kBtnB;
    engine.Tick(gp, true, false, 200, 0.01f);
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

    // Release F8, then press Back+Start chord -> resumes without firing J or ESC!
    gp.right_trigger = 0.0f;
    engine.Tick(gp, true, false, 130, 0.01f);
    gp.buttons = rotulus::kBtnBack | rotulus::kBtnStart;
    engine.Tick(gp, true, false, 140, 0.01f);
    assert(!engine.IsPaused());
    assert(last_enabled);
    assert(toggle_events == 2);
    assert(sink.keys_down.count('J') == 0 && sink.keys_down.count(27) == 0);

    // Release chord, tap Back briefly (40ms) -> fires 'J' pulse cleanly!
    gp.buttons = 0;
    engine.Tick(gp, true, false, 150, 0.01f);
    engine.Tick(gp, true, false, 360, 0.01f);  // re-latch after resume
    gp.buttons = rotulus::kBtnBack;
    engine.Tick(gp, true, false, 370, 0.01f);
    gp.buttons = 0;
    engine.Tick(gp, true, false, 400, 0.01f);
    assert(sink.keys_down.count('J') == 1);
    engine.Tick(gp, true, false, 450, 0.05f);
    assert(sink.keys_down.count('J') == 0);
}

void TestFocusLossAndDisconnectReleaseAll() {
    MockInputSink sink;
    rotulus::RotulusEngine engine(sink);
    rotulus::RotulusConfig cfg = rotulus::RotulusConfig::Defaults();
    cfg.auto_connect_rest_ms = 0;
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

void TestLockedCameraAndR3FreelookToggle() {
    MockInputSink sink;
    int freelook_events = 0;
    bool last_freelook = false;
    rotulus::RotulusEngine engine(sink, nullptr, [&](bool fl) {
        ++freelook_events;
        last_freelook = fl;
    });
    rotulus::RotulusConfig cfg = rotulus::RotulusConfig::Defaults();
    cfg.auto_connect_rest_ms = 0;
    cfg.cursor_smoothing_ms = 0.0f;
    cfg.cursor_curve = 1.0f;
    cfg.right_deadzone_pct = 0.0f;
    cfg.locked_camera_settle_ms = 260.0f;
    cfg.locked_forward_offset_px = 140;
    cfg.locked_aim_radius_x = 360;
    cfg.locked_aim_radius_y = 180;
    cfg.locked_servo_gain = 1.0f;
    cfg.locked_servo_max_step_px = 120;
    engine.SetConfig(cfg);

    const RECT rc{0, 0, 1920, 1080};  // center = (960, 540), forward = (960, 400)
    rotulus::GamepadState gp;
    gp.connected = true;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 100, 0.01f);  // latch (at rest: must NOT hold V)
    assert(sink.keys_down.count('V') == 0);

    // 1. Right Stick right (rx=0.8) -> holds 'V' (NOT arrow keys) AND steers cursor right of center
    gp.rx = 0.8f;
    gp.ry = 0.0f;
    for (int i = 0; i < 6; ++i) {
        engine.Tick(gp, true, false, rc, sink.cursor_pos, 110 + i * 10, 0.01f);
    }
    assert(sink.keys_down.count('V') == 1);
    assert(sink.keys_down.count(37) == 0 && sink.keys_down.count(39) == 0);
    assert(sink.cursor_pos.x > 1100);

    // 2. Right Stick left (rx=-0.8) -> holds 'V' (NOT arrow keys) AND steers cursor left of center
    gp.rx = -0.8f;
    for (int i = 0; i < 8; ++i) {
        engine.Tick(gp, true, false, rc, sink.cursor_pos, 200 + i * 10, 0.01f);
    }
    assert(sink.keys_down.count('V') == 1);
    assert(sink.keys_down.count(37) == 0 && sink.keys_down.count(39) == 0);
    assert(sink.cursor_pos.x < 820);

    // 3. Release Right Stick -> holds 'V' during settle window while cursor returns to (960, 400),
    //    then releases 'V' after settle window with zero idle drift
    gp.rx = 0.0f;
    for (int i = 0; i < 5; ++i) {
        engine.Tick(gp, true, false, rc, sink.cursor_pos, 300 + i * 20, 0.02f);  // 100ms elapsed
    }
    assert(sink.keys_down.count('V') == 1);
    assert(std::abs(sink.cursor_pos.x - 960) <= 2);
    assert(std::abs(sink.cursor_pos.y - 400) <= 2);

    for (int i = 0; i < 5; ++i) {
        engine.Tick(gp, true, false, rc, sink.cursor_pos, 400 + i * 50, 0.05f);  // > 260ms total
    }
    assert(sink.keys_down.count('V') == 0);
    const int settled_dx = sink.total_dx;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 700, 0.01f);
    assert(sink.total_dx == settled_dx);

    // 4. Left Stick movement in Locked Mode -> holds 'W' AND 'V'; releasing releases 'W' immediately, then 'V' after settle
    gp.ly = 1.0f;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 710, 0.01f);
    assert(sink.keys_down.count('W') == 1 && sink.keys_down.count('V') == 1);
    gp.ly = 0.0f;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 720, 0.01f);
    assert(sink.keys_down.count('W') == 0 && sink.keys_down.count('V') == 1);
    for (int i = 0; i < 7; ++i) {
        engine.Tick(gp, true, false, rc, sink.cursor_pos, 730 + i * 50, 0.05f);
    }
    assert(sink.keys_down.count('V') == 0);

    // 5. Press R3 while 'V' is held -> enters FREELOOK, immediately releases 'V', moves cursor freely
    gp.rx = 0.7f;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 1100, 0.01f);
    assert(sink.keys_down.count('V') == 1);

    gp.buttons = rotulus::kBtnRightThumb;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 1110, 0.01f);
    assert(engine.IsFreelook());
    assert(last_freelook == true && freelook_events == 1);
    assert(sink.keys_down.count('V') == 0);

    gp.buttons = 0;
    gp.rx = 1.0f;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 1120, 0.05f);
    assert(sink.keys_down.count('V') == 0);
    assert(sink.keys_down.count(39) == 0);
    assert(sink.cursor_pos.x > 1000);

    // 6. Press R3 again -> locks back, holds 'V' during settle window while re-centering look cursor, then releases 'V'
    gp.rx = 0.0f;
    gp.buttons = rotulus::kBtnRightThumb;
    engine.Tick(gp, true, false, rc, sink.cursor_pos, 1130, 0.01f);
    assert(!engine.IsFreelook());
    assert(last_freelook == false && freelook_events == 2);
    assert(sink.keys_down.count('V') == 1);

    gp.buttons = 0;
    for (int i = 0; i < 8; ++i) {
        engine.Tick(gp, true, false, rc, sink.cursor_pos, 1140 + i * 50, 0.05f);  // 400ms > 260ms
    }
    assert(sink.keys_down.count('V') == 0);
    assert(std::abs(sink.cursor_pos.x - 960) <= 2);
    assert(std::abs(sink.cursor_pos.y - 400) <= 2);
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
    assert(loaded.locked_camera_align_code == 32);
    assert(std::fabs(loaded.locked_camera_settle_ms - 340.0f) < 0.1f);
    assert(std::fabs(loaded.camera_turn_threshold - 0.35f) < 0.01f);
    assert(loaded.locked_forward_offset_px == 90);
    assert(loaded.bindings[rotulus::kActSouth].output_code == 'F');
    assert(loaded.bindings[rotulus::kActSouth].mode == rotulus::ActionMode::Toggle);

    // Also verify Anvil numeric codes parse properly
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

}  // namespace

void TestSharedOutputOrLogic() {
    MockInputSink sink;
    rotulus::RotulusEngine engine(sink);
    rotulus::RotulusConfig cfg = rotulus::RotulusConfig::Defaults();
    cfg.auto_connect_rest_ms = 0;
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
    // Reject Saitek X52 HOTAS even if axes/buttons look normal, or >20 buttons, or HID joystick
    assert(!rotulus::IsAllowedWinMMGamepad(0x06A3, false, true, 6, 32));
    assert(!rotulus::IsAllowedWinMMGamepad(0x06A3, true, false, 4, 14));
    assert(!rotulus::IsAllowedWinMMGamepad(0x044F, false, true, 6, 16));
    assert(!rotulus::IsAllowedWinMMGamepad(0x1234, false, false, 4, 24));
    assert(!rotulus::IsAllowedWinMMGamepad(0x1234, false, true, 4, 14));

    // Accept Switch Pro, PowerA, and Xbox gamepads
    assert(rotulus::IsAllowedWinMMGamepad(0x057E, true, false, 4, 16));
    assert(rotulus::IsAllowedWinMMGamepad(0x20D6, true, false, 4, 14));
    assert(rotulus::IsAllowedWinMMGamepad(0x045E, true, false, 6, 10));
}

int main() {
    TestNeutralLatch();
    TestLeftStick8WayAndHysteresis();
    TestRightStickCursorAndInvertY();
    TestHoldPulseToggleModes();
    TestSharedOutputOrLogic();
    TestHotasExclusionFilter();
    TestLockedCameraAndR3FreelookToggle();
    TestLockedCameraMiddleMouseOrbitMode();
    TestZeroUITogglesAndChordSuppression();
    TestFocusLossAndDisconnectReleaseAll();
    TestIniConfigRoundTrip();
    std::printf("ALL_ROTULUS_NATIVE_TESTS_PASSED\n");
    return 0;
}
