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

void TestIniConfigRoundTrip() {
    namespace fs = std::filesystem;
    const fs::path temp_ini = fs::temp_directory_path() / L"rotulus_test_config.ini";
    fs::remove(temp_ini);

    rotulus::RotulusConfig cfg = rotulus::RotulusConfig::Defaults();
    cfg.backend = 2;
    cfg.cursor_speed = 1234.5f;
    cfg.invert_y = true;
    cfg.bindings[rotulus::kActSouth].output_code = 'F';
    cfg.bindings[rotulus::kActSouth].mode = rotulus::ActionMode::Toggle;

    assert(rotulus::SaveConfigFile(temp_ini.wstring(), cfg));

    rotulus::RotulusConfig loaded;
    assert(rotulus::LoadConfigFile(temp_ini.wstring(), loaded));
    assert(loaded.backend == 2);
    assert(std::fabs(loaded.cursor_speed - 1234.5f) < 0.1f);
    assert(loaded.invert_y == true);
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
    TestZeroUITogglesAndChordSuppression();
    TestFocusLossAndDisconnectReleaseAll();
    TestIniConfigRoundTrip();
    std::printf("ALL_ROTULUS_NATIVE_TESTS_PASSED\n");
    return 0;
}
