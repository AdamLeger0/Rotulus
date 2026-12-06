#pragma once

#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <string>

#include "rotulus_engine.h"

namespace rotulus {

namespace ExanimaOffsets {

inline constexpr const char* kExpectedExeSha256 =
    "af9033c7857565ddf2e842a486b0a158b32375a8f95e18b69f4e171b919b6f70";

// Global RVAs relative to Exanima.exe base
inline constexpr uintptr_t kRvaPlayer             = 0x4F0830;
inline constexpr uintptr_t kRvaPlayerControl      = 0x4EFD70;
inline constexpr uintptr_t kRvaNavCameraControl   = 0x4F08A0;
inline constexpr uintptr_t kRvaMenuModalCount     = 0x499860;
inline constexpr uintptr_t kRvaGuiMgr             = 0x49A930;
inline constexpr uintptr_t kRvaActiveFocusedTask  = 0x499780;

// FPC VMT RVAs for runtime type validation
inline constexpr uintptr_t kVmtMotileDynamics     = 0x31B4C8;
inline constexpr uintptr_t kVmtPlayerControl      = 0x312398;
inline constexpr uintptr_t kVmtNavCameraControl   = 0x303F60;

// Interactive UI window/form VMT RVAs
inline constexpr uintptr_t kVmtMainMenu           = 0x312ED0;
inline constexpr uintptr_t kVmtEndSessionMenu     = 0x313290;
inline constexpr uintptr_t kVmtGUIMenu            = 0x30F0F8;
inline constexpr uintptr_t kVmtInventory          = 0x3174E8;
inline constexpr uintptr_t kVmtJournal            = 0x3176C8;
inline constexpr uintptr_t kVmtConfirmDialogue    = 0x31E650;
inline constexpr uintptr_t kVmtDialogueChoices    = 0x3276D0;
inline constexpr uintptr_t kVmtGUIItemContainer   = 0x310590;

// Struct field offsets
inline constexpr size_t kOffPlayerFacing          = 0xCC0;  // float[3] world body facing
inline constexpr size_t kOffPlayerAim             = 0xCF0;  // float[3] world aim dir
inline constexpr size_t kOffPlayerCtrlNavCam      = 0x48;   // void* TNavCameraControl*
inline constexpr size_t kOffPlayerCtrlCombatMode  = 0xAE;   // uint8_t combat toggle
inline constexpr size_t kOffNavCamCurYaw          = 0xB0;   // float (rad)
inline constexpr size_t kOffNavCamTargetYaw       = 0xB4;   // float (rad)
inline constexpr size_t kOffNavCamForward         = 0xF8;   // float[3] camera forward/offset
inline constexpr size_t kOffNavCamAutoAlign       = 0x223;  // uint8_t (NEVER write)
inline constexpr size_t kOffGuiMgrCount           = 0xA8;   // int32_t child count
inline constexpr size_t kOffGuiMgrItems           = 0xB0;   // void** child array
inline constexpr size_t kOffGuiWidgetFlags        = 0x64;   // uint32_t
inline constexpr uint32_t kGuiFlagSkip            = 0x1000u;

}  // namespace ExanimaOffsets

enum class ExanimaUiReason : uint8_t {
    None = 0,
    PlayerNull = 1,
    ModalMenu = 2,
    ActiveTask = 3,
    GuiWidget = 4,
};

struct ExanimaLivePointers {
    uintptr_t module_base = 0;
    void* player = nullptr;
    void* player_ctrl = nullptr;
    void* nav_cam = nullptr;
    int32_t modal_count = 0;
    void* gui_mgr = nullptr;
    void* active_task = nullptr;
};

struct ExanimaTieParams {
    bool direct_tie_enabled = true;
    bool continuous_tie = false;
    bool paused = false;
    bool free_cursor_mode = false;
    bool manual_orbit_held = false;
    bool oneshot_align_requested = false;
    float deadzone_rad = 0.01745329f;  // 1 deg
    float orbit_stick_x = 0.0f;
    float orbit_yaw_speed_rad_s = 3.14159265f;
    float dt_s = 0.0f;
    bool invert_camera_x = false;
    bool stop_orbit_requested = false;
};

struct ExanimaFrameResult {
    bool ui_or_menu_open = false;
    ExanimaUiReason ui_reason = ExanimaUiReason::None;
    uintptr_t ui_vmt_rva = 0;
    bool valid_gameplay = false;
    bool combat_mode = false;
    bool camera_auto_aligning = false;
    bool wrote_target_yaw = false;
    float facing_x = 0.0f;
    float facing_y = 0.0f;
    float facing_z = 0.0f;
    float facing_yaw_rad = 0.0f;
    float cur_cam_yaw_rad = 0.0f;
    float target_cam_yaw_rad = 0.0f;
};

const char* FormatUiReason(ExanimaUiReason reason);

float WrapAngleRadiansPi(float angle_rad);

float ComputeOrbitCameraTargetYaw(
    float cur_yaw,
    float existing_target_yaw,
    float stick_x,
    float yaw_speed_rad_s,
    float dt_s,
    bool invert_x,
    float max_lead_rad = 0.35f);

bool ComputeWrappedCameraTargetYaw(
    float cam_fwd_x,
    float cam_fwd_z,
    float facing_x,
    float facing_z,
    float& out_cur_yaw,
    float& out_target_yaw,
    float& out_delta_yaw);

bool IsInteractiveUiVmtRva(uintptr_t vmt_rva);

bool EvaluateAndSyncExanimaPointers(
    const ExanimaLivePointers& ptrs,
    const ExanimaTieParams& params,
    bool& io_manual_orbit_override,
    float& io_orbit_base_yaw,
    ExanimaFrameResult& out_result);

class ExanimaGameBridge : public ICameraAlignmentBridge {
public:
    ExanimaGameBridge() = default;

    bool Init(std::string& out_status_msg);
    void OnRenderFrame();

    bool IsVerified() const { return verified_.load(std::memory_order_acquire); }
    bool HasFaulted() const { return faulted_.load(std::memory_order_acquire); }
    bool IsGameplayValid() const { return snap_valid_gameplay_.load(std::memory_order_acquire); }
    ExanimaUiReason LastUiReason() const {
        return static_cast<ExanimaUiReason>(snap_ui_reason_.load(std::memory_order_acquire));
    }
    uintptr_t LastUiVmtRva() const { return snap_ui_vmt_rva_.load(std::memory_order_acquire); }
    uint64_t RenderFrameCount() const { return render_frame_count_.load(std::memory_order_acquire); }
    uint64_t WriteCount() const { return write_count_.load(std::memory_order_acquire); }

    bool IsAvailable() const override;
    bool IsUiOrMenuOpen(bool& out_ui_open) const override;
    bool ReadCameraAligned(bool& out_aligned) const override;
    bool ReadCharacterFacing(CharacterFacingState& out_facing) const override;
    bool SyncFacingToCameraAlignment(bool aligned, const CharacterFacingState& facing) override;
    void RequestOneShotCameraAlign() override;
    void SetRuntimeTieState(
        bool direct_tie_enabled,
        bool continuous_tie,
        bool paused,
        bool free_cursor_mode,
        bool manual_orbit_held,
        float deadzone_deg) override;
    void SetCameraOrbitInput(
        float stick_x,
        float yaw_speed_deg,
        bool invert_x) override;

private:
    uintptr_t module_base_ = 0;
    std::atomic<bool> verified_{false};
    std::atomic<bool> faulted_{false};
    std::atomic<uint64_t> render_frame_count_{0};

    // Worker -> render thread tie & orbit configuration
    std::atomic<bool> direct_tie_enabled_{true};
    std::atomic<bool> continuous_tie_{false};
    std::atomic<bool> paused_{false};
    std::atomic<bool> free_cursor_mode_{false};
    std::atomic<bool> manual_orbit_held_{false};
    std::atomic<bool> oneshot_align_requested_{false};
    std::atomic<float> deadzone_rad_{0.01745329f};
    std::atomic<float> orbit_stick_x_{0.0f};
    std::atomic<float> orbit_yaw_speed_rad_s_{3.14159265f};
    std::atomic<bool> invert_camera_x_{false};

    // Render thread timing & state
    LARGE_INTEGER qpc_freq_{};
    LARGE_INTEGER prev_qpc_{};
    bool has_prev_qpc_ = false;
    bool was_orbiting_ = false;
    bool manual_orbit_override_ = false;
    float orbit_base_yaw_ = 0.0f;

    // Render thread -> worker thread snapshot
    std::atomic<bool> snap_ui_or_menu_open_{false};
    std::atomic<uint8_t> snap_ui_reason_{0};
    std::atomic<uintptr_t> snap_ui_vmt_rva_{0};
    std::atomic<bool> snap_valid_gameplay_{false};
    std::atomic<bool> snap_camera_auto_aligning_{false};
    std::atomic<uint64_t> write_count_{0};
    std::atomic<float> snap_facing_x_{0.0f};
    std::atomic<float> snap_facing_y_{0.0f};
    std::atomic<float> snap_facing_z_{0.0f};
    std::atomic<float> snap_facing_yaw_rad_{0.0f};
};

}  // namespace rotulus
