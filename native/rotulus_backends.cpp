#include "rotulus_backends.h"

#include <mmsystem.h>
#include <objbase.h>
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdio>
#include <vector>

namespace rotulus {

namespace {

// ---------------------------------------------------------------------------
// XInput definitions (dynamically loaded, zero import dependency)
// ---------------------------------------------------------------------------
struct XINPUT_GAMEPAD_POD {
    WORD wButtons;
    BYTE bLeftTrigger;
    BYTE bRightTrigger;
    SHORT sThumbLX;
    SHORT sThumbLY;
    SHORT sThumbRX;
    SHORT sThumbRY;
};

struct XINPUT_STATE_POD {
    DWORD dwPacketNumber;
    XINPUT_GAMEPAD_POD Gamepad;
};

struct XINPUT_VIBRATION_POD {
    WORD wLeftMotorSpeed;
    WORD wRightMotorSpeed;
};

using XInputGetStateFn = DWORD(WINAPI*)(DWORD, XINPUT_STATE_POD*);
using XInputSetStateFn = DWORD(WINAPI*)(DWORD, XINPUT_VIBRATION_POD*);

inline float NormalizeS16(int raw) {
    float v = static_cast<float>(raw) / 32767.0f;
    if (v < -1.0f) v = -1.0f;
    if (v > 1.0f) v = 1.0f;
    return v;
}

// ---------------------------------------------------------------------------
// SDL2 dynamic API definitions (unmodified zlib SDL2.dll)
// ---------------------------------------------------------------------------
constexpr uint32_t kSdlInitGameController = 0x00002000u;

using SDL_SetHintFn = int(__cdecl*)(const char*, const char*);
using SDL_InitSubSystemFn = int(__cdecl*)(uint32_t);
using SDL_QuitSubSystemFn = void(__cdecl*)(uint32_t);
using SDL_RWFromFileFn = void*(__cdecl*)(const char*, const char*);
using SDL_GameControllerAddMappingsFromRWFn = int(__cdecl*)(void*, int);
using SDL_NumJoysticksFn = int(__cdecl*)();
using SDL_IsGameControllerFn = int(__cdecl*)(int);
using SDL_GameControllerOpenFn = void*(__cdecl*)(int);
using SDL_GameControllerCloseFn = void(__cdecl*)(void*);
using SDL_GameControllerUpdateFn = void(__cdecl*)();
using SDL_GameControllerGetAttachedFn = int(__cdecl*)(void*);
using SDL_GameControllerGetAxisFn = int16_t(__cdecl*)(void*, int);
using SDL_GameControllerGetButtonFn = uint8_t(__cdecl*)(void*, int);
using SDL_GameControllerNameFn = const char*(__cdecl*)(void*);
using SDL_GameControllerRumbleFn = int(__cdecl*)(void*, uint16_t, uint16_t, uint32_t);

struct SdlButtonMap {
    int sdl_btn;
    ButtonMask mask;
};

constexpr SdlButtonMap kSdlButtons[] = {
    {0,  kBtnA},
    {1,  kBtnB},
    {2,  kBtnX},
    {3,  kBtnY},
    {4,  kBtnBack},
    {6,  kBtnStart},
    {7,  kBtnLeftThumb},
    {8,  kBtnRightThumb},
    {9,  kBtnLB},
    {10, kBtnRB},
    {11, kBtnDpadUp},
    {12, kBtnDpadDown},
    {13, kBtnDpadLeft},
    {14, kBtnDpadRight},
};

// ---------------------------------------------------------------------------
// WinMM dynamic API definitions (explicitly System32\winmm.dll)
// ---------------------------------------------------------------------------
using joyGetNumDevsFn = UINT(WINAPI*)();
using joyGetPosExFn = MMRESULT(WINAPI*)(UINT, LPJOYINFOEX);
using joyGetDevCapsWFn = MMRESULT(WINAPI*)(UINT_PTR, LPJOYCAPSW, UINT);

struct WinMMDevice {
    UINT slot = 0;
    WORD vid = 0;
    WORD pid = 0;
    UINT num_axes = 0;
    UINT num_buttons = 0;
    UINT caps = 0;
    UINT x_min = 0, x_max = 65535;
    UINT y_min = 0, y_max = 65535;
    UINT z_min = 0, z_max = 65535;
    UINT r_min = 0, r_max = 65535;
    UINT u_min = 0, u_max = 65535;
    UINT v_min = 0, v_max = 65535;
    int priority = 2;
};

bool IsSwitchOrSonyVid(WORD vid) {
    switch (vid) {
        case 0x20D6:  // PowerA
        case 0x057E:  // Nintendo
        case 0x0F0D:  // HORI
        case 0x0E6F:  // PDP
        case 0x054C:  // Sony
        case 0x2DC8:  // 8BitDo
            return true;
        default:
            return false;
    }
}

float NormalizeUnsignedAxis(DWORD val, UINT min_v, UINT max_v, bool invert) {
    if (max_v <= min_v) return 0.0f;
    const float span = static_cast<float>(max_v - min_v);
    float norm = (static_cast<float>(val - min_v) / span) * 2.0f - 1.0f;
    if (std::fabs(norm) < 1e-4f) norm = 0.0f;
    if (invert) norm = -norm;
    if (norm < -1.0f) norm = -1.0f;
    if (norm > 1.0f) norm = 1.0f;
    return norm;
}

float NormalizeTriggerAxis(DWORD val, UINT min_v, UINT max_v) {
    if (max_v <= min_v) return 0.0f;
    float t = static_cast<float>(val - min_v) / static_cast<float>(max_v - min_v);
    if (t < 0.0f) t = 0.0f;
    if (t > 1.0f) t = 1.0f;
    return t;
}

uint32_t PovToDpad(DWORD pov) {
    if (pov >= 36000u) return kBtnNone;
    const float deg = static_cast<float>(pov) / 100.0f;
    if (deg >= 337.5f || deg <= 22.5f) return kBtnDpadUp;
    if (deg < 67.5f)  return kBtnDpadUp | kBtnDpadRight;
    if (deg <= 112.5f) return kBtnDpadRight;
    if (deg < 157.5f) return kBtnDpadDown | kBtnDpadRight;
    if (deg <= 202.5f) return kBtnDpadDown;
    if (deg < 247.5f) return kBtnDpadDown | kBtnDpadLeft;
    if (deg <= 292.5f) return kBtnDpadLeft;
    return kBtnDpadUp | kBtnDpadLeft;
}

std::string WideToUtf8(const std::wstring& w) {
    if (w.empty()) return "";
    int needed = WideCharToMultiByte(CP_UTF8, 0, w.c_str(), static_cast<int>(w.size()), nullptr, 0, nullptr, nullptr);
    if (needed <= 0) return "";
    std::string out(static_cast<size_t>(needed), '\0');
    WideCharToMultiByte(CP_UTF8, 0, w.c_str(), static_cast<int>(w.size()), out.data(), needed, nullptr, nullptr);
    return out;
}

}  // namespace

struct ControllerManager::Impl {
    std::wstring mod_dir;
    std::wstring user_data_dir;
    bool com_initialized = false;

    // XInput
    HMODULE xinput_dll = nullptr;
    XInputGetStateFn xinput_get = nullptr;
    XInputSetStateFn xinput_set = nullptr;
    char xinput_name[32] = "xinput";
    int last_xinput_slot = -1;

    // SDL2
    HMODULE sdl_dll = nullptr;
    bool sdl_ready = false;
    SDL_InitSubSystemFn sdl_init_sub = nullptr;
    SDL_QuitSubSystemFn sdl_quit_sub = nullptr;
    SDL_NumJoysticksFn sdl_num_joy = nullptr;
    SDL_IsGameControllerFn sdl_is_gc = nullptr;
    SDL_GameControllerOpenFn sdl_open = nullptr;
    SDL_GameControllerCloseFn sdl_close = nullptr;
    SDL_GameControllerUpdateFn sdl_update = nullptr;
    SDL_GameControllerGetAttachedFn sdl_attached = nullptr;
    SDL_GameControllerGetAxisFn sdl_axis = nullptr;
    SDL_GameControllerGetButtonFn sdl_button = nullptr;
    SDL_GameControllerNameFn sdl_name = nullptr;
    SDL_GameControllerRumbleFn sdl_rumble = nullptr;
    void* sdl_handle = nullptr;
    int sdl_bound_index = -1;
    uint32_t sdl_packet = 0;

    // WinMM
    HMODULE winmm_dll = nullptr;
    joyGetNumDevsFn joy_num_devs = nullptr;
    joyGetPosExFn joy_get_pos = nullptr;
    joyGetDevCapsWFn joy_get_caps = nullptr;
    std::vector<WinMMDevice> winmm_devices;
    uint64_t next_winmm_scan_ms = 0;
    uint32_t winmm_packet = 0;
    uint64_t last_winmm_sig = 0;

    // Active backend tracking: 0=none, 1=xinput, 2=sdl2, 3=winmm
    int active_backend = 0;
    uint64_t next_auto_probe_ms = 0;

    void InitXInput() {
        const wchar_t* candidates[] = {L"xinput1_4.dll", L"xinput1_3.dll", L"xinput9_1_0.dll"};
        const char* labels[] = {"xinput1_4", "xinput1_3", "xinput9_1_0"};
        for (size_t i = 0; i < 3; ++i) {
            HMODULE m = LoadLibraryW(candidates[i]);
            if (!m) continue;
            auto g = reinterpret_cast<XInputGetStateFn>(GetProcAddress(m, "XInputGetState"));
            if (!g) {
                FreeLibrary(m);
                continue;
            }
            xinput_dll = m;
            xinput_get = g;
            xinput_set = reinterpret_cast<XInputSetStateFn>(GetProcAddress(m, "XInputSetState"));
            std::snprintf(xinput_name, sizeof(xinput_name), "%s", labels[i]);
            return;
        }
    }

    void InitSDL2() {
        if (mod_dir.empty()) return;
        std::wstring path = mod_dir + L"\\SDL2.dll";
        HMODULE m = LoadLibraryW(path.c_str());
        if (!m) return;

        auto set_hint = reinterpret_cast<SDL_SetHintFn>(GetProcAddress(m, "SDL_SetHint"));
        sdl_init_sub = reinterpret_cast<SDL_InitSubSystemFn>(GetProcAddress(m, "SDL_InitSubSystem"));
        sdl_quit_sub = reinterpret_cast<SDL_QuitSubSystemFn>(GetProcAddress(m, "SDL_QuitSubSystem"));
        auto rw_from_file = reinterpret_cast<SDL_RWFromFileFn>(GetProcAddress(m, "SDL_RWFromFile"));
        auto add_mappings = reinterpret_cast<SDL_GameControllerAddMappingsFromRWFn>(
            GetProcAddress(m, "SDL_GameControllerAddMappingsFromRW"));
        sdl_num_joy = reinterpret_cast<SDL_NumJoysticksFn>(GetProcAddress(m, "SDL_NumJoysticks"));
        sdl_is_gc = reinterpret_cast<SDL_IsGameControllerFn>(GetProcAddress(m, "SDL_IsGameController"));
        sdl_open = reinterpret_cast<SDL_GameControllerOpenFn>(GetProcAddress(m, "SDL_GameControllerOpen"));
        sdl_close = reinterpret_cast<SDL_GameControllerCloseFn>(GetProcAddress(m, "SDL_GameControllerClose"));
        sdl_update = reinterpret_cast<SDL_GameControllerUpdateFn>(GetProcAddress(m, "SDL_GameControllerUpdate"));
        sdl_attached = reinterpret_cast<SDL_GameControllerGetAttachedFn>(GetProcAddress(m, "SDL_GameControllerGetAttached"));
        sdl_axis = reinterpret_cast<SDL_GameControllerGetAxisFn>(GetProcAddress(m, "SDL_GameControllerGetAxis"));
        sdl_button = reinterpret_cast<SDL_GameControllerGetButtonFn>(GetProcAddress(m, "SDL_GameControllerGetButton"));
        sdl_name = reinterpret_cast<SDL_GameControllerNameFn>(GetProcAddress(m, "SDL_GameControllerName"));
        sdl_rumble = reinterpret_cast<SDL_GameControllerRumbleFn>(GetProcAddress(m, "SDL_GameControllerRumble"));

        if (!sdl_init_sub || !sdl_num_joy || !sdl_is_gc || !sdl_open || !sdl_close ||
            !sdl_update || !sdl_attached || !sdl_axis || !sdl_button) {
            FreeLibrary(m);
            return;
        }

        if (set_hint) {
            set_hint("SDL_JOYSTICK_HIDAPI", "1");
            set_hint("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1");
        }
        if (sdl_init_sub(kSdlInitGameController) != 0) {
            FreeLibrary(m);
            return;
        }

        if (rw_from_file && add_mappings && !user_data_dir.empty()) {
            std::wstring db_w = user_data_dir + L"\\gamecontrollerdb.txt";
            if (GetFileAttributesW(db_w.c_str()) != INVALID_FILE_ATTRIBUTES) {
                std::string db_utf8 = WideToUtf8(db_w);
                void* rw = rw_from_file(db_utf8.c_str(), "rb");
                if (rw) {
                    add_mappings(rw, 1);
                }
            }
        }

        sdl_dll = m;
        sdl_ready = true;
    }

    void InitWinMM() {
        wchar_t sys_dir[MAX_PATH] = {};
        UINT len = GetSystemDirectoryW(sys_dir, MAX_PATH);
        std::wstring path = (len > 0 && len < MAX_PATH)
                                ? (std::wstring(sys_dir, len) + L"\\winmm.dll")
                                : L"winmm.dll";
        HMODULE m = LoadLibraryW(path.c_str());
        if (!m) return;

        joy_num_devs = reinterpret_cast<joyGetNumDevsFn>(GetProcAddress(m, "joyGetNumDevs"));
        joy_get_pos = reinterpret_cast<joyGetPosExFn>(GetProcAddress(m, "joyGetPosEx"));
        joy_get_caps = reinterpret_cast<joyGetDevCapsWFn>(GetProcAddress(m, "joyGetDevCapsW"));
        if (!joy_num_devs || !joy_get_pos || !joy_get_caps) {
            FreeLibrary(m);
            return;
        }
        winmm_dll = m;
    }

    bool PollXInput(int controller_index, bool scan_all, GamepadState& out) {
        if (!xinput_get) return false;

        auto try_slot = [&](int slot) -> bool {
            XINPUT_STATE_POD st = {};
            if (xinput_get(static_cast<DWORD>(slot), &st) != ERROR_SUCCESS) {
                return false;
            }
            last_xinput_slot = slot;
            out.connected = true;
            out.packet_number = static_cast<uint32_t>(st.dwPacketNumber);
            out.buttons = static_cast<uint32_t>(st.Gamepad.wButtons) & 0xF3FFu;
            out.left_trigger = static_cast<float>(st.Gamepad.bLeftTrigger) / 255.0f;
            out.right_trigger = static_cast<float>(st.Gamepad.bRightTrigger) / 255.0f;
            out.lx = NormalizeS16(st.Gamepad.sThumbLX);
            out.ly = NormalizeS16(st.Gamepad.sThumbLY);
            out.rx = NormalizeS16(st.Gamepad.sThumbRX);
            out.ry = NormalizeS16(st.Gamepad.sThumbRY);
            std::snprintf(out.backend_label, sizeof(out.backend_label), "%s:slot%d", xinput_name, slot);
            return true;
        };

        if (try_slot(controller_index)) return true;
        if (scan_all) {
            for (int slot = 0; slot < 4; ++slot) {
                if (slot != controller_index && try_slot(slot)) return true;
            }
        }
        last_xinput_slot = -1;
        return false;
    }

    bool PollSDL2(int controller_index, GamepadState& out) {
        if (!sdl_ready) return false;
        sdl_update();

        if (sdl_handle && !sdl_attached(sdl_handle)) {
            sdl_close(sdl_handle);
            sdl_handle = nullptr;
            sdl_bound_index = -1;
        }

        if (!sdl_handle) {
            const int total = sdl_num_joy();
            int gc_seen = 0;
            for (int j = 0; j < total; ++j) {
                if (!sdl_is_gc(j)) continue;
                if (gc_seen == controller_index) {
                    sdl_handle = sdl_open(j);
                    if (sdl_handle) {
                        sdl_bound_index = j;
                    }
                    break;
                }
                ++gc_seen;
            }
        }

        if (!sdl_handle) return false;

        ++sdl_packet;
        uint32_t btns = kBtnNone;
        for (const auto& entry : kSdlButtons) {
            if (sdl_button(sdl_handle, entry.sdl_btn)) {
                btns |= entry.mask;
            }
        }

        out.connected = true;
        out.packet_number = sdl_packet;
        out.buttons = btns;
        out.lx = NormalizeS16(sdl_axis(sdl_handle, 0));
        out.ly = -NormalizeS16(sdl_axis(sdl_handle, 1));
        out.rx = NormalizeS16(sdl_axis(sdl_handle, 2));
        out.ry = -NormalizeS16(sdl_axis(sdl_handle, 3));
        out.left_trigger = std::max(0.0f, NormalizeS16(sdl_axis(sdl_handle, 4)));
        out.right_trigger = std::max(0.0f, NormalizeS16(sdl_axis(sdl_handle, 5)));
        const char* cname = sdl_name ? sdl_name(sdl_handle) : "SDL2";
        std::snprintf(out.backend_label, sizeof(out.backend_label), "sdl2:%s", cname ? cname : "GameController");
        return true;
    }

    void ScanWinMM() {
        winmm_devices.clear();
        if (!joy_num_devs || !joy_get_pos || !joy_get_caps) return;

        // Discover RawInput HID Gamepad (Usage 5) vs Joystick (Usage 4)
        std::vector<uint32_t> hid_gamepads;
        std::vector<uint32_t> hid_joysticks;
        UINT raw_count = 0;
        if (GetRawInputDeviceList(nullptr, &raw_count, sizeof(RAWINPUTDEVICELIST)) != static_cast<UINT>(-1) &&
            raw_count > 0) {
            std::vector<RAWINPUTDEVICELIST> raw_list(raw_count);
            UINT written = GetRawInputDeviceList(raw_list.data(), &raw_count, sizeof(RAWINPUTDEVICELIST));
            if (written != static_cast<UINT>(-1)) {
                for (UINT i = 0; i < written; ++i) {
                    if (raw_list[i].dwType != RIM_TYPEHID) continue;
                    RID_DEVICE_INFO info = {};
                    info.cbSize = sizeof(RID_DEVICE_INFO);
                    UINT sz = sizeof(RID_DEVICE_INFO);
                    if (GetRawInputDeviceInfoW(raw_list[i].hDevice, RIDI_DEVICEINFO, &info, &sz) > 0 &&
                        info.hid.usUsagePage == 0x0001) {
                        const uint32_t key = (static_cast<uint32_t>(info.hid.dwVendorId) << 16) |
                                             (static_cast<uint32_t>(info.hid.dwProductId) & 0xFFFFu);
                        if (info.hid.usUsage == 0x0005) hid_gamepads.push_back(key);
                        else if (info.hid.usUsage == 0x0004) hid_joysticks.push_back(key);
                    }
                }
            }
        }

        auto contains_vid_pid = [](const std::vector<uint32_t>& vec, WORD vid, WORD pid) {
            const uint32_t key = (static_cast<uint32_t>(vid) << 16) | static_cast<uint32_t>(pid);
            return std::find(vec.begin(), vec.end(), key) != vec.end();
        };

        const UINT max_slots = std::min<UINT>(joy_num_devs(), 16u);
        for (UINT slot = 0; slot < max_slots; ++slot) {
            JOYINFOEX ji = {};
            ji.dwSize = sizeof(JOYINFOEX);
            ji.dwFlags = JOY_RETURNALL;
            if (joy_get_pos(slot, &ji) != JOYERR_NOERROR) continue;

            JOYCAPSW caps = {};
            if (joy_get_caps(slot, &caps, sizeof(caps)) != JOYERR_NOERROR) continue;

            WinMMDevice d;
            d.slot = slot;
            d.vid = caps.wMid;
            d.pid = caps.wPid;
            d.num_axes = caps.wNumAxes;
            d.num_buttons = caps.wNumButtons;
            d.caps = caps.wCaps;
            d.x_min = caps.wXmin; d.x_max = caps.wXmax;
            d.y_min = caps.wYmin; d.y_max = caps.wYmax;
            d.z_min = caps.wZmin; d.z_max = caps.wZmax;
            d.r_min = caps.wRmin; d.r_max = caps.wRmax;
            d.u_min = caps.wUmin; d.u_max = caps.wUmax;
            d.v_min = caps.wVmin; d.v_max = caps.wVmax;

            if (IsSwitchOrSonyVid(d.vid) || d.vid == 0x045E || d.vid == 0x046D ||
                contains_vid_pid(hid_gamepads, d.vid, d.pid)) {
                d.priority = 0;
            } else if (!contains_vid_pid(hid_joysticks, d.vid, d.pid) &&
                       d.num_axes >= 4 && d.num_axes <= 8 &&
                       d.num_buttons >= 8 && d.num_buttons <= 20) {
                d.priority = 1;
            } else {
                d.priority = 2;
            }
            winmm_devices.push_back(d);
        }

        std::sort(winmm_devices.begin(), winmm_devices.end(), [](const WinMMDevice& a, const WinMMDevice& b) {
            if (a.priority != b.priority) return a.priority < b.priority;
            return a.slot < b.slot;
        });
    }

    bool PollWinMM(int controller_index, uint64_t now_ms, GamepadState& out) {
        if (!joy_get_pos) return false;

        if (winmm_devices.empty()) {
            if (now_ms && now_ms < next_winmm_scan_ms) return false;
            ScanWinMM();
            if (winmm_devices.empty()) {
                next_winmm_scan_ms = now_ms + 750;
                return false;
            }
        }

        if (static_cast<size_t>(controller_index) >= winmm_devices.size()) {
            return false;
        }

        WinMMDevice dev = winmm_devices[static_cast<size_t>(controller_index)];
        JOYINFOEX ji = {};
        ji.dwSize = sizeof(JOYINFOEX);
        ji.dwFlags = JOY_RETURNALL;
        if (joy_get_pos(dev.slot, &ji) != JOYERR_NOERROR) {
            ScanWinMM();
            if (static_cast<size_t>(controller_index) >= winmm_devices.size()) {
                next_winmm_scan_ms = now_ms + 750;
                return false;
            }
            dev = winmm_devices[static_cast<size_t>(controller_index)];
            if (joy_get_pos(dev.slot, &ji) != JOYERR_NOERROR) {
                winmm_devices.clear();
                next_winmm_scan_ms = now_ms + 750;
                return false;
            }
        }

        uint64_t sig = (static_cast<uint64_t>(ji.dwButtons) << 32) ^
                       (static_cast<uint64_t>(ji.dwPOV) << 16) ^
                       static_cast<uint64_t>(ji.dwXpos) ^
                       (static_cast<uint64_t>(ji.dwYpos) << 8) ^
                       (static_cast<uint64_t>(ji.dwZpos) << 20) ^
                       (static_cast<uint64_t>(ji.dwRpos) << 40);
        if (sig != last_winmm_sig) {
            ++winmm_packet;
            last_winmm_sig = sig;
        }

        const bool switch_sony = IsSwitchOrSonyVid(dev.vid);
        uint32_t btns = kBtnNone;
        const DWORD raw = ji.dwButtons;
        if (switch_sony) {
            if (raw & (1u << 0)) btns |= kBtnX;
            if (raw & (1u << 1)) btns |= kBtnA;
            if (raw & (1u << 2)) btns |= kBtnB;
            if (raw & (1u << 3)) btns |= kBtnY;
        } else {
            if (raw & (1u << 0)) btns |= kBtnA;
            if (raw & (1u << 1)) btns |= kBtnB;
            if (raw & (1u << 2)) btns |= kBtnX;
            if (raw & (1u << 3)) btns |= kBtnY;
        }
        if (raw & (1u << 4))  btns |= kBtnLB;
        if (raw & (1u << 5))  btns |= kBtnRB;
        if (raw & (1u << 8))  btns |= kBtnBack;
        if (raw & (1u << 9))  btns |= kBtnStart;
        if (raw & (1u << 10)) btns |= kBtnLeftThumb;
        if (raw & (1u << 11)) btns |= kBtnRightThumb;
        if (dev.caps & JOYCAPS_HASPOV) {
            btns |= PovToDpad(ji.dwPOV);
        }

        float lt = (raw & (1u << 6)) ? 1.0f : 0.0f;
        float rt = (raw & (1u << 7)) ? 1.0f : 0.0f;
        if ((dev.caps & JOYCAPS_HASU) && (dev.caps & JOYCAPS_HASV)) {
            lt = std::max(lt, NormalizeTriggerAxis(ji.dwUpos, dev.u_min, dev.u_max));
            rt = std::max(rt, NormalizeTriggerAxis(ji.dwVpos, dev.v_min, dev.v_max));
        }

        out.connected = true;
        out.packet_number = winmm_packet;
        out.buttons = btns;
        out.left_trigger = lt;
        out.right_trigger = rt;
        out.lx = NormalizeUnsignedAxis(ji.dwXpos, dev.x_min, dev.x_max, false);
        out.ly = NormalizeUnsignedAxis(ji.dwYpos, dev.y_min, dev.y_max, true);
        out.rx = (dev.caps & JOYCAPS_HASZ) ? NormalizeUnsignedAxis(ji.dwZpos, dev.z_min, dev.z_max, false) : 0.0f;
        out.ry = (dev.caps & JOYCAPS_HASR) ? NormalizeUnsignedAxis(ji.dwRpos, dev.r_min, dev.r_max, true) : 0.0f;
        std::snprintf(out.backend_label, sizeof(out.backend_label), "winmm:slot%u(%04x:%04x)",
                      dev.slot, static_cast<unsigned>(dev.vid), static_cast<unsigned>(dev.pid));
        return true;
    }
};

ControllerManager::~ControllerManager() {
    Shutdown();
}

void ControllerManager::Init(const std::wstring& mod_dir, const std::wstring& user_data_dir) {
    Shutdown();
    impl_ = new Impl();
    impl_->mod_dir = mod_dir;
    impl_->user_data_dir = user_data_dir;

    HRESULT hr = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    impl_->com_initialized = (hr == S_OK || hr == S_FALSE);

    impl_->InitXInput();
    impl_->InitSDL2();
    impl_->InitWinMM();
}

void ControllerManager::Shutdown() {
    if (!impl_) return;

    if (impl_->sdl_handle && impl_->sdl_close) {
        impl_->sdl_close(impl_->sdl_handle);
        impl_->sdl_handle = nullptr;
    }
    if (impl_->sdl_ready && impl_->sdl_quit_sub) {
        impl_->sdl_quit_sub(kSdlInitGameController);
        impl_->sdl_ready = false;
    }
    if (impl_->sdl_dll) {
        FreeLibrary(impl_->sdl_dll);
        impl_->sdl_dll = nullptr;
    }
    if (impl_->xinput_dll) {
        FreeLibrary(impl_->xinput_dll);
        impl_->xinput_dll = nullptr;
    }
    if (impl_->winmm_dll) {
        FreeLibrary(impl_->winmm_dll);
        impl_->winmm_dll = nullptr;
    }
    if (impl_->com_initialized) {
        CoUninitialize();
        impl_->com_initialized = false;
    }
    delete impl_;
    impl_ = nullptr;
}

bool ControllerManager::Poll(int backend_mode, int controller_index, uint64_t now_ms, GamepadState& out_state) {
    out_state = GamepadState{};
    if (!impl_) return false;

    if (backend_mode == 1) {
        if (impl_->PollXInput(controller_index, false, out_state)) {
            impl_->active_backend = 1;
            return true;
        }
        impl_->active_backend = 0;
        return false;
    }
    if (backend_mode == 2) {
        if (impl_->PollSDL2(controller_index, out_state)) {
            impl_->active_backend = 2;
            return true;
        }
        impl_->active_backend = 0;
        return false;
    }
    if (backend_mode == 3) {
        if (impl_->PollWinMM(controller_index, now_ms, out_state)) {
            impl_->active_backend = 3;
            return true;
        }
        impl_->active_backend = 0;
        return false;
    }

    // Auto mode: poll active backend immediately; if disconnected, probe XInput -> SDL2 -> WinMM.
    if (impl_->active_backend == 1 && impl_->PollXInput(controller_index, true, out_state)) return true;
    if (impl_->active_backend == 2 && impl_->PollSDL2(controller_index, out_state)) return true;
    if (impl_->active_backend == 3 && impl_->PollWinMM(controller_index, now_ms, out_state)) return true;
    impl_->active_backend = 0;

    if (now_ms && now_ms < impl_->next_auto_probe_ms) {
        return false;
    }
    if (impl_->PollXInput(controller_index, true, out_state)) {
        impl_->active_backend = 1;
        return true;
    }
    if (impl_->PollSDL2(controller_index, out_state)) {
        impl_->active_backend = 2;
        return true;
    }
    if (impl_->PollWinMM(controller_index, now_ms, out_state)) {
        impl_->active_backend = 3;
        return true;
    }
    impl_->next_auto_probe_ms = now_ms + 250;
    return false;
}

void ControllerManager::PulseRumble(uint16_t strength, uint32_t duration_ms) {
    if (!impl_) return;
    if (impl_->active_backend == 1 && impl_->xinput_set && impl_->last_xinput_slot >= 0) {
        XINPUT_VIBRATION_POD vib = {strength, strength};
        impl_->xinput_set(static_cast<DWORD>(impl_->last_xinput_slot), &vib);
        Sleep(duration_ms);
        XINPUT_VIBRATION_POD zero = {0, 0};
        impl_->xinput_set(static_cast<DWORD>(impl_->last_xinput_slot), &zero);
    } else if (impl_->active_backend == 2 && impl_->sdl_rumble && impl_->sdl_handle) {
        impl_->sdl_rumble(impl_->sdl_handle, strength, strength, duration_ms);
    }
}

}  // namespace rotulus
