# Rotulus — Steam-Native Controller Mod for *Exanima* & `UnofficialExanimaMPMod`

**Rotulus** is a lightweight, self-supporting native C++17 x64 controller mod for *Exanima* modeled on **Anvil Controller**'s movement/binding feel. It drops cleanly into your *Exanima* folder alongside Steam and `Veliathon/UnofficialExanimaMPMod` (**UEMM**) — **no manager app, no Python, no Anvil Loader, and zero interference with friends who don't have Rotulus.**

---

## Quick Install (10 Seconds)

### Option 1: One-Line PowerShell Install (No Git Required)
```powershell
irm https://raw.githubusercontent.com/AdamLeger0/Rotulus/main/install.ps1 | iex
```

### Option 2: Download ZIP
1. Click **Code -> Download ZIP** on GitHub and extract anywhere.
2. Double-click **`install.bat`**.

What it installs:
- `opengl32.dll` + `mods\rotulus\` inside your Steam *Exanima* folder (auto-detected).
- Never touches `winmm.dll` (used by UEMM) and refuses to overwrite foreign `opengl32.dll` files (such as ReShade).
- Works automatically whether you launch **Steam Singleplayer** or **`Exanima Co-op.exe` (UEMM)** — and co-op friends without Rotulus are completely unaffected.

---

## Quick Setup in Steam (Recommended)

Everything is managed right inside Steam's built-in controller system:

1. In Steam, right-click **Exanima** -> **Properties -> Controller**.
2. Set **Override for Exanima** to **Enable Steam Input**.
3. Click **Controller Configurator** (or open [`steam://controllerconfig/362490`](steam://controllerconfig/362490), or press `Shift + Tab` in-game -> **Controller Settings**).
4. Choose Steam's standard **Gamepad** template.

> **Why Steam Input?** Steam handles Xbox, PlayStation DualSense / DualShock 4, Nintendo Switch Pro, PowerA, and Steam Deck controllers natively — including Nintendo A/B swapping, deadzones, and back paddles — and feeds them straight to Rotulus inside *Exanima*.  
> *(If Steam Input is disabled, Rotulus automatically falls back to XInput -> bundled SDL2 -> System32 WinMM, while ignoring flight sticks / HOTAS.)*

---

## Tips for Camera, Menus, Sliders, Name Box & In-Game Toggle

- **3rd-Person Right-Stick Camera (Gameplay):** On the game's OpenGL render thread (`wglSwapBuffers`), pushing **Right Stick** smoothly orbits *Exanima*'s camera around you like a standard 3rd-person camera (stopping crisply when released with zero spinning or drift), while your look cursor stays aimed forward in front of the camera. Hold **`RT`** + **Right Stick** to lead directional swings, or tune speed/inversion via `CameraYawSpeedDeg` and `InvertCameraX` in `rotulus.ini`. Only local camera yaw is touched — never networked co-op state (100% UEMM compatible), and an unrecognized *Exanima* binary hash disables the direct bridge safely.
- **Unpinned Cursor + Auto-Menu Detection:** In **Main Menu, Character Creation, Pause Menu, Options, Inventory, Journal, and Dialogues**, Rotulus automatically switches to **Free-Cursor Mode** so the **Right Stick** moves freely across the entire screen (`[0..width-1, 0..height-1]`) to click buttons, drag sliders, and loot freely. Press **`LB + Back`** or **`F9`** anytime to manually toggle Free-Cursor mode in gameplay (for chest looting / dragging world objects).
- **`RB` / `R1` — Recenter Camera:** Press **`RB`** anytime in gameplay to align the camera directly behind your character (`V` fallback, zero hold, zero camera shake).
- **`L3` (Left Stick Click) — Sprint / Modifier:** Hold **`L3`** for `SHIFT`.
- **`R3` (Right Stick Click) — Crouch:** Press **`R3`** to toggle Crouch (`X`).
- **Zero-UI Instant Toggle:** Press **`F8`** (keyboard) or **`Back + Start`** together (controller) anytime in-game to pause/resume Rotulus immediately (rising beep = ON, falling beep = PAUSED).
- **Menus & Character Sliders:** Move with **Right Stick** (no center snap-back!), and hold **`RT` / `R2`** (`MOUSE_LEFT`) to click buttons or drag sliders smoothly.
- **Character Name Text Box:** Click the Name box with **`RT`**, then type on your keyboard — or press **`Steam/Guide + X`** (in Steam Overlay / Big Picture) to open Steam's On-Screen Keyboard!
- **Flight Sticks / HOTAS:** Connected flight sticks (e.g., Saitek X52, Thrustmaster HOTAS) are automatically ignored so they never fight your cursor or lag menus.
- **200 ms Neutral Latch:** On Alt-Tab or controller plug-in, rest sticks/triggers for 0.2s to engage (prevents accidental swings).
- **Optional Advanced Config:** `%APPDATA%\Rotulus\rotulus.ini` is auto-created on first launch and hot-reloads live in-game (`CameraYawSpeedDeg`, `InvertCameraX`, `DirectCameraTie`, `StartInFreeCursor`, `FreeCursorToggleKey`, `FreeCursorToggleButton`, plus all 20 Anvil-style bindings with `Hold`, `Pulse`, or `Toggle` modes).

---

## Default Controls

| Control | Action | Mode |
| --- | --- | --- |
| **Left Stick** | `W / A / S / D` (8-way + 6° hysteresis) | Hold |
| **Right Stick** | 3rd-Person Camera Rotate + Forward Aim (`RT` + Stick = Swing Lead; `Free Cursor` auto in menus) | Direct |
| **`RB` / `R1`** | **Recenter Camera** behind character (`V` fallback) | Align / Pulse |
| **`L3` (Left Stick Click)** | `SHIFT` (Sprint / Modifier) | Hold |
| **`R3` (Right Stick Click)** | `X` (Crouch) | Toggle |
| **`LB + Back` or `F9`** | **Toggle Manual Free-Cursor Mode** | Toggle |
| **`A` / Cross** (`South`) | `Q` (Use Power / Thaumaturgy) | Hold |
| **`RT` / `R2`** | `MOUSE_LEFT` (Swing / Attack / Menu Click & Drag) | Hold |
| **`LT` / `L2`** | `MOUSE_RIGHT` (Move / Ready) | Hold |
| **`LB` / `L1`** | `ALT` (Thrust / Modifier) | Hold |
| **`X` / Square** (`West`) | `TAB` (Toggle Combat) | Pulse |
| **`Y` / Triangle** (`North`) | `I` (Inventory) | Pulse |
| **`B` / Circle** (`East`) | `SPACE` | Hold |
| **D-Pad Up / Down** | `F` (Flip Weapon) / `R` (Switch Weapon) | Pulse |
| **D-Pad Left / Right** | `LEFT` / `RIGHT` | Hold |
| **Back / Select** | `K` (Skill Tree) | Pulse |
| **Start / Menu** | `ESC` | Pulse |
| **`F8` or `Back + Start`** | **Pause / Resume Rotulus** | Toggle |

---

## Uninstalling

Double-click **`uninstall.bat`** (or run `.\uninstall.ps1`; pass `-PurgeConfig` to also delete `%APPDATA%\Rotulus`). Only Rotulus's `opengl32.dll` and `mods\rotulus\` are removed — UEMM (`winmm.dll`) and game files stay untouched.

## Building From Source

Requires Visual Studio 2019/2022 Build Tools (x64 `cl.exe` + `ml64.exe`) and Python 3.11+ (build-time only for generating the OpenGL export table):

```powershell
.\native\build.ps1
```
