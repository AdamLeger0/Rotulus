#include "rotulus_config.h"

#include <algorithm>
#include <cctype>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <sstream>

namespace rotulus {

namespace {

std::string Trim(std::string s) {
    auto not_space = [](unsigned char c) { return !std::isspace(c); };
    s.erase(s.begin(), std::find_if(s.begin(), s.end(), not_space));
    s.erase(std::find_if(s.rbegin(), s.rend(), not_space).base(), s.end());
    return s;
}

std::string ToUpper(std::string s) {
    for (char& ch : s) {
        ch = static_cast<char>(std::toupper(static_cast<unsigned char>(ch)));
    }
    return s;
}

bool EnsureDirectoryRecursive(const std::wstring& dir) {
    if (dir.empty()) {
        return false;
    }
    DWORD attrs = GetFileAttributesW(dir.c_str());
    if (attrs != INVALID_FILE_ATTRIBUTES && (attrs & FILE_ATTRIBUTE_DIRECTORY)) {
        return true;
    }
    const size_t slash = dir.find_last_of(L"\\/");
    if (slash != std::wstring::npos && slash > 2) {
        EnsureDirectoryRecursive(dir.substr(0, slash));
    }
    if (CreateDirectoryW(dir.c_str(), nullptr)) {
        return true;
    }
    return GetLastError() == ERROR_ALREADY_EXISTS;
}

std::wstring GetEnvVarW(const wchar_t* name) {
    DWORD needed = GetEnvironmentVariableW(name, nullptr, 0);
    if (needed == 0) {
        return L"";
    }
    std::wstring buf(needed, L'\0');
    DWORD written = GetEnvironmentVariableW(name, buf.data(), needed);
    if (written == 0) {
        return L"";
    }
    buf.resize(written);
    return buf;
}

template <typename T>
T ClampVal(T v, T lo, T hi) {
    return (v < lo) ? lo : ((v > hi) ? hi : v);
}

bool ParseBool(const std::string& val, bool fallback) {
    std::string u = ToUpper(Trim(val));
    if (u == "1" || u == "TRUE" || u == "YES" || u == "ON") return true;
    if (u == "0" || u == "FALSE" || u == "NO" || u == "OFF") return false;
    return fallback;
}

int ParseInt(const std::string& val, int fallback) {
    std::string t = Trim(val);
    if (t.empty()) return fallback;
    char* end = nullptr;
    long parsed = std::strtol(t.c_str(), &end, 10);
    if (end == t.c_str() || *end != '\0') return fallback;
    return static_cast<int>(parsed);
}

float ParseFloat(const std::string& val, float fallback) {
    std::string t = Trim(val);
    if (t.empty()) return fallback;
    char* end = nullptr;
    float parsed = std::strtof(t.c_str(), &end);
    if (end == t.c_str() || *end != '\0') return fallback;
    return parsed;
}

struct KeyNameEntry {
    const char* name;
    uint16_t code;
};

constexpr KeyNameEntry kNamedCodes[] = {
    {"NONE", kOutNone},
    {"DISABLED", kOutNone},
    {"TAB", 9},
    {"ENTER", 13},
    {"RETURN", 13},
    {"ESC", 27},
    {"ESCAPE", 27},
    {"SPACE", 32},
    {"LEFT", 37},
    {"UP", 38},
    {"RIGHT", 39},
    {"DOWN", 40},
    {"SHIFT", 160},
    {"LSHIFT", 160},
    {"RSHIFT", 161},
    {"CTRL", 162},
    {"CONTROL", 162},
    {"LCTRL", 162},
    {"LCONTROL", 162},
    {"RCTRL", 163},
    {"RCONTROL", 163},
    {"ALT", 164},
    {"LMENU", 164},
    {"LALT", 164},
    {"RMENU", 165},
    {"RALT", 165},
    {"MOUSE_LEFT", kOutMouseLeft},
    {"LMB", kOutMouseLeft},
    {"MOUSE_RIGHT", kOutMouseRight},
    {"RMB", kOutMouseRight},
    {"MOUSE_MIDDLE", kOutMouseMiddle},
    {"MMB", kOutMouseMiddle},
    {"MOUSE_X1", kOutMouseX1},
    {"MOUSE_X2", kOutMouseX2},
};

void ClampConfig(RotulusConfig& cfg) {
    cfg.backend = ClampVal(cfg.backend, 0, 3);
    cfg.controller_index = ClampVal(cfg.controller_index, 0, 3);
    cfg.poll_hz = ClampVal(cfg.poll_hz, 60, 500);
    cfg.auto_connect_rest_ms = ClampVal(cfg.auto_connect_rest_ms, 0, 2000);
    cfg.log_level = ClampVal(cfg.log_level, 0, 2);

    cfg.left_deadzone_pct = ClampVal(cfg.left_deadzone_pct, 0.0f, 80.0f);
    cfg.move_threshold_pct = ClampVal(cfg.move_threshold_pct, 5.0f, 90.0f);
    cfg.sector_hysteresis_deg = ClampVal(cfg.sector_hysteresis_deg, 0.0f, 20.0f);
    cfg.trigger_threshold_pct = ClampVal(cfg.trigger_threshold_pct, 5.0f, 95.0f);
    cfg.trigger_release_pct = ClampVal(cfg.trigger_release_pct, 1.0f, cfg.trigger_threshold_pct - 1.0f);

    cfg.right_deadzone_pct = ClampVal(cfg.right_deadzone_pct, 0.0f, 80.0f);
    cfg.cursor_speed = ClampVal(cfg.cursor_speed, 100.0f, 3000.0f);
    cfg.cursor_curve = ClampVal(cfg.cursor_curve, 0.5f, 4.0f);
    cfg.cursor_smoothing_ms = ClampVal(cfg.cursor_smoothing_ms, 0.0f, 100.0f);
    cfg.client_margin_px = ClampVal(cfg.client_margin_px, 0, 100);
    cfg.direct_tie_deadzone_deg = ClampVal(cfg.direct_tie_deadzone_deg, 0.0f, 45.0f);
    cfg.camera_yaw_speed_deg = ClampVal(cfg.camera_yaw_speed_deg, 30.0f, 540.0f);
    cfg.locked_camera_settle_ms = ClampVal(cfg.locked_camera_settle_ms, 0.0f, 1000.0f);
    cfg.camera_turn_threshold = ClampVal(cfg.camera_turn_threshold, 0.05f, 0.90f);
    cfg.locked_forward_offset_px = ClampVal(cfg.locked_forward_offset_px, -300, 300);
    cfg.locked_aim_radius_x = ClampVal(cfg.locked_aim_radius_x, 40, 800);
    cfg.locked_aim_radius_y = ClampVal(cfg.locked_aim_radius_y, 40, 600);
    cfg.locked_servo_gain = ClampVal(cfg.locked_servo_gain, 0.10f, 1.0f);
    cfg.locked_servo_max_step_px = ClampVal(cfg.locked_servo_max_step_px, 4, 120);
}

}  // namespace

std::wstring ResolveConfigPath() {
    std::wstring override_path = GetEnvVarW(L"ROTULUS_CONFIG_PATH");
    if (!override_path.empty()) {
        return override_path;
    }
    std::wstring appdata = GetEnvVarW(L"APPDATA");
    if (!appdata.empty()) {
        return appdata + L"\\Rotulus\\rotulus.ini";
    }
    return L"rotulus.ini";
}

std::wstring ResolveLogPath() {
    std::wstring cfg_path = ResolveConfigPath();
    const size_t slash = cfg_path.find_last_of(L"\\/");
    if (slash != std::wstring::npos) {
        return cfg_path.substr(0, slash) + L"\\rotulus.log";
    }
    return L"rotulus.log";
}

uint16_t ParseOutputCode(const std::string& text, uint16_t fallback) {
    std::string u = ToUpper(Trim(text));
    if (u.empty()) {
        return fallback;
    }
    for (const auto& entry : kNamedCodes) {
        if (u == entry.name) {
            return entry.code;
        }
    }
    if (u.size() == 1 && (u[0] >= 'A' && u[0] <= 'Z')) {
        return static_cast<uint16_t>(u[0]);
    }
    if (u[0] == 'F' && u.size() >= 2 && u.size() <= 3) {
        int fn = ParseInt(u.substr(1), -1);
        if (fn >= 1 && fn <= 24) {
            return static_cast<uint16_t>(111 + fn);
        }
    }
    if (u.rfind("VK:", 0) == 0) {
        int n = ParseInt(u.substr(3), -1);
        if (n >= 1 && n <= 254) {
            return static_cast<uint16_t>(n);
        }
    }
    int num = ParseInt(u, -1);
    if (num == 0 || (num >= 1 && num <= 254) || (num >= 256 && num <= 260)) {
        return static_cast<uint16_t>(num);
    }
    return fallback;
}

std::string FormatOutputCode(uint16_t code) {
    if (code == kOutNone) return "NONE";
    switch (code) {
        case 9: return "TAB";
        case 13: return "ENTER";
        case 27: return "ESC";
        case 32: return "SPACE";
        case 37: return "LEFT";
        case 38: return "UP";
        case 39: return "RIGHT";
        case 40: return "DOWN";
        case 16:
        case 160: return "SHIFT";
        case 161: return "RSHIFT";
        case 17:
        case 162: return "CTRL";
        case 163: return "RCTRL";
        case 18:
        case 164: return "ALT";
        case 165: return "RALT";
        case kOutMouseLeft: return "MOUSE_LEFT";
        case kOutMouseRight: return "MOUSE_RIGHT";
        case kOutMouseMiddle: return "MOUSE_MIDDLE";
        case kOutMouseX1: return "MOUSE_X1";
        case kOutMouseX2: return "MOUSE_X2";
        default: break;
    }
    if (code >= 'A' && code <= 'Z') {
        return std::string(1, static_cast<char>(code));
    }
    if (code >= 112 && code <= 135) {
        return "F" + std::to_string(code - 111);
    }
    return "VK:" + std::to_string(code);
}

namespace {

struct ButtonMaskEntry {
    const char* name;
    uint32_t bit;
};

constexpr ButtonMaskEntry kButtonMaskEntries[] = {
    {"LB", kBtnLB},
    {"L1", kBtnLB},
    {"RB", kBtnRB},
    {"R1", kBtnRB},
    {"BACK", kBtnBack},
    {"SELECT", kBtnBack},
    {"START", kBtnStart},
    {"MENU", kBtnStart},
    {"L3", kBtnLeftThumb},
    {"LS", kBtnLeftThumb},
    {"R3", kBtnRightThumb},
    {"RS", kBtnRightThumb},
    {"A", kBtnA},
    {"B", kBtnB},
    {"X", kBtnX},
    {"Y", kBtnY},
    {"DPAD_UP", kBtnDpadUp},
    {"DPAD_DOWN", kBtnDpadDown},
    {"DPAD_LEFT", kBtnDpadLeft},
    {"DPAD_RIGHT", kBtnDpadRight},
};

}  // namespace

uint32_t ParseButtonMask(const std::string& text, uint32_t fallback) {
    std::string u = ToUpper(Trim(text));
    if (u.empty()) {
        return fallback;
    }
    if (u == "NONE" || u == "DISABLED" || u == "0") {
        return kBtnNone;
    }

    uint32_t result = 0;
    std::stringstream ss(u);
    std::string token;
    while (std::getline(ss, token, '+')) {
        token = Trim(token);
        if (token.empty()) continue;
        bool matched = false;
        for (const auto& entry : kButtonMaskEntries) {
            if (token == entry.name) {
                result |= entry.bit;
                matched = true;
                break;
            }
        }
        if (!matched) {
            return fallback;
        }
    }
    return (result != 0) ? result : fallback;
}

std::string FormatButtonMask(uint32_t mask) {
    if (mask == kBtnNone) {
        return "NONE";
    }
    struct FormatEntry {
        uint32_t bit;
        const char* name;
    };
    static constexpr FormatEntry kOrder[] = {
        {kBtnLB, "LB"},
        {kBtnRB, "RB"},
        {kBtnBack, "BACK"},
        {kBtnStart, "START"},
        {kBtnLeftThumb, "L3"},
        {kBtnRightThumb, "R3"},
        {kBtnA, "A"},
        {kBtnB, "B"},
        {kBtnX, "X"},
        {kBtnY, "Y"},
        {kBtnDpadUp, "DPAD_UP"},
        {kBtnDpadDown, "DPAD_DOWN"},
        {kBtnDpadLeft, "DPAD_LEFT"},
        {kBtnDpadRight, "DPAD_RIGHT"},
    };
    std::string out;
    for (const auto& entry : kOrder) {
        if ((mask & entry.bit) != 0) {
            if (!out.empty()) {
                out += "+";
            }
            out += entry.name;
        }
    }
    return out.empty() ? "NONE" : out;
}

bool LoadConfigFile(const std::wstring& path, RotulusConfig& out_cfg) {
    out_cfg = RotulusConfig::Defaults();
    out_cfg.config_version = 1;
    std::ifstream in(path);
    if (!in.is_open()) {
        return false;
    }

    std::string section;
    std::string line;
    while (std::getline(in, line)) {
        // Strip UTF-8 BOM if present on first line
        if (line.size() >= 3 && static_cast<unsigned char>(line[0]) == 0xEF &&
            static_cast<unsigned char>(line[1]) == 0xBB && static_cast<unsigned char>(line[2]) == 0xBF) {
            line.erase(0, 3);
        }
        const size_t comment_pos = line.find_first_of(";#");
        if (comment_pos != std::string::npos) {
            line.erase(comment_pos);
        }
        line = Trim(line);
        if (line.empty()) continue;

        if (line.front() == '[' && line.back() == ']') {
            section = ToUpper(Trim(line.substr(1, line.size() - 2)));
            continue;
        }

        const size_t eq = line.find('=');
        if (eq == std::string::npos) continue;

        const std::string key = Trim(line.substr(0, eq));
        const std::string val = Trim(line.substr(eq + 1));
        const std::string ukey = ToUpper(key);

        if (section == "GENERAL") {
            if (ukey == "CONFIGVERSION") out_cfg.config_version = ParseInt(val, out_cfg.config_version);
            else if (ukey == "ENABLED") out_cfg.enabled = ParseBool(val, out_cfg.enabled);
            else if (ukey == "BACKEND") out_cfg.backend = ParseInt(val, out_cfg.backend);
            else if (ukey == "CONTROLLERINDEX") out_cfg.controller_index = ParseInt(val, out_cfg.controller_index);
            else if (ukey == "POLLHZ") out_cfg.poll_hz = ParseInt(val, out_cfg.poll_hz);
            else if (ukey == "AUTOCONNECTRESTMS") out_cfg.auto_connect_rest_ms = ParseInt(val, out_cfg.auto_connect_rest_ms);
            else if (ukey == "TOGGLEKEY") out_cfg.toggle_key_vk = ParseOutputCode(val, out_cfg.toggle_key_vk);
            else if (ukey == "TOGGLECHORDBACKSTART") out_cfg.toggle_chord_back_start = ParseBool(val, out_cfg.toggle_chord_back_start);
            else if (ukey == "TOGGLEBEEP") out_cfg.toggle_beep = ParseBool(val, out_cfg.toggle_beep);
            else if (ukey == "TOGGLERUMBLE") out_cfg.toggle_rumble = ParseBool(val, out_cfg.toggle_rumble);
            else if (ukey == "LOGLEVEL") out_cfg.log_level = ParseInt(val, out_cfg.log_level);
        } else if (section == "MOVEMENT") {
            if (ukey == "LEFTDEADZONEPERCENT") out_cfg.left_deadzone_pct = ParseFloat(val, out_cfg.left_deadzone_pct);
            else if (ukey == "MOVETHRESHOLDPERCENT") out_cfg.move_threshold_pct = ParseFloat(val, out_cfg.move_threshold_pct);
            else if (ukey == "SECTORHYSTERESISDEG") out_cfg.sector_hysteresis_deg = ParseFloat(val, out_cfg.sector_hysteresis_deg);
            else if (ukey == "TRIGGERTHRESHOLDPERCENT") out_cfg.trigger_threshold_pct = ParseFloat(val, out_cfg.trigger_threshold_pct);
            else if (ukey == "TRIGGERRELEASEPERCENT") out_cfg.trigger_release_pct = ParseFloat(val, out_cfg.trigger_release_pct);
        } else if (section == "CURSOR") {
            if (ukey == "RIGHTDEADZONEPERCENT") out_cfg.right_deadzone_pct = ParseFloat(val, out_cfg.right_deadzone_pct);
            else if (ukey == "CURSORSPEED") out_cfg.cursor_speed = ParseFloat(val, out_cfg.cursor_speed);
            else if (ukey == "CURSORCURVE") out_cfg.cursor_curve = ParseFloat(val, out_cfg.cursor_curve);
            else if (ukey == "CURSORSMOOTHINGMS") out_cfg.cursor_smoothing_ms = ParseFloat(val, out_cfg.cursor_smoothing_ms);
            else if (ukey == "INVERTY") out_cfg.invert_y = ParseBool(val, out_cfg.invert_y);
            else if (ukey == "CLAMPTOCLIENT") out_cfg.clamp_to_client = ParseBool(val, out_cfg.clamp_to_client);
            else if (ukey == "CLIENTMARGINPX") out_cfg.client_margin_px = ParseInt(val, out_cfg.client_margin_px);
            else if (ukey == "LOCKEDCAMERAMODE") out_cfg.locked_camera_mode = ParseBool(val, out_cfg.locked_camera_mode);
            else if (ukey == "STARTINFREECURSOR") out_cfg.start_in_free_cursor = ParseBool(val, out_cfg.start_in_free_cursor);
            else if (ukey == "FREECURSORTOGGLEKEY") out_cfg.free_cursor_toggle_vk = ParseOutputCode(val, out_cfg.free_cursor_toggle_vk);
            else if (ukey == "FREECURSORTOGGLEBUTTON") out_cfg.free_cursor_toggle_buttons = ParseButtonMask(val, out_cfg.free_cursor_toggle_buttons);
            else if (ukey == "DIRECTCAMERATIE") out_cfg.direct_camera_tie = ParseBool(val, out_cfg.direct_camera_tie);
            else if (ukey == "DIRECTCAMERATIECONTINUOUS") out_cfg.direct_camera_tie_continuous = ParseBool(val, out_cfg.direct_camera_tie_continuous);
            else if (ukey == "DIRECTTIEDEADZONEDEG") out_cfg.direct_tie_deadzone_deg = ParseFloat(val, out_cfg.direct_tie_deadzone_deg);
            else if (ukey == "CAMERAYAWSPEEDDEG") out_cfg.camera_yaw_speed_deg = ParseFloat(val, out_cfg.camera_yaw_speed_deg);
            else if (ukey == "INVERTCAMERAX") out_cfg.invert_camera_x = ParseBool(val, out_cfg.invert_camera_x);
            else if (ukey == "RIGHTSTICKFREELOOKTOGGLE") out_cfg.right_stick_freelook_toggle = ParseBool(val, out_cfg.right_stick_freelook_toggle);
            else if (ukey == "LOCKEDCAMERAALIGNKEY") out_cfg.locked_camera_align_code = ParseOutputCode(val, out_cfg.locked_camera_align_code);
            else if (ukey == "LOCKEDCAMERASETTLEMS") out_cfg.locked_camera_settle_ms = ParseFloat(val, out_cfg.locked_camera_settle_ms);
            else if (ukey == "CAMERATURNTHRESHOLD") out_cfg.camera_turn_threshold = ParseFloat(val, out_cfg.camera_turn_threshold);
            else if (ukey == "LOCKEDFORWARDOFFSETPX") out_cfg.locked_forward_offset_px = ParseInt(val, out_cfg.locked_forward_offset_px);
            else if (ukey == "LOCKEDAIMRADIUSX") out_cfg.locked_aim_radius_x = ParseInt(val, out_cfg.locked_aim_radius_x);
            else if (ukey == "LOCKEDAIMRADIUSY") out_cfg.locked_aim_radius_y = ParseInt(val, out_cfg.locked_aim_radius_y);
            else if (ukey == "LOCKEDSERVOGAIN") out_cfg.locked_servo_gain = ParseFloat(val, out_cfg.locked_servo_gain);
            else if (ukey == "LOCKEDSERVOMAXSTEPPX") out_cfg.locked_servo_max_step_px = ParseInt(val, out_cfg.locked_servo_max_step_px);
        } else if (section == "BINDINGS") {
            for (size_t i = 0; i < kActionCount; ++i) {
                if (ukey == ToUpper(kActionTable[i].ini_name)) {
                    out_cfg.bindings[i].output_code = ParseOutputCode(val, out_cfg.bindings[i].output_code);
                    break;
                }
            }
        } else if (section == "MODES") {
            for (size_t i = 0; i < kActionCount; ++i) {
                if (ukey == ToUpper(kActionTable[i].ini_name)) {
                    int m = ParseInt(val, static_cast<int>(out_cfg.bindings[i].mode));
                    if (m >= 0 && m <= 2) {
                        out_cfg.bindings[i].mode = static_cast<ActionMode>(m);
                    }
                    break;
                }
            }
        }
    }

    ClampConfig(out_cfg);
    return true;
}

bool SaveConfigFile(const std::wstring& path, const RotulusConfig& raw_cfg) {
    RotulusConfig cfg = raw_cfg;
    ClampConfig(cfg);

    const size_t slash = path.find_last_of(L"\\/");
    if (slash != std::wstring::npos) {
        EnsureDirectoryRecursive(path.substr(0, slash));
    }

    const std::wstring tmp_path = path + L".tmp";
    {
        std::ofstream out(tmp_path, std::ios::trunc);
        if (!out.is_open()) {
            return false;
        }
        out << "; Rotulus Controller Configuration (Exanima Singleplayer & UEMM Co-op)\n"
            << "; Press F8 or Back+Start in-game anytime to pause/resume controller input.\n\n"
            << "[General]\n"
            << "ConfigVersion=" << kCurrentConfigVersion << "\n"
            << "Enabled=" << (cfg.enabled ? 1 : 0) << "\n"
            << "Backend=" << cfg.backend << "\n"
            << "ControllerIndex=" << cfg.controller_index << "\n"
            << "PollHz=" << cfg.poll_hz << "\n"
            << "AutoConnectRestMs=" << cfg.auto_connect_rest_ms << "\n"
            << "ToggleKey=" << FormatOutputCode(cfg.toggle_key_vk) << "\n"
            << "ToggleChordBackStart=" << (cfg.toggle_chord_back_start ? 1 : 0) << "\n"
            << "ToggleBeep=" << (cfg.toggle_beep ? 1 : 0) << "\n"
            << "ToggleRumble=" << (cfg.toggle_rumble ? 1 : 0) << "\n"
            << "LogLevel=" << cfg.log_level << "\n\n"
            << "[Movement]\n"
            << "LeftDeadzonePercent=" << cfg.left_deadzone_pct << "\n"
            << "MoveThresholdPercent=" << cfg.move_threshold_pct << "\n"
            << "SectorHysteresisDeg=" << cfg.sector_hysteresis_deg << "\n"
            << "TriggerThresholdPercent=" << cfg.trigger_threshold_pct << "\n"
            << "TriggerReleasePercent=" << cfg.trigger_release_pct << "\n\n"
            << "[Cursor]\n"
            << "RightDeadzonePercent=" << cfg.right_deadzone_pct << "\n"
            << "CursorSpeed=" << cfg.cursor_speed << "\n"
            << "CursorCurve=" << cfg.cursor_curve << "\n"
            << "CursorSmoothingMs=" << cfg.cursor_smoothing_ms << "\n"
            << "InvertY=" << (cfg.invert_y ? 1 : 0) << "\n"
            << "ClampToClient=" << (cfg.clamp_to_client ? 1 : 0) << "\n"
            << "ClientMarginPx=" << cfg.client_margin_px << "\n"
            << "LockedCameraMode=" << (cfg.locked_camera_mode ? 1 : 0) << "\n"
            << "StartInFreeCursor=" << (cfg.start_in_free_cursor ? 1 : 0) << "\n"
            << "FreeCursorToggleKey=" << FormatOutputCode(cfg.free_cursor_toggle_vk) << "\n"
            << "FreeCursorToggleButton=" << FormatButtonMask(cfg.free_cursor_toggle_buttons) << "\n"
            << "DirectCameraTie=" << (cfg.direct_camera_tie ? 1 : 0) << "\n"
            << "DirectCameraTieContinuous=" << (cfg.direct_camera_tie_continuous ? 1 : 0) << "\n"
            << "DirectTieDeadzoneDeg=" << cfg.direct_tie_deadzone_deg << "\n"
            << "CameraYawSpeedDeg=" << cfg.camera_yaw_speed_deg << "\n"
            << "InvertCameraX=" << (cfg.invert_camera_x ? 1 : 0) << "\n"
            << "RightStickFreelookToggle=" << (cfg.right_stick_freelook_toggle ? 1 : 0) << "\n"
            << "LockedCameraAlignKey=" << FormatOutputCode(cfg.locked_camera_align_code) << "\n"
            << "LockedCameraSettleMs=" << cfg.locked_camera_settle_ms << "\n"
            << "CameraTurnThreshold=" << cfg.camera_turn_threshold << "\n"
            << "LockedForwardOffsetPx=" << cfg.locked_forward_offset_px << "\n"
            << "LockedAimRadiusX=" << cfg.locked_aim_radius_x << "\n"
            << "LockedAimRadiusY=" << cfg.locked_aim_radius_y << "\n"
            << "LockedServoGain=" << cfg.locked_servo_gain << "\n"
            << "LockedServoMaxStepPx=" << cfg.locked_servo_max_step_px << "\n\n"
            << "[Bindings]\n";
        for (size_t i = 0; i < kActionCount; ++i) {
            out << kActionTable[i].ini_name << "=" << FormatOutputCode(cfg.bindings[i].output_code) << "\n";
        }
        out << "\n[Modes]\n"
            << "; 0=Hold, 1=Pulse, 2=Toggle\n";
        for (size_t i = 0; i < kActionCount; ++i) {
            out << kActionTable[i].ini_name << "=" << static_cast<int>(cfg.bindings[i].mode) << "\n";
        }
    }

    return MoveFileExW(tmp_path.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING) != 0;
}

bool EnsureDefaultConfigFile(const std::wstring& path, RotulusConfig& out_cfg) {
    if (GetFileAttributesW(path.c_str()) != INVALID_FILE_ATTRIBUTES) {
        RotulusConfig loaded;
        if (!LoadConfigFile(path, loaded)) {
            return false;
        }
        if (loaded.config_version >= kCurrentConfigVersion) {
            out_cfg = loaded;
            return true;
        }

        // One-time migration from older INI -> current defaults while preserving user tuning.
        const std::wstring backup_path =
            path + L".v" + std::to_wstring(loaded.config_version) + L".bak";
        CopyFileW(path.c_str(), backup_path.c_str(), TRUE);

        RotulusConfig migrated = RotulusConfig::Defaults();
        migrated.config_version = kCurrentConfigVersion;
        migrated.backend = loaded.backend;
        migrated.controller_index = loaded.controller_index;
        migrated.poll_hz = loaded.poll_hz;
        migrated.toggle_beep = loaded.toggle_beep;
        migrated.toggle_rumble = loaded.toggle_rumble;
        migrated.invert_y = loaded.invert_y;
        migrated.invert_camera_x = loaded.invert_camera_x;
        migrated.camera_yaw_speed_deg = loaded.camera_yaw_speed_deg;
        migrated.cursor_speed = loaded.cursor_speed;
        migrated.left_deadzone_pct = loaded.left_deadzone_pct;
        migrated.right_deadzone_pct = loaded.right_deadzone_pct;

        out_cfg = migrated;
        return SaveConfigFile(path, out_cfg);
    }
    out_cfg = RotulusConfig::Defaults();
    return SaveConfigFile(path, out_cfg);
}

uint64_t GetFileModifiedTick(const std::wstring& path) {
    WIN32_FILE_ATTRIBUTE_DATA data = {};
    if (!GetFileAttributesExW(path.c_str(), GetFileExInfoStandard, &data)) {
        return 0;
    }
    return (static_cast<uint64_t>(data.ftLastWriteTime.dwHighDateTime) << 32) |
           static_cast<uint64_t>(data.ftLastWriteTime.dwLowDateTime);
}

}  // namespace rotulus
