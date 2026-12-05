#define ROTULUS_NATIVE_EXPORTS
#include "rotulus_abi.h"

#ifndef WIN32_LEAN_AND_MEAN
#  define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <cstring>

namespace {

#pragma pack(push, 1)
struct RawXInputGamepad {
    WORD wButtons;
    BYTE bLeftTrigger;
    BYTE bRightTrigger;
    SHORT sThumbLX;
    SHORT sThumbLY;
    SHORT sThumbRX;
    SHORT sThumbRY;
};

struct RawXInputState {
    DWORD dwPacketNumber;
    RawXInputGamepad Gamepad;
};
#pragma pack(pop)

using XInputGetStateFn = DWORD(WINAPI*)(DWORD, RawXInputState*);

HMODULE g_xinput_mod = nullptr;
XInputGetStateFn g_xinput_get_state = nullptr;

constexpr const wchar_t* kXInputCandidates[] = {
    L"xinput1_4.dll",
    L"xinput1_3.dll",
    L"xinput9_1_0.dll",
};

}  // namespace

extern "C" {

ROTULUS_API int rotulus_xinput_init(void) {
    if (g_xinput_get_state != nullptr) {
        return 1;
    }

    for (const wchar_t* candidate : kXInputCandidates) {
        HMODULE mod = LoadLibraryW(candidate);
        if (mod == nullptr) {
            continue;
        }
        auto fn = reinterpret_cast<XInputGetStateFn>(GetProcAddress(mod, "XInputGetState"));
        if (fn != nullptr) {
            g_xinput_mod = mod;
            g_xinput_get_state = fn;
            return 1;
        }
        FreeLibrary(mod);
    }

    return 0;
}

ROTULUS_API int rotulus_xinput_poll(uint32_t controller_index, RotulusGamepadState* out_state) {
    if (out_state == nullptr) {
        return -1;
    }
    std::memset(out_state, 0, sizeof(RotulusGamepadState));

    if (g_xinput_get_state == nullptr || controller_index >= 4) {
        return -1;
    }

    RawXInputState state{};
    const DWORD result = g_xinput_get_state(controller_index, &state);
    if (result != ERROR_SUCCESS) {
        return 0;
    }

    out_state->connected = 1;
    out_state->packet_number = static_cast<uint32_t>(state.dwPacketNumber);
    out_state->buttons = static_cast<uint16_t>(state.Gamepad.wButtons);
    out_state->left_trigger = static_cast<uint8_t>(state.Gamepad.bLeftTrigger);
    out_state->right_trigger = static_cast<uint8_t>(state.Gamepad.bRightTrigger);
    out_state->thumb_lx = static_cast<int16_t>(state.Gamepad.sThumbLX);
    out_state->thumb_ly = static_cast<int16_t>(state.Gamepad.sThumbLY);
    out_state->thumb_rx = static_cast<int16_t>(state.Gamepad.sThumbRX);
    out_state->thumb_ry = static_cast<int16_t>(state.Gamepad.sThumbRY);
    return 1;
}

ROTULUS_API int rotulus_detect_external_input(uint32_t* out_last_input_ms) {
    if (out_last_input_ms == nullptr) {
        return 0;
    }
    LASTINPUTINFO info{};
    info.cbSize = sizeof(LASTINPUTINFO);
    if (!GetLastInputInfo(&info)) {
        return 0;
    }
    *out_last_input_ms = static_cast<uint32_t>(info.dwTime);
    return 1;
}

ROTULUS_API void rotulus_shutdown(void) {
    g_xinput_get_state = nullptr;
    if (g_xinput_mod != nullptr) {
        FreeLibrary(g_xinput_mod);
        g_xinput_mod = nullptr;
    }
}

}  // extern "C"
