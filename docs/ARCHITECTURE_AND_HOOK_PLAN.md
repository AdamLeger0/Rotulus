# Rotulus Architecture & Hook Plan for `Veliathon/UnofficialExanimaMPMod`

## 1. Compatibility Baseline: `UnofficialExanimaMPMod` Layout

`Veliathon/UnofficialExanimaMPMod` deploys two separate directories on a player's machine:

1. **Mod Launcher Directory** (unzipped into a dedicated folder):
   - `Exanima Co-op.exe` (bundled Python runtime) and `Exanima Co-op._pth`
   - `gui/coop_launcher.dll` (locates the Steam copy of *Exanima*, installs/uninstalls mod files)
   - `gui/exanima_coop_gui/` (Tkinter/Python launcher GUI, including `steamjoin.py` for Steam join codes/lobby handshakes and `handoff.py` for single-instance window handoff)
   - `gui/game-files/winmm.dll` (x64 DLL proxy loaded by `Exanima.exe`)
   - `gui/game-files/exanima_coop.dll` (core multiplayer/co-op runtime payload)
2. **Game Directory** (Steam *Exanima* x64 install folder):
   - `Exanima.exe` (x64 game binary)
   - `winmm.dll` and `exanima_coop.dll` copied there by `coop_launcher.dll`
3. **Persistent User Data (`%APPDATA%\ExanimaCoop\`)**:
   - `launcher.json` (player name, launcher preferences)
   - Co-op saves, logs, and crash dumps (single-player saves remain in `%APPDATA%\Exanima\`)

---

## 2. Chosen Integration Model: Zero-Hook Out-of-Process Sidecar

Rotulus runs as an **out-of-process local input sidecar** (`python -m rotulus run` / `rotulus run`) using Python 3.11+ standard library + Win32 `ctypes` (with an optional C++17 native XInput/RawInput helper in `native/`).

### Why Out-of-Process Sidecar Over In-Process DLL Hooking
| Requirement | Out-of-Process Sidecar (`rotulus`) | In-Process DLL Proxy (`winmm.dll` / `version.dll`) |
| :--- | :--- | :--- |
| **Collision with `winmm.dll` / `exanima_coop.dll`** | **Zero.** Never touches `Exanima.exe`'s import table or `gui/game-files/`. | Must proxy another system DLL (`version.dll`) and coordinate `DllMain` / `WndProc` hooks with `exanima_coop.dll`. |
| **Collision with `Exanima Co-op.exe` / `coop_launcher.dll` / `steamjoin.py` / `handoff.py`** | **Zero.** Launcher runs independently; `launch-coop` simply spawns `Exanima Co-op.exe` with `cwd=mod_dir`. | Any shared launcher patch is overwritten on mod update. |
| **Local-Player-Only Scoping** | Guaranteed: injects Win32 `SendInput` only when the local `Exanima.exe` HWND is foreground; never reads or writes co-op network/entity memory. | Risk of hooking shared input/entity structs or breaking across Exanima patches. |
| **Update Survival** | Config lives in `%APPDATA%\ExanimaCoop\controller\config.toml`; mod updates replacing `gui/game-files/` leave it intact. | DLLs inside the game folder or `gui/game-files/` are overwritten or flagged by `coop_launcher.dll` install/uninstall. |

---

## 3. Startup, Load, Hook & Teardown Order

```mermaid
sequenceDiagram
    participant User
    participant Rotulus as Rotulus Sidecar
    participant Launcher as Exanima Co-op.exe
    participant Game as Exanima.exe (winmm.dll -> exanima_coop.dll)
    participant Steam as Steam Input / OS

    User->>Rotulus: Start `rotulus run` (or `rotulus launch-coop`)
    Rotulus->>Rotulus: Resolve %APPDATA%\ExanimaCoop\controller\config.toml
    Rotulus->>Rotulus: Verify gui/game-files/ untouched (SHA-256 read-only)
    Rotulus->>Rotulus: Init Backend (XInput -> SDL2 -> Noop fallback)
    User->>Launcher: Launch Exanima Co-op.exe (steamjoin.py / handoff.py)
    Note over Rotulus,Launcher: Launcher focused -> Rotulus stays SUSPENDED_FOCUS (0 inputs)
    Launcher->>Game: coop_launcher.dll installs payloads & starts Exanima.exe
    Game->>Game: Windows loads winmm.dll -> loads exanima_coop.dll
    Game-->>Rotulus: Exanima.exe becomes foreground HWND
    Rotulus->>Rotulus: Wait attach_delay_ms (750ms) for winmm/exanima_coop init
    loop Fixed 120 Hz Tick (while Exanima.exe foreground)
        Rotulus->>Steam: Check DeduplicationGuard (env + process + conflict correlation)
        alt Conflict detected / Chat open / Focus lost
            Rotulus->>Game: release_all() -> zero stuck keys/buttons
        else Active local gameplay or UI cursor
            Rotulus->>Game: Tagged SendInput (dwExtraInfo = 0x524F5455)
        end
    end
    User->>Game: Exit game or Alt-Tab
    Rotulus->>Game: Immediate release_all() + return to 10 Hz idle poll
```

### Fallback & Recovery Matrix
1. **Controller Backend Fallback (`rotulus.backends.create_backend`)**:
   - `driver = "auto"`: tries `XInputBackend` (`xinput1_4.dll` -> `xinput1_3.dll` -> `xinput9_1_0.dll`) -> `SDL2Backend` (`SDL2.dll`) -> `NoopBackend`.
   - On `ERROR_DEVICE_NOT_CONNECTED` (`1167`), `RotulusEngine` calls `mapper.reset(dispatcher)` (releasing every held key/mouse button) and throttles reconnect checks via `poll_reconnect_ms`.
2. **Co-op Launcher & Steam Handoff Independence**:
   - `rotulus.launcher_bridge.launch_coop_launcher()` spawns `Exanima Co-op.exe` as a plain child process without injecting `PYTHONPATH`, `DLL` overrides, or stdin/stdout pipes, leaving `coop_launcher.dll`, `steamjoin.py`, and `handoff.py` single-instance IPC untouched.
3. **UIPI Elevation Safety**:
   - If `Exanima.exe` is ever launched elevated while `rotulus` is unelevated, `SendInput` returns `0` with `GetLastError() == 5` (`ERROR_ACCESS_DENIED`). `Win32SendInputDispatcher` sets `uipi_blocked = True` rather than crashing or hanging.
4. **Teardown Safety**:
   - `RotulusEngine.run_forever()` wraps the loop in `try ... finally: mapper.reset(dispatcher); backend.close()` and restores `winmm.timeEndPeriod(1)` inside `_high_res_timer` (scoped strictly to Rotulus's own process, never touching Exanima's `winmm.dll` proxy).

---

## 4. Local-Player-Only Scoping & Focus Guard

`rotulus.focus.FocusManager` guarantees inputs never leak outside the local player's active `Exanima.exe` window:
- **Process Allow/Deny Lists**: Foreground HWND process name must match `target.process_names` (`["Exanima.exe"]`) and must **not** match `target.excluded_process_names` (`Exanima Co-op.exe`, `python.exe`, `pythonw.exe`, `GameOverlayUI.exe`).
- **Window Validity & Attach Delay**: Minimized (`IsIconic`) or zero-area windows are rejected. When a new `Exanima.exe` HWND gains focus (initial launch or restart), Rotulus waits `attach_delay_ms` (default `750 ms`) so `winmm.dll` and `exanima_coop.dll` finish initializing before any input is sent.
- **Instant Release on Focus Loss**: Leaving `Exanima.exe` (Alt-Tab to Discord, Steam Overlay, or `Exanima Co-op.exe`) emits `release_all()` on that transition tick so movement keys or weapon swings never stay stuck.
- **Chat Suspension**: Pressing `chat_open_keys` (`RETURN`, `T`) transitions to `ControlMode.SUSPENDED_CHAT` and calls `release_all()`, allowing normal keyboard typing in co-op chat until `chat_close_keys` (`RETURN`, `ESCAPE`) are pressed.
- **Manual Suspend Chord**: Pressing `BACK + START` toggles `ControlMode.SUSPENDED_MANUAL`.
- **UI Cursor Mode (`ControlMode.UI_CURSOR`)**: Opening Inventory (`BACK` -> `I`) toggles `UI_CURSOR` on button release (ensuring Exanima receives the complete `I` key press+release), suspending combat macros and mapping sticks to smooth UI cursor motion (`A` = LMB, `X` = RMB, `B` = Esc, `LB`/`RB` = scroll wheel).

---

## 5. Exanima Physics & Input Feel Design

*Exanima* uses procedural muscle physics where swing velocity, direction, and reach depend on continuous cursor position relative to the character and discrete button hold timing:
- **Scaled Radial Deadzone + Response Curves (`rotulus/curves.py`)**:
  - `apply_radial_deadzone` enforces $C^0$ continuity from `0.0` at `inner_deadzone` to `1.0` at `outer_deadzone` (no sudden jump when crossing the deadzone rim).
  - Configurable `linear`, `power`, `s_curve`, and `cubic` curves allow gentle micro-aiming near center while preserving full reach for wide horizontal drags.
  - **1-Euro Filter (`one_euro`)** on the right aim stick dampens micro-jitter while holding guard without adding lag during fast swing flicks; **EMA (`ema`)** smooths left-stick movement.
- **8-Way WASD Sector Hysteresis (`Direction8Hysteresis`)**:
  - Adds `sector_hysteresis_deg` (default `6.0°`) around the 22.5° sector boundaries so holding the stick near a diagonal doesn't chatter W/A/S/D keys in Exanima's footwork solver.
- **Orbital Combat Cursor (`ExanimaInputMapper`)**:
  - In `GAMEPLAY_COMBAT`, `orbital_tether` maps the right stick onto an ellipse (`orbit_radius_x_px`, `orbit_radius_y_px`) around the character (`client_center + center_offset`), clamped strictly inside `client_rect` margins (`client_margin_px`), and drives the cursor via a bounded relative servo (`servo_gain`, `servo_max_step_px`) with `SubPixelAccumulator`.
- **Tick-Driven Combat Macros (`CombatMacroEngine`)**:
  - Zero `time.sleep` calls—state transitions advance strictly by `dt_s`:
    - **Overhead (`RB`)**: `LMB down` (`45 ms`) -> `LMB up` (`45 ms`) -> `LMB down` held until release.
    - **Thrust (`LB`)**: `LMENU down` (`20 ms`) -> `LMB down` held until release -> `LMB up`, then `LMENU up`.
    - Canceling mid-macro (release, focus loss, disconnect) immediately releases both `LMB` and `LMENU`.

---

## 6. Input Deduplication (Steam Input & Remappers)

`rotulus.dedup.DeduplicationGuard`:
1. Tags every Rotulus `SendInput` packet with `dwExtraInfo = ROTULUS_EXTRA_INFO (0x524F5455)`.
2. Inspects Steam Input environment variables (`SteamTenfoot`, `SteamController`, `STEAM_CONTROLLER_CONFIG`, `SteamAppId`) and running remapper processes (`DS4Windows.exe`, `reWASD.exe`, `JoyToKey.exe`, `antimicrox.exe`).
3. Runs a runtime correlation check: if gamepad button rising edges correlate within `correlation_window_ms` (`45 ms`) with OS input activity (`GetLastInputInfo`) that Rotulus did **not** just dispatch, it increments a decaying conflict counter. Reaching `conflict_threshold` (`3` hits within `conflict_decay_s`) automatically transitions to `ControlMode.YIELDED_DEDUP` and releases all held inputs.
4. Supports per-channel ownership (`deduplication.owned_channels`: `movement`, `cursor`, `combat`, `camera`, `ui`) so advanced users can split responsibilities (e.g., Steam Input owns UI/menus while Rotulus owns combat/orbital cursor).

---

## 7. Note on Optional In-Process `version.dll` Alternative (Not Default)

If a future use case ever requires in-process hooking inside `Exanima.exe`, **do not replace or wrap `winmm.dll`** (owned by `UnofficialExanimaMPMod`). The only non-colliding system proxy slot would be an x64 `version.dll` forwarding all `GetFileVersionInfo*` / `VerQueryValue*` exports to `%SystemRoot%\System32\version.dll`, calling `DisableThreadLibraryCalls` in `DllMain`, and spawning a deferred worker thread that waits for `exanima_coop.dll` initialization before installing any local `WndProc` filter. Because an in-process DLL is still fragile across *Exanima* and `UnofficialExanimaMPMod` updates, **Rotulus uses the out-of-process sidecar as its primary, recommended design**.
