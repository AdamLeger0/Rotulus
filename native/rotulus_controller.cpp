#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>

#include <atomic>
#include <cstdint>
#include <cstdio>
#include <fstream>
#include <mutex>
#include <string>
#include <thread>

#include "rotulus_backends.h"
#include "rotulus_config.h"
#include "rotulus_engine.h"
#include "rotulus_exanima_bridge.h"
#include "rotulus_types.h"

namespace {

HMODULE g_self_module = nullptr;
std::atomic<bool> g_running{false};
HANDLE g_stop_event = nullptr;
HANDLE g_worker_thread = nullptr;
std::mutex g_log_mutex;
std::wstring g_log_path;
SRWLOCK g_bridge_lock = SRWLOCK_INIT;
rotulus::ExanimaGameBridge* g_active_bridge = nullptr;

void LogLine(const char* level, const char* msg) {
    if (g_log_path.empty()) return;
    SYSTEMTIME st = {};
    GetLocalTime(&st);
    std::lock_guard<std::mutex> lock(g_log_mutex);
    std::ofstream out(g_log_path, std::ios::app);
    if (!out.is_open()) return;
    char buf[512];
    std::snprintf(
        buf,
        sizeof(buf),
        "%04u-%02u-%02u %02u:%02u:%02u.%03u [%s] %s\n",
        st.wYear,
        st.wMonth,
        st.wDay,
        st.wHour,
        st.wMinute,
        st.wSecond,
        st.wMilliseconds,
        level,
        msg);
    out << buf;
}

std::wstring GetModuleDir(HMODULE mod) {
    wchar_t buf[MAX_PATH * 4] = {};
    DWORD len = GetModuleFileNameW(mod, buf, static_cast<DWORD>(std::size(buf)));
    if (len == 0 || len >= std::size(buf)) return L"";
    std::wstring full(buf, len);
    const size_t slash = full.find_last_of(L"\\/");
    return (slash == std::wstring::npos) ? L"" : full.substr(0, slash);
}

std::wstring ParentDir(const std::wstring& path) {
    const size_t slash = path.find_last_of(L"\\/");
    return (slash == std::wstring::npos) ? L"" : path.substr(0, slash);
}

bool IsCurrentProcessForeground(HWND& out_hwnd, RECT& out_client_rect, POINT& out_cursor) {
    out_hwnd = GetForegroundWindow();
    if (!out_hwnd || IsIconic(out_hwnd)) {
        return false;
    }
    DWORD fg_pid = 0;
    GetWindowThreadProcessId(out_hwnd, &fg_pid);
    if (fg_pid != GetCurrentProcessId()) {
        return false;
    }
    RECT rc = {};
    if (!GetClientRect(out_hwnd, &rc)) {
        return false;
    }
    POINT tl = {rc.left, rc.top};
    POINT br = {rc.right, rc.bottom};
    ClientToScreen(out_hwnd, &tl);
    ClientToScreen(out_hwnd, &br);
    out_client_rect = {tl.x, tl.y, br.x, br.y};
    GetCursorPos(&out_cursor);
    return true;
}

void PlayToggleFeedbackAsync(bool enabled, bool beep, bool rumble, rotulus::ControllerManager* mgr) {
    std::thread([enabled, beep, rumble, mgr]() {
        if (beep) {
            if (enabled) {
                Beep(660, 55);
                Beep(990, 75);
            } else {
                Beep(660, 55);
                Beep(440, 85);
            }
        }
        if (rumble && mgr && enabled) {
            mgr->PulseRumble(22000, 90);
        }
    }).detach();
}

void PlayFreelookFeedbackAsync(bool freelook, bool beep) {
    if (!beep) return;
    std::thread([freelook]() {
        if (freelook) {
            Beep(880, 30);
        } else {
            Beep(520, 35);
        }
    }).detach();
}

DWORD WINAPI WorkerLoop(LPVOID) {
    using namespace rotulus;

    const std::wstring mod_dir = GetModuleDir(g_self_module);
    const std::wstring cfg_path = ResolveConfigPath();
    g_log_path = ResolveLogPath();
    const std::wstring user_dir = ParentDir(cfg_path);

    RotulusConfig cfg = RotulusConfig::Defaults();
    EnsureDefaultConfigFile(cfg_path, cfg);
    uint64_t cfg_mtime = GetFileModifiedTick(cfg_path);
    uint64_t next_cfg_check_ms = 0;

    LogLine("INFO", "Rotulus v2.0 native controller engine starting.");
    {
        char cfg_msg[256];
        std::snprintf(
            cfg_msg,
            sizeof(cfg_msg),
            "Config active (ConfigVersion=%d, RightShoulder=%s mode=%d, LeftStick=%s mode=%d, RightStick=%s mode=%d, Back=%s).",
            cfg.config_version,
            FormatOutputCode(cfg.bindings[kActRightShoulder].output_code).c_str(),
            static_cast<int>(cfg.bindings[kActRightShoulder].mode),
            FormatOutputCode(cfg.bindings[kActLeftStick].output_code).c_str(),
            static_cast<int>(cfg.bindings[kActLeftStick].mode),
            FormatOutputCode(cfg.bindings[kActRightStick].output_code).c_str(),
            static_cast<int>(cfg.bindings[kActRightStick].mode),
            FormatOutputCode(cfg.bindings[kActBack].output_code).c_str());
        LogLine("INFO", cfg_msg);
    }

    ControllerManager manager;
    manager.Init(mod_dir, user_dir);

    ExanimaGameBridge bridge;
    std::string bridge_status;
    const bool bridge_ok = bridge.Init(bridge_status);
    LogLine(bridge_ok ? "INFO" : "WARN", bridge_status.c_str());
    {
        AcquireSRWLockExclusive(&g_bridge_lock);
        g_active_bridge = &bridge;
        ReleaseSRWLockExclusive(&g_bridge_lock);
    }

    Win32InputSink sink;
    RotulusEngine* engine_ptr = nullptr;
    RotulusEngine engine(
        sink,
        [&](bool now_enabled) {
            LogLine("INFO", now_enabled ? "Controller input ENABLED via toggle." : "Controller input PAUSED via toggle.");
            PlayToggleFeedbackAsync(now_enabled, cfg.toggle_beep, cfg.toggle_rumble, &manager);
        },
        [&](bool free_cursor) {
            const bool manual_free = engine_ptr ? engine_ptr->IsManualFreeCursorMode() : free_cursor;
            LogLine(
                "INFO",
                manual_free
                    ? "Manual cursor mode: FREE CURSOR"
                    : "Manual cursor mode: DIRECT CAMERA TIE");
            PlayFreelookFeedbackAsync(manual_free, cfg.toggle_beep);
        },
        &bridge);
    engine_ptr = &engine;
    engine.SetConfig(cfg);

    // High-resolution waitable timer when supported (Windows 10 1803+)
    HANDLE timer = CreateWaitableTimerExW(nullptr, nullptr, 0x00000002 /* CREATE_WAITABLE_TIMER_HIGH_RESOLUTION */,
                                          TIMER_ALL_ACCESS);
    if (!timer) {
        timer = CreateWaitableTimerW(nullptr, TRUE, nullptr);
    }

    LARGE_INTEGER freq = {};
    QueryPerformanceFrequency(&freq);
    LARGE_INTEGER prev_qpc = {};
    QueryPerformanceCounter(&prev_qpc);

    bool prev_connected = false;
    bool logged_render_live = false;
    bool logged_write_live = false;
    bool logged_bridge_fault = false;
    bool has_logged_ctx = false;
    bool prev_ui_open = false;
    ExanimaUiReason prev_ui_reason = ExanimaUiReason::None;
    uintptr_t prev_ui_vmt = 0;
    bool prev_gameplay_valid = false;
    std::string prev_backend;
    std::string prev_steam_status;

    while (g_running.load(std::memory_order_acquire)) {
        if (WaitForSingleObject(g_stop_event, 0) == WAIT_OBJECT_0) {
            break;
        }

        const uint64_t now_ms = GetTickCount64();
        LARGE_INTEGER cur_qpc = {};
        QueryPerformanceCounter(&cur_qpc);
        float dt_s = static_cast<float>(cur_qpc.QuadPart - prev_qpc.QuadPart) /
                     static_cast<float>(freq.QuadPart);
        prev_qpc = cur_qpc;
        if (dt_s < 0.0f) dt_s = 0.0f;
        if (dt_s > 0.1f) dt_s = 0.1f;

        if (now_ms >= next_cfg_check_ms) {
            next_cfg_check_ms = now_ms + 1000;
            const uint64_t mtime = GetFileModifiedTick(cfg_path);
            if (mtime != 0 && mtime != cfg_mtime) {
                cfg_mtime = mtime;
                RotulusConfig reloaded;
                if (LoadConfigFile(cfg_path, reloaded)) {
                    cfg = reloaded;
                    engine.SetConfig(cfg);
                    LogLine("INFO", "Reloaded rotulus.ini configuration.");
                }
            }
        }

        GamepadState gp;
        const bool connected = manager.Poll(cfg.backend, cfg.controller_index, now_ms, gp);
        const char* si_cur = manager.GetSteamInputStatus();
        if (si_cur && prev_steam_status != si_cur) {
            prev_steam_status = si_cur;
            LogLine("INFO", si_cur);
        }
        if (connected != prev_connected || (connected && prev_backend != gp.backend_label)) {
            prev_connected = connected;
            prev_backend = connected ? gp.backend_label : "";
            char msg[160];
            if (connected) {
                std::snprintf(msg, sizeof(msg), "Controller connected via %s", gp.backend_label);
            } else {
                std::snprintf(msg, sizeof(msg), "Controller disconnected");
            }
            LogLine("INFO", msg);
        }

        HWND fg_hwnd = nullptr;
        RECT client_rect = {};
        POINT cursor_pos = {};
        const bool focused = IsCurrentProcessForeground(fg_hwnd, client_rect, cursor_pos);
        if (focused) {
            sink.SetClampRect(cfg.clamp_to_client, client_rect, cursor_pos, cfg.client_margin_px);
        }

        const bool toggle_key_down =
            focused && cfg.toggle_key_vk != 0 && ((GetAsyncKeyState(cfg.toggle_key_vk) & 0x8000) != 0);
        const bool free_cursor_key_down =
            focused && cfg.free_cursor_toggle_vk != 0 && ((GetAsyncKeyState(cfg.free_cursor_toggle_vk) & 0x8000) != 0);

        if (!logged_render_live && bridge.RenderFrameCount() > 0) {
            logged_render_live = true;
            LogLine("INFO", "wglSwapBuffers render-thread sync active for Exanima bridge.");
        }
        if (!logged_write_live && bridge.WriteCount() > 0) {
            logged_write_live = true;
            LogLine("INFO", "Exanima direct camera->character yaw lock active (writing TNavCameraControl target yaw).");
        }
        if (!logged_bridge_fault && bridge.HasFaulted()) {
            logged_bridge_fault = true;
            LogLine("WARN", "Direct Exanima bridge faulted under SEH guard and was safely disabled.");
        }

        if (bridge.IsAvailable() && bridge.RenderFrameCount() > 0) {
            bool ui_open_now = false;
            if (bridge.IsUiOrMenuOpen(ui_open_now)) {
                const ExanimaUiReason ui_reason_now = bridge.LastUiReason();
                const uintptr_t ui_vmt_now = bridge.LastUiVmtRva();
                const bool gameplay_valid_now = bridge.IsGameplayValid();
                if (!has_logged_ctx ||
                    ui_open_now != prev_ui_open ||
                    ui_reason_now != prev_ui_reason ||
                    ui_vmt_now != prev_ui_vmt ||
                    gameplay_valid_now != prev_gameplay_valid) {
                    has_logged_ctx = true;
                    prev_ui_open = ui_open_now;
                    prev_ui_reason = ui_reason_now;
                    prev_ui_vmt = ui_vmt_now;
                    prev_gameplay_valid = gameplay_valid_now;
                    char ctx_msg[192];
                    if (ui_open_now) {
                        std::snprintf(
                            ctx_msg,
                            sizeof(ctx_msg),
                            "Exanima context: UI/MENU (reason=%s, vmt=0x%llx, free cursor active)",
                            FormatUiReason(ui_reason_now),
                            static_cast<unsigned long long>(ui_vmt_now));
                    } else if (gameplay_valid_now) {
                        std::snprintf(
                            ctx_msg,
                            sizeof(ctx_msg),
                            "Exanima context: GAMEPLAY (direct camera lock enabled)");
                    } else {
                        std::snprintf(
                            ctx_msg,
                            sizeof(ctx_msg),
                            "Exanima context: TRANSITION (player/cam pointers not yet valid)");
                    }
                    LogLine("INFO", ctx_msg);
                }
            }
        }

        engine.Tick(gp, focused, toggle_key_down, client_rect, cursor_pos, now_ms, dt_s, free_cursor_key_down);

        const int target_hz = (!focused || !connected || engine.IsPaused()) ? 20 : cfg.poll_hz;
        const long long wait_100ns = -static_cast<long long>(10'000'000LL / target_hz);
        if (timer) {
            LARGE_INTEGER due = {};
            due.QuadPart = wait_100ns;
            SetWaitableTimer(timer, &due, 0, nullptr, nullptr, FALSE);
            HANDLE waits[2] = {g_stop_event, timer};
            WaitForMultipleObjects(2, waits, FALSE, INFINITE);
        } else {
            Sleep(static_cast<DWORD>(1000 / target_hz));
        }
    }

    {
        AcquireSRWLockExclusive(&g_bridge_lock);
        g_active_bridge = nullptr;
        ReleaseSRWLockExclusive(&g_bridge_lock);
    }
    sink.ReleaseAll();
    if (timer) {
        CloseHandle(timer);
    }
    manager.Shutdown();
    LogLine("INFO", "Rotulus native controller engine stopped.");
    return 0;
}

}  // namespace

extern "C" void __stdcall RotulusOnFrame() {
    AcquireSRWLockShared(&g_bridge_lock);
    rotulus::ExanimaGameBridge* bridge = g_active_bridge;
    if (bridge) {
        bridge->OnRenderFrame();
    }
    ReleaseSRWLockShared(&g_bridge_lock);
}

extern "C" void __stdcall RotulusStart(HMODULE /*proxy_mod*/) {
    if (g_running.exchange(true)) {
        return;
    }
    g_stop_event = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    g_worker_thread = CreateThread(nullptr, 0, WorkerLoop, nullptr, 0, nullptr);
}

extern "C" void __stdcall RotulusStop() {
    if (!g_running.exchange(false)) {
        return;
    }
    if (g_stop_event) {
        SetEvent(g_stop_event);
    }
    if (g_worker_thread) {
        WaitForSingleObject(g_worker_thread, 2000);
        CloseHandle(g_worker_thread);
        g_worker_thread = nullptr;
    }
    if (g_stop_event) {
        CloseHandle(g_stop_event);
        g_stop_event = nullptr;
    }
}

extern "C" int __stdcall RotulusProbeController(int backend_mode, int controller_index, char* out_label, int out_cap) {
    using namespace rotulus;
    const std::wstring mod_dir = GetModuleDir(g_self_module);
    const std::wstring cfg_path = ResolveConfigPath();
    const std::wstring user_dir = ParentDir(cfg_path);

    ControllerManager mgr;
    mgr.Init(mod_dir, user_dir);
    GamepadState gp;
    const bool ok = mgr.Poll(backend_mode, controller_index, GetTickCount64(), gp);
    if (out_label && out_cap > 0) {
        std::snprintf(out_label, static_cast<size_t>(out_cap), "%s", ok ? gp.backend_label : "none");
    }
    mgr.Shutdown();
    return ok ? 1 : 0;
}

BOOL WINAPI DllMain(HINSTANCE hinstDLL, DWORD fdwReason, LPVOID lpvReserved) {
    if (fdwReason == DLL_PROCESS_ATTACH) {
        g_self_module = hinstDLL;
        DisableThreadLibraryCalls(hinstDLL);
    } else if (fdwReason == DLL_PROCESS_DETACH && lpvReserved == nullptr) {
        RotulusStop();
    }
    return TRUE;
}
