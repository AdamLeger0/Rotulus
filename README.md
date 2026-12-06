# Rotulus v2.0 — Native Controller Mod for *Exanima* & `UnofficialExanimaMPMod`

**Rotulus** is a **self-supporting, native C++17 x64 controller mod** for *Exanima* modeled on **Anvil Controller 0.4.0**'s movement/binding feel and **UEMM (`Veliathon/UnofficialExanimaMPMod`)**'s one-click deployment architecture.

It runs **in-process** inside `Exanima.exe` via an x64 `opengl32.dll` proxy — so it **never touches `winmm.dll` (owned by UEMM)**, requires **zero Anvil Loader** and **zero Python to play**, works identically in **both Singleplayer Steam and UEMM Multiplayer**, and is **100% safe with co-op friends who do not have Rotulus installed**.

---

## Key Features

- **Works Through Steam's Controller System + Built-In Multi-Backend Fallback:**
  - **Steam Input:** Because Rotulus runs inside `Exanima.exe`, Steam's own virtual XInput hook feeds ANY Steam-configured controller (Xbox, DualSense, DualShock 4, Switch Pro, PowerA, Steam Deck) directly into Rotulus — customize per-game profiles in `steam://controllerconfig/362490`.
  - **Auto Fallback (`Backend = 0`):** If Steam Input is off, Rotulus automatically falls back through `XInput` -> bundled zlib `SDL2 2.30.12` (HIDAPI) -> `System32\winmm.dll` (with RawInput Gamepad-over-HOTAS prioritization).
- **Zero-UI Instant In-Game Toggle:**
  - Press **`F8`** on keyboard or **`Back + Start`** together on your controller anytime in-game to pause/resume Rotulus immediately (with rising/falling audio feedback tones and optional short rumble pulse).
  - Pressing `Back + Start` suppresses individual `Back`/`Start` actions so toggling never accidentally opens Journal/Pause.
- **Anvil-Style Movement & Feel (`240 Hz` high-resolution loop):**
  - 200 ms neutral-latch auto-connect on focus/plug-in (prevents stray inputs on Alt-Tab).
  - Crisp 8-way WASD movement with scaled radial deadzone + `6°` sector hysteresis.
  - Smooth direct right-stick free cursor with power curve, exponential smoothing, sub-pixel accumulator, and window client-rect clamping.
  - All 20 Anvil actions supporting **Hold (`0`)**, **Pulse (`1`)**, and **Toggle (`2`)** modes, hot-reloaded live from `%APPDATA%\Rotulus\rotulus.ini`.
- **Singleplayer & UEMM Co-op Safe:**
  - UEMM owns `winmm.dll`; Rotulus owns `opengl32.dll` + `mods\rotulus\`. Both coexist cleanly with zero DLL or hook conflicts.
  - Strictly client-side local input (`SendInput` tagged `0x524F5455`, active only when `Exanima.exe` is foreground) — peers in UEMM without Rotulus are completely unaffected.

---

## Installation (1 Command — No Git or Anvil Loader Required)

Run in **PowerShell**:

```powershell
irm https://raw.githubusercontent.com/AdamLeger0/Rotulus/main/install.ps1 | iex
```

Or download the ZIP from GitHub and double-click **`install.bat`**.

What this does:
1. Auto-detects your Steam *Exanima* folder and installs `opengl32.dll` + `mods\rotulus\` (never overwriting ReShade or touching UEMM's `winmm.dll`).
2. If Python 3.11+ is present, also installs the Steam-style **Rotulus Manager** GUI (`Rotulus Manager` on Desktop / Start Menu) for launching Singleplayer & UEMM, opening Steam Controller Settings, editing `rotulus.ini`, and updating from GitHub. *(Playing the game itself requires zero Python.)*

---

## Default Controls (Anvil / Exanima Layout)

| Controller Input | Default Output | Mode |
| --- | --- | --- |
| **Left Stick** | `W / A / S / D` (8-way + 6° hysteresis) | Hold |
| **Right Stick** | Smooth Cursor (`950 px/s`) | Direct |
| **RT / R2** | `MOUSE_LEFT` (Swing / Attack) | Hold |
| **LT / L2** | `MOUSE_RIGHT` (Move / Ready) | Hold |
| **RB / R1** | `SHIFT` (Sprint / Modifier) | Hold |
| **LB / L1** | `ALT` (Thrust / Modifier) | Hold |
| **A / Cross** (`South`) | `E` (Interact) | Hold |
| **B / Circle** (`East`) | `SPACE` | Hold |
| **X / Square** (`West`) | `TAB` (Combat Mode) | Pulse |
| **Y / Triangle** (`North`) | `I` (Inventory) | Pulse |
| **D-Pad Up / Down** | `Q` / `R` | Pulse |
| **D-Pad Left / Right** | `LEFT` / `RIGHT` | Hold |
| **L3 / R3** | `C` / `V` | Pulse |
| **Back / Select** | `J` | Pulse |
| **Start / Menu** | `ESC` | Pulse |
| **`F8` or `Back + Start`** | **Pause / Resume Rotulus** | Toggle |

---

## Building From Source (Developers)

Requires Visual Studio 2019/2022 Build Tools (x64 `cl.exe` + `ml64.exe`) and Python 3.11+:

```powershell
# Build opengl32.dll proxy + rotulus_controller.dll + run C++ unit tests
.\native\build.ps1

# Run Python deployment, config, and Manager GUI tests
python -m unittest discover -s tests -v

# Launch the Rotulus Manager GUI from source
python -m rotulus gui
```

## Uninstalling

- Run **Start Menu -> Rotulus -> Uninstall Rotulus**, or run `.\uninstall.ps1` (add `-PurgeConfig` to also delete `%APPDATA%\Rotulus\rotulus.ini`).
- Only removes Rotulus's `opengl32.dll` (verified via `RotulusProxyInfo` export) and `mods\rotulus\`, leaving UEMM untouched.
