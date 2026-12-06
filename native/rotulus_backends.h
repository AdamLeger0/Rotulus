#pragma once

#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <cstdint>
#include <string>

#include "rotulus_types.h"

namespace rotulus {

// Pure filter rejecting flight sticks / HOTAS / non-gamepad HID devices.
bool IsAllowedWinMMGamepad(
    uint16_t vid,
    bool is_hid_gamepad,
    bool is_hid_joystick,
    uint32_t num_axes,
    uint32_t num_buttons);

class ControllerManager {
public:
    ControllerManager() = default;
    ~ControllerManager();

    ControllerManager(const ControllerManager&) = delete;
    ControllerManager& operator=(const ControllerManager&) = delete;

    void Init(const std::wstring& mod_dir, const std::wstring& user_data_dir);
    void Shutdown();

    bool Poll(int backend_mode, int controller_index, uint64_t now_ms, GamepadState& out_state);
    void PulseRumble(uint16_t strength, uint32_t duration_ms);
    const char* GetSteamInputStatus() const;

private:
    struct Impl;
    Impl* impl_ = nullptr;
};

}  // namespace rotulus
