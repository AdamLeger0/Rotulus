#include "rotulus_exanima_bridge.h"

#include <bcrypt.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <vector>

namespace rotulus {

namespace {

constexpr float kPi = 3.14159265358979323846f;
constexpr float kTwoPi = 6.28318530717958647692f;
constexpr float kDegToRad = kPi / 180.0f;
constexpr float kMinVecLenSq = 1e-6f;
constexpr float kManualOrbitClearTurnRad = 0.14f;  // ~8 degrees

template <typename T>
inline T ReadOffset(const void* base, size_t offset) {
    T val{};
    std::memcpy(&val, static_cast<const uint8_t*>(base) + offset, sizeof(T));
    return val;
}

template <typename T>
inline void WriteOffset(void* base, size_t offset, const T& val) {
    std::memcpy(static_cast<uint8_t*>(base) + offset, &val, sizeof(T));
}

bool ComputeFileSha256Hex(const wchar_t* path, std::string& out_hex, std::string& out_err) {
    HANDLE file = CreateFileW(
        path,
        GENERIC_READ,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
        nullptr,
        OPEN_EXISTING,
        FILE_ATTRIBUTE_NORMAL,
        nullptr);
    if (file == INVALID_HANDLE_VALUE) {
        out_err = "CreateFileW failed on target executable";
        return false;
    }

    BCRYPT_ALG_HANDLE alg = nullptr;
    BCRYPT_HASH_HANDLE hash = nullptr;
    bool ok = false;

    do {
        NTSTATUS st = BCryptOpenAlgorithmProvider(&alg, BCRYPT_SHA256_ALGORITHM, nullptr, 0);
        if (st < 0) {
            out_err = "BCryptOpenAlgorithmProvider failed";
            break;
        }
        DWORD hash_len = 0;
        DWORD cb_data = 0;
        st = BCryptGetProperty(
            alg,
            BCRYPT_HASH_LENGTH,
            reinterpret_cast<PUCHAR>(&hash_len),
            sizeof(hash_len),
            &cb_data,
            0);
        if (st < 0 || hash_len != 32) {
            out_err = "BCryptGetProperty(HASH_LENGTH) failed";
            break;
        }
        st = BCryptCreateHash(alg, &hash, nullptr, 0, nullptr, 0, 0);
        if (st < 0) {
            out_err = "BCryptCreateHash failed";
            break;
        }

        std::vector<uint8_t> buf(65536);
        DWORD read_bytes = 0;
        bool read_ok = true;
        while (ReadFile(file, buf.data(), static_cast<DWORD>(buf.size()), &read_bytes, nullptr)) {
            if (read_bytes == 0) {
                break;
            }
            st = BCryptHashData(hash, buf.data(), read_bytes, 0);
            if (st < 0) {
                read_ok = false;
                out_err = "BCryptHashData failed";
                break;
            }
        }
        if (!read_ok) {
            break;
        }

        uint8_t digest[32] = {};
        st = BCryptFinishHash(hash, digest, sizeof(digest), 0);
        if (st < 0) {
            out_err = "BCryptFinishHash failed";
            break;
        }

        char hex_buf[65] = {};
        for (size_t i = 0; i < 32; ++i) {
            std::snprintf(hex_buf + i * 2, 3, "%02x", digest[i]);
        }
        out_hex.assign(hex_buf, 64);
        ok = true;
    } while (false);

    if (hash) {
        BCryptDestroyHash(hash);
    }
    if (alg) {
        BCryptCloseAlgorithmProvider(alg, 0);
    }
    CloseHandle(file);
    return ok;
}

__declspec(noinline) bool TryStepExanimaBridgeSEH(
    uintptr_t module_base,
    const ExanimaTieParams* params,
    bool* io_manual_orbit_override,
    float* io_orbit_base_yaw,
    ExanimaFrameResult* out_result) {
    __try {
        ExanimaLivePointers ptrs;
        ptrs.module_base = module_base;
        ptrs.player = *reinterpret_cast<void* const*>(module_base + ExanimaOffsets::kRvaPlayer);
        ptrs.player_ctrl = *reinterpret_cast<void* const*>(module_base + ExanimaOffsets::kRvaPlayerControl);
        ptrs.nav_cam = *reinterpret_cast<void* const*>(module_base + ExanimaOffsets::kRvaNavCameraControl);
        ptrs.modal_count = *reinterpret_cast<const int32_t*>(module_base + ExanimaOffsets::kRvaMenuModalCount);
        ptrs.gui_mgr = *reinterpret_cast<void* const*>(module_base + ExanimaOffsets::kRvaGuiMgr);
        ptrs.active_task = *reinterpret_cast<void* const*>(module_base + ExanimaOffsets::kRvaActiveFocusedTask);

        return EvaluateAndSyncExanimaPointers(
            ptrs,
            *params,
            *io_manual_orbit_override,
            *io_orbit_base_yaw,
            *out_result);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return false;
    }
}

}  // namespace

float WrapAngleRadiansPi(float angle_rad) {
    if (!std::isfinite(angle_rad)) {
        return 0.0f;
    }
    float wrapped = std::fmod(angle_rad, kTwoPi);
    if (wrapped > kPi) {
        wrapped -= kTwoPi;
    } else if (wrapped <= -kPi) {
        wrapped += kTwoPi;
    }
    return wrapped;
}

float ComputeOrbitCameraTargetYaw(
    float cur_yaw,
    float existing_target_yaw,
    float stick_x,
    float yaw_speed_rad_s,
    float dt_s,
    bool invert_x,
    float max_lead_rad) {
    if (!std::isfinite(cur_yaw) || !std::isfinite(existing_target_yaw) ||
        !std::isfinite(stick_x) || !std::isfinite(yaw_speed_rad_s) || !std::isfinite(dt_s)) {
        return cur_yaw;
    }
    const float clamped_dt = std::clamp(dt_s, 0.0f, 0.1f);
    const float delta = (invert_x ? stick_x : -stick_x) * yaw_speed_rad_s * clamped_dt;
    const float queued = WrapAngleRadiansPi(existing_target_yaw - cur_yaw);
    const float next_diff = std::clamp(queued + delta, -max_lead_rad, max_lead_rad);
    return cur_yaw + next_diff;
}

bool ComputeWrappedCameraTargetYaw(
    float cam_fwd_x,
    float cam_fwd_z,
    float facing_x,
    float facing_z,
    float& out_cur_yaw,
    float& out_target_yaw,
    float& out_delta_yaw) {
    if (!std::isfinite(cam_fwd_x) || !std::isfinite(cam_fwd_z) ||
        !std::isfinite(facing_x) || !std::isfinite(facing_z)) {
        return false;
    }
    const float cam_len_sq = cam_fwd_x * cam_fwd_x + cam_fwd_z * cam_fwd_z;
    const float face_len_sq = facing_x * facing_x + facing_z * facing_z;
    if (cam_len_sq < kMinVecLenSq || face_len_sq < kMinVecLenSq) {
        return false;
    }

    const float cur_yaw = std::atan2(cam_fwd_x, cam_fwd_z);
    const float desired_yaw = std::atan2(-facing_x, -facing_z);
    const float delta = WrapAngleRadiansPi(desired_yaw - cur_yaw);

    out_cur_yaw = cur_yaw;
    out_delta_yaw = delta;
    out_target_yaw = cur_yaw + delta;
    return std::isfinite(out_target_yaw);
}

bool IsInteractiveUiVmtRva(uintptr_t vmt_rva) {
    switch (vmt_rva) {
        case ExanimaOffsets::kVmtMainMenu:
        case ExanimaOffsets::kVmtEndSessionMenu:
        case ExanimaOffsets::kVmtGUIMenu:
        case ExanimaOffsets::kVmtInventory:
        case ExanimaOffsets::kVmtJournal:
        case ExanimaOffsets::kVmtConfirmDialogue:
        case ExanimaOffsets::kVmtDialogueChoices:
        case ExanimaOffsets::kVmtGUIItemContainer:
            return true;
        default:
            return false;
    }
}

const char* FormatUiReason(ExanimaUiReason reason) {
    switch (reason) {
        case ExanimaUiReason::None: return "none";
        case ExanimaUiReason::PlayerNull: return "player_null";
        case ExanimaUiReason::ModalMenu: return "modal_menu";
        case ExanimaUiReason::ActiveTask: return "active_task";
        case ExanimaUiReason::GuiWidget: return "gui_widget";
        default: return "unknown";
    }
}

bool EvaluateAndSyncExanimaPointers(
    const ExanimaLivePointers& ptrs,
    const ExanimaTieParams& params,
    bool& io_manual_orbit_override,
    float& io_orbit_base_yaw,
    ExanimaFrameResult& out_result) {
    out_result = ExanimaFrameResult{};

    bool ui_open = false;
    ExanimaUiReason ui_reason = ExanimaUiReason::None;
    uintptr_t ui_vmt_rva = 0;

    if (ptrs.player == nullptr) {
        ui_open = true;
        ui_reason = ExanimaUiReason::PlayerNull;
    } else if (ptrs.modal_count > 0) {
        ui_open = true;
        ui_reason = ExanimaUiReason::ModalMenu;
    }

    if (!ui_open && ptrs.active_task != nullptr) {
        const uintptr_t task_vmt = ReadOffset<uintptr_t>(ptrs.active_task, 0);
        if (task_vmt >= ptrs.module_base) {
            const uintptr_t rva = task_vmt - ptrs.module_base;
            if (IsInteractiveUiVmtRva(rva)) {
                ui_open = true;
                ui_reason = ExanimaUiReason::ActiveTask;
                ui_vmt_rva = rva;
            }
        }
    }

    if (!ui_open && ptrs.gui_mgr != nullptr) {
        const int32_t count = ReadOffset<int32_t>(ptrs.gui_mgr, ExanimaOffsets::kOffGuiMgrCount);
        void* const* items = ReadOffset<void* const*>(ptrs.gui_mgr, ExanimaOffsets::kOffGuiMgrItems);
        if (count > 0 && count <= 128 && items != nullptr) {
            for (int32_t i = 0; i < count; ++i) {
                const void* widget = items[i];
                if (!widget) {
                    continue;
                }
                const uintptr_t w_vmt = ReadOffset<uintptr_t>(widget, 0);
                if (w_vmt < ptrs.module_base) {
                    continue;
                }
                const uintptr_t rva = w_vmt - ptrs.module_base;
                const uint32_t flags = ReadOffset<uint32_t>(widget, ExanimaOffsets::kOffGuiWidgetFlags);
                if (IsInteractiveUiVmtRva(rva) &&
                    (flags & ExanimaOffsets::kGuiFlagSkip) == 0u) {
                    ui_open = true;
                    ui_reason = ExanimaUiReason::GuiWidget;
                    ui_vmt_rva = rva;
                    break;
                }
            }
        }
    }

    out_result.ui_or_menu_open = ui_open;
    out_result.ui_reason = ui_reason;
    out_result.ui_vmt_rva = ui_vmt_rva;

    bool player_ctrl_valid = false;
    if (ptrs.player_ctrl != nullptr) {
        const uintptr_t pc_vmt = ReadOffset<uintptr_t>(ptrs.player_ctrl, 0);
        if (pc_vmt == ptrs.module_base + ExanimaOffsets::kVmtPlayerControl) {
            player_ctrl_valid = true;
            out_result.combat_mode =
                (ReadOffset<uint8_t>(ptrs.player_ctrl, ExanimaOffsets::kOffPlayerCtrlCombatMode) != 0);
        }
    }

    if (ptrs.player == nullptr) {
        return true;
    }
    const uintptr_t player_vmt = ReadOffset<uintptr_t>(ptrs.player, 0);
    if (player_vmt != ptrs.module_base + ExanimaOffsets::kVmtMotileDynamics) {
        return true;
    }

    // Exanima camera-align paths always resolve TNavCameraControl* via TPlayerControl + 0x48 first.
    void* nav_cam = nullptr;
    if (player_ctrl_valid) {
        nav_cam = ReadOffset<void*>(ptrs.player_ctrl, ExanimaOffsets::kOffPlayerCtrlNavCam);
    }
    if (nav_cam == nullptr) {
        nav_cam = ptrs.nav_cam;
    }
    if (nav_cam == nullptr) {
        return true;
    }
    const uintptr_t cam_vmt = ReadOffset<uintptr_t>(nav_cam, 0);
    if (cam_vmt != ptrs.module_base + ExanimaOffsets::kVmtNavCameraControl) {
        return true;
    }

    out_result.valid_gameplay = true;

    const float fx = ReadOffset<float>(ptrs.player, ExanimaOffsets::kOffPlayerFacing + 0);
    const float fy = ReadOffset<float>(ptrs.player, ExanimaOffsets::kOffPlayerFacing + 4);
    const float fz = ReadOffset<float>(ptrs.player, ExanimaOffsets::kOffPlayerFacing + 8);
    out_result.facing_x = fx;
    out_result.facing_y = fy;
    out_result.facing_z = fz;

    const float cam_fx = ReadOffset<float>(nav_cam, ExanimaOffsets::kOffNavCamForward + 0);
    const float cam_fz = ReadOffset<float>(nav_cam, ExanimaOffsets::kOffNavCamForward + 8);
    out_result.camera_auto_aligning =
        (ReadOffset<uint8_t>(nav_cam, ExanimaOffsets::kOffNavCamAutoAlign) != 0);

    float cur_yaw = 0.0f;
    float target_yaw = 0.0f;
    float delta_yaw = 0.0f;
    if (!ComputeWrappedCameraTargetYaw(cam_fx, cam_fz, fx, fz, cur_yaw, target_yaw, delta_yaw)) {
        return true;
    }

    const float facing_yaw = std::atan2(-fx, -fz);
    out_result.facing_yaw_rad = facing_yaw;
    out_result.cur_cam_yaw_rad = cur_yaw;
    out_result.target_cam_yaw_rad = target_yaw;

    if (params.manual_orbit_held) {
        io_manual_orbit_override = true;
        io_orbit_base_yaw = facing_yaw;
    } else if (io_manual_orbit_override &&
               std::fabs(WrapAngleRadiansPi(facing_yaw - io_orbit_base_yaw)) > kManualOrbitClearTurnRad) {
        io_manual_orbit_override = false;
    }

    if (params.oneshot_align_requested) {
        io_manual_orbit_override = false;
    }

    if (!out_result.ui_or_menu_open &&
        !params.paused &&
        !params.free_cursor_mode &&
        params.direct_tie_enabled) {
        if (params.oneshot_align_requested) {
            WriteOffset<float>(nav_cam, ExanimaOffsets::kOffNavCamCurYaw, cur_yaw);
            WriteOffset<float>(nav_cam, ExanimaOffsets::kOffNavCamTargetYaw, target_yaw);
            out_result.wrote_target_yaw = true;
        } else if (!params.manual_orbit_held &&
                   std::fabs(params.orbit_stick_x) > 1e-4f &&
                   params.dt_s > 0.0f) {
            const float existing_target =
                ReadOffset<float>(nav_cam, ExanimaOffsets::kOffNavCamTargetYaw);
            const float orbit_target = ComputeOrbitCameraTargetYaw(
                cur_yaw,
                existing_target,
                params.orbit_stick_x,
                params.orbit_yaw_speed_rad_s,
                params.dt_s,
                params.invert_camera_x);
            WriteOffset<float>(nav_cam, ExanimaOffsets::kOffNavCamCurYaw, cur_yaw);
            WriteOffset<float>(nav_cam, ExanimaOffsets::kOffNavCamTargetYaw, orbit_target);
            out_result.target_cam_yaw_rad = orbit_target;
            out_result.wrote_target_yaw = true;
        } else if (params.stop_orbit_requested && !params.manual_orbit_held) {
            WriteOffset<float>(nav_cam, ExanimaOffsets::kOffNavCamCurYaw, cur_yaw);
            WriteOffset<float>(nav_cam, ExanimaOffsets::kOffNavCamTargetYaw, cur_yaw);
            out_result.target_cam_yaw_rad = cur_yaw;
            out_result.wrote_target_yaw = true;
        } else if (params.continuous_tie &&
                   !io_manual_orbit_override &&
                   !params.manual_orbit_held &&
                   std::fabs(delta_yaw) > params.deadzone_rad) {
            WriteOffset<float>(nav_cam, ExanimaOffsets::kOffNavCamCurYaw, cur_yaw);
            WriteOffset<float>(nav_cam, ExanimaOffsets::kOffNavCamTargetYaw, target_yaw);
            out_result.wrote_target_yaw = true;
        }
    }

    return true;
}

bool ExanimaGameBridge::Init(std::string& out_status_msg) {
    verified_.store(false, std::memory_order_release);
    faulted_.store(false, std::memory_order_release);

    HMODULE exe_mod = GetModuleHandleW(nullptr);
    if (!exe_mod) {
        out_status_msg = "Direct Exanima bridge disabled: GetModuleHandleW(nullptr) returned null.";
        return false;
    }

    wchar_t exe_path[MAX_PATH * 4] = {};
    const DWORD len = GetModuleFileNameW(exe_mod, exe_path, static_cast<DWORD>(std::size(exe_path)));
    if (len == 0 || len >= std::size(exe_path)) {
        out_status_msg = "Direct Exanima bridge disabled: GetModuleFileNameW failed.";
        return false;
    }

    std::string sha_hex;
    std::string sha_err;
    if (!ComputeFileSha256Hex(exe_path, sha_hex, sha_err)) {
        out_status_msg = "Direct Exanima bridge disabled: " + sha_err;
        return false;
    }

    if (sha_hex != ExanimaOffsets::kExpectedExeSha256) {
        out_status_msg =
            "Direct Exanima bridge disabled: Exanima.exe SHA-256 mismatch (found " + sha_hex +
            ", expected " + std::string(ExanimaOffsets::kExpectedExeSha256) +
            "). Falling back cleanly without memory tie.";
        return false;
    }

    module_base_ = reinterpret_cast<uintptr_t>(exe_mod);
    verified_.store(true, std::memory_order_release);
    out_status_msg =
        "Direct Exanima bridge verified (SHA-256 match); character->camera tie and auto UI detection armed.";
    return true;
}

void ExanimaGameBridge::OnRenderFrame() {
    if (!verified_.load(std::memory_order_acquire) || faulted_.load(std::memory_order_acquire)) {
        return;
    }

    ExanimaTieParams params;
    params.direct_tie_enabled = direct_tie_enabled_.load(std::memory_order_acquire);
    params.continuous_tie = continuous_tie_.load(std::memory_order_acquire);
    params.paused = paused_.load(std::memory_order_acquire);
    params.free_cursor_mode = free_cursor_mode_.load(std::memory_order_acquire);
    params.manual_orbit_held = manual_orbit_held_.load(std::memory_order_acquire);
    params.oneshot_align_requested = oneshot_align_requested_.exchange(false, std::memory_order_acq_rel);
    params.deadzone_rad = deadzone_rad_.load(std::memory_order_acquire);
    params.orbit_stick_x = orbit_stick_x_.load(std::memory_order_acquire);
    params.orbit_yaw_speed_rad_s = orbit_yaw_speed_rad_s_.load(std::memory_order_acquire);
    params.invert_camera_x = invert_camera_x_.load(std::memory_order_acquire);

    if (qpc_freq_.QuadPart == 0) {
        QueryPerformanceFrequency(&qpc_freq_);
    }
    LARGE_INTEGER cur_qpc{};
    QueryPerformanceCounter(&cur_qpc);
    if (has_prev_qpc_ && qpc_freq_.QuadPart > 0) {
        const double raw_dt =
            static_cast<double>(cur_qpc.QuadPart - prev_qpc_.QuadPart) /
            static_cast<double>(qpc_freq_.QuadPart);
        params.dt_s = std::clamp(static_cast<float>(raw_dt), 0.0f, 0.05f);
    } else {
        params.dt_s = 0.0f;
        has_prev_qpc_ = true;
    }
    prev_qpc_ = cur_qpc;

    const bool orbiting_now =
        (std::fabs(params.orbit_stick_x) > 1e-4f) &&
        !params.paused &&
        !params.free_cursor_mode &&
        params.direct_tie_enabled &&
        !params.manual_orbit_held;
    params.stop_orbit_requested = (!orbiting_now && was_orbiting_);

    ExanimaFrameResult result;
    if (!TryStepExanimaBridgeSEH(
            module_base_,
            &params,
            &manual_orbit_override_,
            &orbit_base_yaw_,
            &result)) {
        was_orbiting_ = false;
        faulted_.store(true, std::memory_order_release);
        snap_valid_gameplay_.store(false, std::memory_order_release);
        snap_ui_or_menu_open_.store(false, std::memory_order_release);
        return;
    }

    was_orbiting_ = orbiting_now && !result.ui_or_menu_open;

    snap_ui_or_menu_open_.store(result.ui_or_menu_open, std::memory_order_release);
    snap_ui_reason_.store(static_cast<uint8_t>(result.ui_reason), std::memory_order_release);
    snap_ui_vmt_rva_.store(result.ui_vmt_rva, std::memory_order_release);
    snap_valid_gameplay_.store(result.valid_gameplay, std::memory_order_release);
    snap_camera_auto_aligning_.store(result.camera_auto_aligning, std::memory_order_release);
    if (result.valid_gameplay) {
        snap_facing_x_.store(result.facing_x, std::memory_order_relaxed);
        snap_facing_y_.store(result.facing_y, std::memory_order_relaxed);
        snap_facing_z_.store(result.facing_z, std::memory_order_relaxed);
        snap_facing_yaw_rad_.store(result.facing_yaw_rad, std::memory_order_release);
    }
    if (result.wrote_target_yaw) {
        write_count_.fetch_add(1, std::memory_order_release);
    }

    render_frame_count_.fetch_add(1, std::memory_order_release);
}

bool ExanimaGameBridge::IsAvailable() const {
    return verified_.load(std::memory_order_acquire) && !faulted_.load(std::memory_order_acquire);
}

bool ExanimaGameBridge::IsUiOrMenuOpen(bool& out_ui_open) const {
    if (!IsAvailable() || render_frame_count_.load(std::memory_order_acquire) == 0) {
        return false;
    }
    out_ui_open = snap_ui_or_menu_open_.load(std::memory_order_acquire);
    return true;
}

bool ExanimaGameBridge::ReadCameraAligned(bool& out_aligned) const {
    if (!IsAvailable() || !snap_valid_gameplay_.load(std::memory_order_acquire)) {
        return false;
    }
    out_aligned = snap_camera_auto_aligning_.load(std::memory_order_acquire);
    return true;
}

bool ExanimaGameBridge::ReadCharacterFacing(CharacterFacingState& out_facing) const {
    if (!IsAvailable() || !snap_valid_gameplay_.load(std::memory_order_acquire)) {
        out_facing = CharacterFacingState{};
        return false;
    }
    out_facing.x = snap_facing_x_.load(std::memory_order_relaxed);
    out_facing.y = snap_facing_y_.load(std::memory_order_relaxed);
    out_facing.z = snap_facing_z_.load(std::memory_order_relaxed);
    out_facing.yaw_rad = snap_facing_yaw_rad_.load(std::memory_order_acquire);
    out_facing.valid = true;
    return true;
}

bool ExanimaGameBridge::SyncFacingToCameraAlignment(bool aligned, const CharacterFacingState& facing) {
    if (!IsAvailable() || !facing.valid) {
        return false;
    }
    if (aligned) {
        oneshot_align_requested_.store(true, std::memory_order_release);
    }
    return true;
}

void ExanimaGameBridge::RequestOneShotCameraAlign() {
    if (IsAvailable()) {
        oneshot_align_requested_.store(true, std::memory_order_release);
    }
}

void ExanimaGameBridge::SetRuntimeTieState(
    bool direct_tie_enabled,
    bool continuous_tie,
    bool paused,
    bool free_cursor_mode,
    bool manual_orbit_held,
    float deadzone_deg) {
    direct_tie_enabled_.store(direct_tie_enabled, std::memory_order_release);
    continuous_tie_.store(continuous_tie, std::memory_order_release);
    paused_.store(paused, std::memory_order_release);
    free_cursor_mode_.store(free_cursor_mode, std::memory_order_release);
    manual_orbit_held_.store(manual_orbit_held, std::memory_order_release);
    deadzone_rad_.store(deadzone_deg * kDegToRad, std::memory_order_release);
}

void ExanimaGameBridge::SetCameraOrbitInput(float stick_x, float yaw_speed_deg, bool invert_x) {
    orbit_stick_x_.store(std::clamp(stick_x, -1.0f, 1.0f), std::memory_order_release);
    orbit_yaw_speed_rad_s_.store(std::max(1.0f, yaw_speed_deg) * kDegToRad, std::memory_order_release);
    invert_camera_x_.store(invert_x, std::memory_order_release);
}

}  // namespace rotulus
