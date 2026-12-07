#pragma once

#include <array>
#include <cstdint>

namespace rotulus {

inline constexpr uint32_t kRotulusExtraInfo = 0x524F5455u;  // "ROTU"

enum ButtonMask : uint32_t {
    kBtnNone       = 0,
    kBtnDpadUp     = 1u << 0,
    kBtnDpadDown   = 1u << 1,
    kBtnDpadLeft   = 1u << 2,
    kBtnDpadRight  = 1u << 3,
    kBtnStart      = 1u << 4,
    kBtnBack       = 1u << 5,
    kBtnLeftThumb  = 1u << 6,
    kBtnRightThumb = 1u << 7,
    kBtnLB         = 1u << 8,
    kBtnRB         = 1u << 9,
    kBtnA          = 1u << 12,
    kBtnB          = 1u << 13,
    kBtnX          = 1u << 14,
    kBtnY          = 1u << 15,
};

enum OutputCode : uint16_t {
    kOutNone        = 0,
    kOutMouseLeft   = 256,
    kOutMouseRight  = 257,
    kOutMouseMiddle = 258,
    kOutMouseX1     = 259,
    kOutMouseX2     = 260,
};

enum class ActionMode : uint8_t {
    Hold   = 0,
    Pulse  = 1,
    Toggle = 2,
};

enum ActionId : uint8_t {
    kActMoveForward = 0,
    kActMoveLeft,
    kActMoveBack,
    kActMoveRight,
    kActRightTrigger,
    kActLeftTrigger,
    kActRightShoulder,
    kActLeftShoulder,
    kActWest,
    kActSouth,
    kActNorth,
    kActEast,
    kActDpadUp,
    kActDpadDown,
    kActDpadLeft,
    kActDpadRight,
    kActLeftStick,
    kActRightStick,
    kActBack,
    kActStart,
    kActionCount,
};

struct ActionMeta {
    ActionId id;
    const char* ini_name;
    uint16_t default_code;
    ActionMode default_mode;
};

inline constexpr std::array<ActionMeta, kActionCount> kActionTable = {{
    {kActMoveForward,   "MoveForward",   'W',            ActionMode::Hold},
    {kActMoveLeft,      "MoveLeft",      'A',            ActionMode::Hold},
    {kActMoveBack,      "MoveBack",      'S',            ActionMode::Hold},
    {kActMoveRight,     "MoveRight",     'D',            ActionMode::Hold},
    {kActRightTrigger,  "RightTrigger",  kOutMouseLeft,  ActionMode::Hold},
    {kActLeftTrigger,   "LeftTrigger",   kOutMouseRight, ActionMode::Hold},
    {kActRightShoulder, "RightShoulder", 'V',            ActionMode::Pulse},  // Recenter Camera
    {kActLeftShoulder,  "LeftShoulder",  164,            ActionMode::Hold},   // LALT
    {kActWest,          "West",          9,              ActionMode::Pulse},  // TAB
    {kActSouth,         "South",         'Q',            ActionMode::Hold},   // A / Cross -> Use Power
    {kActNorth,         "North",         'I',            ActionMode::Pulse},
    {kActEast,          "East",          32,             ActionMode::Hold},   // SPACE
    {kActDpadUp,        "DpadUp",        'F',            ActionMode::Pulse},  // Flip Weapon
    {kActDpadDown,      "DpadDown",      'R',            ActionMode::Pulse},  // Switch Weapon
    {kActDpadLeft,      "DpadLeft",      37,             ActionMode::Hold},   // LEFT
    {kActDpadRight,     "DpadRight",     39,             ActionMode::Hold},   // RIGHT
    {kActLeftStick,     "LeftStick",     160,            ActionMode::Hold},   // LSHIFT (Sprint / Modifier)
    {kActRightStick,    "RightStick",    'X',            ActionMode::Toggle}, // Crouch (toggle)
    {kActBack,          "Back",          'K',            ActionMode::Pulse},  // Skill Tree
    {kActStart,         "Start",         27,             ActionMode::Pulse},  // ESC
}};

struct ActionBinding {
    uint16_t output_code = kOutNone;
    ActionMode mode = ActionMode::Hold;
};

struct GamepadState {
    bool connected = false;
    uint32_t packet_number = 0;
    uint32_t buttons = 0;
    float left_trigger = 0.0f;
    float right_trigger = 0.0f;
    float lx = 0.0f;
    float ly = 0.0f;
    float rx = 0.0f;
    float ry = 0.0f;
    char backend_label[64] = "none";
};

inline constexpr int kCurrentConfigVersion = 3;

struct RotulusConfig {
    // [General]
    int config_version = kCurrentConfigVersion;
    bool enabled = true;
    int backend = 0;            // 0=Auto (XInput/Steam -> SDL2 -> WinMM), 1=XInput, 2=SDL2, 3=WinMM
    int controller_index = 0;   // 0..3
    int poll_hz = 120;          // 60..500 (120Hz = crisp combat + zero menu lag)
    int auto_connect_rest_ms = 200;
    uint16_t toggle_key_vk = 119;  // F8
    bool toggle_chord_back_start = true;
    bool toggle_beep = true;
    bool toggle_rumble = true;
    int log_level = 1;          // 0=Error, 1=Info, 2=Debug

    // [Movement]
    float left_deadzone_pct = 16.0f;
    float move_threshold_pct = 20.0f;
    float sector_hysteresis_deg = 6.0f;
    float trigger_threshold_pct = 25.0f;
    float trigger_release_pct = 12.0f;

    // [Cursor]
    float right_deadzone_pct = 12.0f;
    float cursor_speed = 950.0f;
    float cursor_curve = 1.6f;
    float cursor_smoothing_ms = 12.0f;
    bool invert_y = false;
    bool clamp_to_client = true;
    int client_margin_px = 0;
    bool locked_camera_mode = true;
    bool start_in_free_cursor = false;
    uint16_t free_cursor_toggle_vk = 120;  // F9
    uint32_t free_cursor_toggle_buttons = kBtnLB | kBtnBack;
    bool direct_camera_tie = true;
    bool direct_camera_tie_continuous = false;
    float direct_tie_deadzone_deg = 1.0f;
    float camera_yaw_speed_deg = 180.0f;
    bool invert_camera_x = false;
    bool right_stick_freelook_toggle = false;
    uint16_t locked_camera_align_code = 'V';
    float locked_camera_settle_ms = 260.0f;
    float camera_turn_threshold = 0.15f;
    int locked_forward_offset_px = 140;
    int locked_aim_radius_x = 360;
    int locked_aim_radius_y = 180;
    float locked_servo_gain = 0.50f;
    int locked_servo_max_step_px = 36;

    // [Bindings] & [Modes]
    std::array<ActionBinding, kActionCount> bindings{};

    static RotulusConfig Defaults() {
        RotulusConfig cfg;
        for (size_t i = 0; i < kActionCount; ++i) {
            cfg.bindings[i].output_code = kActionTable[i].default_code;
            cfg.bindings[i].mode = kActionTable[i].default_mode;
        }
        return cfg;
    }
};

}  // namespace rotulus
