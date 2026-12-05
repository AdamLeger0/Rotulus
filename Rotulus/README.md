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

## Quick Start

Requires Python 3.11+ on Windows (zero third-party runtime dependencies).

```powershell
# 1. Create persistent update-safe config at %APPDATA%\ExanimaCoop\controller\config.toml
python -m rotulus init-config

# 2. Validate configuration
python -m rotulus validate-config

# 3. Inspect connected controller, foreground state, Steam Input, and (optionally) mod layout
python -m rotulus diagnose --mod-dir "C:\Path\To\ExanimaCoop" --json

# 4. Run the controller sidecar (or launch Exanima Co-op.exe + sidecar together)
python -m rotulus run
# Or:
python -m rotulus launch-coop --mod-dir "C:\Path\To\ExanimaCoop" --start-sidecar
```

## Repository Layout

- [config/default_config.toml](file:///f:/CodeRepos/Rotulus/config/default_config.toml) — Default Exanima-tuned TOML configuration.
- [config/controller.schema.json](file:///f:/CodeRepos/Rotulus/config/controller.schema.json) — Draft 2020-12 JSON Schema for all config sections.
- [rotulus/](file:///f:/CodeRepos/Rotulus/rotulus/__init__.py) — Pure-stdlib Python sidecar implementation (`paths.py`, `config.py`, `curves.py`, `combat.py`, `focus.py`, `dedup.py`, `launcher_bridge.py`, `scheduler.py`, `backends/`).
- [native/](file:///f:/CodeRepos/Rotulus/native/CMakeLists.txt) — Optional C++17 native XInput / `GetLastInputInfo` helper library (`rotulus_abi.h`, `rotulus_xinput.cpp`).
- [docs/ARCHITECTURE_AND_HOOK_PLAN.md](file:///f:/CodeRepos/Rotulus/docs/ARCHITECTURE_AND_HOOK_PLAN.md) — Load/hook order, fallback behavior, and compatibility architecture.
- [docs/COOP_VERIFICATION_CHECKLIST.md](file:///f:/CodeRepos/Rotulus/docs/COOP_VERIFICATION_CHECKLIST.md) — Step-by-step single-player, host/client co-op, reconnect, chat/UI focus, and Steam Input test plan.
- [tests/](file:///f:/CodeRepos/Rotulus/tests/test_coop_integration.py) — Unit and simulated co-op integration tests (`python -m unittest discover -s tests -v`).
