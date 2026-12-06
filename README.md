# Rotulus — Controller Support for *Exanima* & `Veliathon/UnofficialExanimaMPMod`

**Rotulus** is a zero-hook, out-of-process controller support sidecar for *Exanima* designed specifically to coexist cleanly with [`Veliathon/UnofficialExanimaMPMod`](https://github.com/Veliathon/UnofficialExanimaMPMod) (`Exanima Co-op.exe`, `gui/coop_launcher.dll`, `gui/exanima_coop_gui/`, `gui/game-files/winmm.dll`, and `gui/game-files/exanima_coop.dll`).

> **Note:** This repository is a standalone companion project aligned to `UnofficialExanimaMPMod`'s layout. It does not bundle, patch, or redistribute any *Exanima* or co-op mod binaries.

## Key Features

- **Zero DLL / Hook Collision:** Runs out-of-process via Win32 `ctypes` (`XInput`, optional `SDL2`, tagged `SendInput`), never touching `winmm.dll`, `exanima_coop.dll`, `coop_launcher.dll`, `steamjoin.py`, or `handoff.py`.
- **Strict Local-Player Scoping:** Injects inputs only when the local `Exanima.exe` window is foreground and non-minimized, after a configurable `attach_delay_ms`. Automatically suspends and releases all held keys on Alt-Tab, `Exanima Co-op.exe` focus, Steam Overlay (`GameOverlayUI.exe`), or chat keys.
- **Exanima Physics-Aware Feel:**
  - Scaled radial deadzones, `linear` / `power` / `s_curve` / `cubic` response curves, and `One-Euro` / `EMA` stick smoothing (`rotulus/curves.py`).
  - 8-way WASD sector hysteresis (`Direction8Hysteresis`) to stop diagonal footwork chatter.
  - Orbital combat cursor tether (`orbital_tether`) clamped to client margins with `SubPixelAccumulator`.
  - Deterministic, tick-driven Overhead (`RB` -> double-LMB hold) and Thrust (`LB` -> `Alt + LMB` hold) combat macros with zero `time.sleep` calls.
- **Steam Input & Remapper Deduplication:** Tags synthetic events with `dwExtraInfo = 0x524F5455`, detects Steam Input / remappers (`DS4Windows.exe`, `reWASD.exe`, etc.), and auto-yields or scopes channels via `DeduplicationGuard`.
- **Update-Safe Config:** Persists user settings at `%APPDATA%\ExanimaCoop\controller\config.toml`, outside `gui/game-files/` payloads replaced during mod updates.

---

## Requirements

- **OS:** Windows 10 or Windows 11 (x64)
- **Python:** Python **3.11 or newer** — zero third-party runtime dependencies (uses only the Python standard library).
  - If you don't have Python yet, install it with `winget install Python.Python.3.12` or download it from [python.org/downloads/windows](https://www.python.org/downloads/windows/) (check **"Add python.exe to PATH"**). The PowerShell installer below can also offer to install Python 3.12 via `winget` automatically.
- **Controller:** Any XInput controller (Xbox One / Series / 360) or an SDL2-supported controller (PlayStation / Switch Pro, with `SDL2.dll`).

---

## Installation

### Option 1: One-Line Windows Installer (Recommended — No Git Required)

Open **PowerShell** and run:

```powershell
irm https://raw.githubusercontent.com/AdamLeger0/Rotulus/main/install.ps1 | iex
```

What this does:
1. Finds Python 3.11+ (or offers to install Python 3.12 via `winget`).
2. Installs Rotulus cleanly into `%LOCALAPPDATA%\Rotulus` (never touching your *Exanima* or `UnofficialExanimaMPMod` files).
3. Adds `rotulus` to your User `PATH`.
4. Creates Start Menu shortcuts under **Rotulus** (**Start Rotulus**, **Rotulus Diagnostics**, **Edit Rotulus Config**, **Uninstall Rotulus**).
5. Initializes and validates your persistent config at `%APPDATA%\ExanimaCoop\controller\config.toml`.

Optional installer flags (when running the downloaded script locally):

```powershell
# Also create a co-op launcher shortcut and a Desktop icon:
.\install.ps1 -ModDir "C:\Path\To\ExanimaCoop" -DesktopShortcut
```

Other supported flags: `-InstallDir`, `-Ref`, `-AutoStart`, `-NoPath`, `-NoShortcuts`, `-ForceConfig`, `-NonInteractive`.

### Option 2: Download ZIP & Double-Click Installer

1. Click **Code -> Download ZIP** on [GitHub](https://github.com/AdamLeger0/Rotulus) and extract the folder anywhere.
2. Double-click **`install.bat`** (or right-click **`install.ps1`** -> **Run with PowerShell**).
3. To pre-configure your co-op mod folder shortcut, run from PowerShell inside the extracted folder:
   ```powershell
   .\install.ps1 -ModDir "C:\Path\To\ExanimaCoop" -DesktopShortcut
   ```

### Option 3: Install via `pip` or `pipx`

If you already use `pip` or `pipx`:

```powershell
pip install git+https://github.com/AdamLeger0/Rotulus.git
```

Or isolated with `pipx`:

```powershell
pipx install git+https://github.com/AdamLeger0/Rotulus.git
```

### Option 4: From Source (Developer / Editable Install)

```powershell
git clone https://github.com/AdamLeger0/Rotulus.git
cd Rotulus
python -m pip install -e .
```

Or run directly from the repository root without installing:

```powershell
python -m rotulus --help
```

---

## How to Use (Rotulus Hub GUI, Steam & Co-op Mod)

### Easiest Way: Open **Rotulus Hub** (GUI)

Open **Rotulus Hub** from your **Start Menu** or **Desktop** (or run `rotulus gui` / `rotulus-gui`).

From one Steam-style window you can:
- **Play Singleplayer** (*Exanima* via Steam or direct `Exanima.exe`)
- **Play Multiplayer** (`Veliathon/UnofficialExanimaMPMod` / `Exanima Co-op.exe`)
- **Configure Controller Settings** (deadzones, curves, smoothing, bindings) and jump straight to **Steam Controller Settings** (`steam://controllerconfig/362490`)
- **Auto-detect or manually browse** your Steam *Exanima* and `UnofficialExanimaMPMod` folders
- **Check & install GitHub updates** in one click without losing your config

> If you just installed via Option 1 or 2 and `rotulus` isn't recognized in an already-open terminal, open a new terminal window (or use the **Rotulus Hub** shortcut).

### 1. Regular Steam *Exanima* (Steam Launch Option)

Run `rotulus steam-launch-option` (also printed at the end of `install.ps1`), then paste the printed line into:
**Steam -> *Exanima* -> Properties -> General -> Launch Options**.

- Launches Rotulus silently (`pythonw.exe`, no extra console window) whenever you hit **Play** in Steam.
- Forwards all Steam arguments (including Steam Join invites) verbatim to `Exanima.exe`.
- Stops automatically as soon as you exit *Exanima*.

### 2. `Veliathon/UnofficialExanimaMPMod` (`Exanima Co-op.exe`)

- **Option A — Automatic for Everything (Recommended):**
  Run `rotulus autostart enable` (or pass `-AutoStart` to `install.ps1`). Rotulus runs silently in the background on Windows sign-in (`10 Hz` idle, zero inputs) and attaches automatically whether you launch *Exanima* from Steam, `Exanima Co-op.exe`, or a Steam co-op join invite. (Turn off anytime with `rotulus autostart disable`.)
- **Option B — On-Demand Co-op Launcher:**
  ```powershell
  # Verify controller + UnofficialExanimaMPMod layout (read-only check)
  rotulus diagnose --mod-dir "C:\Path\To\ExanimaCoop"

  # Launch Exanima Co-op.exe and the Rotulus sidecar together
  rotulus launch-coop --mod-dir "C:\Path\To\ExanimaCoop" --start-sidecar --exit-when-done
  ```
  (If you set `coop_safety.mod_dir` in `config.toml`, you can omit `--mod-dir`.)

### 3. Manual / Standalone Sidecar

```powershell
rotulus diagnose
rotulus run
```

### Multiplayer & Mixed-Lobby Safety Guarantee

- **Safe with players who do NOT have Rotulus:** Rotulus only sends local inputs (`SendInput`) to the local game window. It does not modify `Exanima.exe`, UEMM's `winmm.dll`, `exanima_coop.dll`, `coop_launcher.dll`, `steamjoin.py`, `handoff.py`, or UEMM network traffic. Other players do not need Rotulus to join a UEMM session.
- **No duplicate sidecars:** A Win32 mutex (`Local\RotulusSidecarMutex`) ensures that even if you have both background auto-start and the Steam Launch Option enabled at the same time, only one Rotulus input loop runs.

### Configuration

Your settings live at `%APPDATA%\ExanimaCoop\controller\config.toml` (override with `ROTULUS_CONFIG_PATH` or `--config`), safely outside `gui/game-files/`.

```powershell
# Create default config if missing (use --force to reset)
rotulus init-config

# Validate your edits before playing
rotulus validate-config
```

> **Steam Input Tip:** Rotulus automatically detects Steam Input and external remappers (`DS4Windows.exe`, `reWASD.exe`, etc.) via `DeduplicationGuard`. For the cleanest direct feel without double inputs, disabling Steam Input for *Exanima* in Steam Properties -> Controller is recommended.

---

## Default Controller Layout

Bindings are customizable in `%APPDATA%\ExanimaCoop\controller\config.toml` (`[bindings.gameplay]` and `[bindings.ui]`):

| Control | Gameplay Action | UI / Inventory Mode |
| --- | --- | --- |
| **Left Stick** | 8-way movement (`W/A/S/D`) | — |
| **Right Stick** | Orbital combat cursor (`orbital_tether`) / free cursor | Cursor movement |
| **RT** | Swing / Attack (`swing`) | — |
| **LT** | Move to cursor (`move_to_cursor`) | — |
| **RB** | Overhead strike macro (`overhead_strike`) | Scroll down (`scroll_down`) |
| **LB** | Thrust strike macro (`thrust_strike`) | Scroll up (`scroll_up`) |
| **A** | Interact (`interact`) | Left click (`left_click`) |
| **X** | — | Right click (`right_click`) |
| **B** | Crouch (`crouch` -> `X`) | Back (`back`) |
| **Y** | Toggle combat stance (`toggle_combat` -> `TAB`) | — |
| **Right Stick Click** | Center camera (`center_camera` -> `V`) | — |
| **Left Stick Click** | Hold camera orbit (`camera_orbit_hold`) | — |
| **Back / View** | Inventory / toggle UI mode (`inventory` -> `I`) | Exit UI mode (`exit_ui_mode`) |
| **Start / Menu** | Pause menu (`pause_menu` -> `ESCAPE`) | — |
| **D-Pad Left / Right** | Quick slot 1 (`1`) / Quick slot 2 (`2`) | — |
| **Back + Start** | Suspend / resume Rotulus input (`suspend_chord`) | — |

---

## Updating & Uninstalling

### Updating

- **Installer install:** Re-run `irm https://raw.githubusercontent.com/AdamLeger0/Rotulus/main/install.ps1 | iex` (or `.\install.ps1`). Your `%APPDATA%\ExanimaCoop\controller\config.toml` is preserved unless you pass `-ForceConfig`.
- **`pip` / `pipx` install:**
  ```powershell
  pip install --upgrade --force-reinstall git+https://github.com/AdamLeger0/Rotulus.git
  ```

### Uninstalling

- **Installer install:** Use **Start Menu -> Rotulus -> Uninstall Rotulus**, or run:
  ```powershell
  & "$env:LOCALAPPDATA\Rotulus\uninstall.ps1"
  ```
  Saved config and logs under `%APPDATA%\ExanimaCoop\controller\` are preserved by default; add `-PurgeConfig` to delete them too.
- **`pip` install:**
  ```powershell
  pip uninstall rotulus
  ```

---

## Development & Optional Native Helper

Run the unit and simulated co-op integration test suite:

```powershell
python -m unittest discover -s tests -v
```

Optional C++17 native XInput / `GetLastInputInfo` helper ([`native/CMakeLists.txt`](native/CMakeLists.txt), Windows x64):

```powershell
cmake -S native -B native/build -A x64
cmake --build native/build --config Release
```

## Repository Layout

- [`install.ps1`](install.ps1) / [`install.bat`](install.bat) / [`uninstall.ps1`](uninstall.ps1) — Self-contained Windows installer & uninstaller.
- [`config/default_config.toml`](config/default_config.toml) — Default Exanima-tuned TOML configuration.
- [`config/controller.schema.json`](config/controller.schema.json) — Draft 2020-12 JSON Schema for all config sections.
- [`rotulus/`](rotulus/__init__.py) — Pure-stdlib Python sidecar & Steam-style Hub GUI (`gui.py`, `updater.py`, `steam.py`, `single_instance.py`, `hub_state.py`, `paths.py`, `config.py`, `curves.py`, `combat.py`, `focus.py`, `dedup.py`, `launcher_bridge.py`, `scheduler.py`, `backends/`).
- [`native/`](native/CMakeLists.txt) — Optional C++17 native XInput / `GetLastInputInfo` helper library (`rotulus_abi.h`, `rotulus_xinput.cpp`).
- [`docs/ARCHITECTURE_AND_HOOK_PLAN.md`](docs/ARCHITECTURE_AND_HOOK_PLAN.md) — Load/hook order, fallback behavior, and compatibility architecture.
- [`docs/COOP_VERIFICATION_CHECKLIST.md`](docs/COOP_VERIFICATION_CHECKLIST.md) — Step-by-step single-player, host/client co-op, reconnect, chat/UI focus, and Steam Input test plan.
- [`tests/`](tests/test_coop_integration.py) — Unit and simulated co-op integration tests.
