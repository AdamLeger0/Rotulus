// Zero-Loader-Lock x64 opengl32.dll proxy for Exanima (Singleplayer & UEMM Co-op safe).
// Never touches winmm.dll (owned by UnofficialExanimaMPMod).

#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <atomic>
#include <cstddef>
#include <string>

#include "generated/opengl32_names.inc"

extern "C" {
    FARPROC g_orig_gl_procs[kOpenGLExportCount] = {};
}

namespace {

HMODULE g_self_module = nullptr;
HMODULE g_orig_gl_module = nullptr;
HMODULE g_controller_module = nullptr;
INIT_ONCE g_init_once = INIT_ONCE_STATIC_INIT;

using RotulusStartFn = void(__stdcall*)(HMODULE);
using RotulusStopFn = void(__stdcall*)();
using RotulusOnFrameFn = void(__stdcall*)();

RotulusStopFn g_rotulus_stop = nullptr;
std::atomic<RotulusOnFrameFn> g_rotulus_on_frame{nullptr};

std::wstring GetModuleDirectory(HMODULE mod) {
    wchar_t buf[MAX_PATH * 4] = {};
    DWORD len = GetModuleFileNameW(mod, buf, static_cast<DWORD>(std::size(buf)));
    if (len == 0 || len >= std::size(buf)) {
        return L"";
    }
    std::wstring full(buf, len);
    const size_t slash = full.find_last_of(L"\\/");
    if (slash == std::wstring::npos) {
        return L"";
    }
    return full.substr(0, slash);
}

DWORD WINAPI ControllerLoaderThread(LPVOID) {
    const std::wstring self_dir = GetModuleDirectory(g_self_module);
    if (self_dir.empty()) {
        return 0;
    }

    const std::wstring ctrl_path = self_dir + L"\\mods\\rotulus\\rotulus_controller.dll";
    HMODULE ctrl = LoadLibraryW(ctrl_path.c_str());
    if (!ctrl) {
        return 0;
    }

    auto start_fn = reinterpret_cast<RotulusStartFn>(GetProcAddress(ctrl, "RotulusStart"));
    auto stop_fn = reinterpret_cast<RotulusStopFn>(GetProcAddress(ctrl, "RotulusStop"));
    auto on_frame_fn = reinterpret_cast<RotulusOnFrameFn>(GetProcAddress(ctrl, "RotulusOnFrame"));
    g_controller_module = ctrl;
    g_rotulus_stop = stop_fn;
    g_rotulus_on_frame.store(on_frame_fn, std::memory_order_release);

    if (start_fn) {
        start_fn(g_self_module);
    }
    return 0;
}

BOOL CALLBACK InitOpenGLProxyOnce(PINIT_ONCE, PVOID, PVOID*) {
    wchar_t sys_dir[MAX_PATH] = {};
    const UINT len = GetSystemDirectoryW(sys_dir, MAX_PATH);
    if (len > 0 && len < MAX_PATH) {
        std::wstring orig_path = std::wstring(sys_dir, len) + L"\\opengl32.dll";
        g_orig_gl_module = LoadLibraryW(orig_path.c_str());
        if (g_orig_gl_module) {
            for (size_t i = 0; i < kOpenGLExportCount; ++i) {
                g_orig_gl_procs[i] = GetProcAddress(g_orig_gl_module, kOpenGLExportNames[i]);
            }
            MemoryBarrier();
        }
    }

    HANDLE th = CreateThread(nullptr, 0, ControllerLoaderThread, nullptr, 0, nullptr);
    if (th) {
        CloseHandle(th);
    }
    return TRUE;
}

}  // namespace

extern "C" void rotulus_proxy_ensure_loaded() {
    InitOnceExecuteOnce(&g_init_once, InitOpenGLProxyOnce, nullptr, nullptr);
}

extern "C" BOOL WINAPI rotulus_wglSwapBuffers(HDC hdc) {
    rotulus_proxy_ensure_loaded();
    if (RotulusOnFrameFn on_frame = g_rotulus_on_frame.load(std::memory_order_acquire)) {
        on_frame();
    }
    using SwapBuffersFn = BOOL(WINAPI*)(HDC);
    auto orig = reinterpret_cast<SwapBuffersFn>(g_orig_gl_procs[kWglSwapBuffersIndex]);
    return orig ? orig(hdc) : FALSE;
}

extern "C" const char* __stdcall RotulusProxyInfo() {
    return "Rotulus opengl32 proxy v2.0";
}

BOOL WINAPI DllMain(HINSTANCE hinstDLL, DWORD fdwReason, LPVOID lpvReserved) {
    if (fdwReason == DLL_PROCESS_ATTACH) {
        g_self_module = hinstDLL;
        DisableThreadLibraryCalls(hinstDLL);
    } else if (fdwReason == DLL_PROCESS_DETACH && lpvReserved == nullptr) {
        g_rotulus_on_frame.store(nullptr, std::memory_order_release);
        if (g_rotulus_stop) {
            g_rotulus_stop();
            g_rotulus_stop = nullptr;
        }
        if (g_controller_module) {
            FreeLibrary(g_controller_module);
            g_controller_module = nullptr;
        }
        if (g_orig_gl_module) {
            FreeLibrary(g_orig_gl_module);
            g_orig_gl_module = nullptr;
        }
    }
    return TRUE;
}
