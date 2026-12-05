# Rotulus + `UnofficialExanimaMPMod` Verification Checklist

Use this checklist to validate controller support in single-player, host/client co-op sessions, reconnects, UI/chat focus transitions, and Steam Input coexistence.

---

## 1. Pre-Flight & Mod Payload Integrity

1. **Create persistent config outside `gui/game-files/`:**
   - Run: `python -m rotulus init-config`
   - **Expected:** File created at `%APPDATA%\ExanimaCoop\controller\config.toml`.
   - **Check:** Confirm zero files were added or modified inside `<ModDir>\gui\game-files\` or `<ExanimaDir>\`.
2. **Validate config & run diagnostics:**
   - Run: `python -m rotulus validate-config`
   - Run: `python -m rotulus diagnose --mod-dir "<PathToModDir>" --json`
   - **Expected:**
     - `is_valid_layout: true`
     - `steamjoin_present: true`, `handoff_present: true`
     - `payload_sha256` recorded for `gui/game-files/winmm.dll`, `gui/game-files/exanima_coop.dll`, and `gui/coop_launcher.dll`
     - `backend` reports `xinput:xinput1_4.dll` (or `sdl2` if configured) and `controller_connected: true`.

---

## 2. Single-Player Baseline (`Exanima.exe`)

1. Start `python -m rotulus run` in a terminal, then launch `Exanima.exe` normally.
2. **Attach Delay & Foreground Guard:**
   - Before clicking into `Exanima.exe`, move both sticks and press `RT`/`A`.
   - **Pass Criteria:** Zero desktop mouse movement or stray keypresses; controller activates ~`750 ms` after `Exanima.exe` becomes foreground.
3. **Exploration Movement & Camera:**
   - Move Left Stick in full circles and along 45° diagonals.
   - **Pass Criteria:** Smooth 8-way WASD movement with no chatter at diagonal angles; Right Stick moves cursor smoothly; `Left Thumb` + Right Stick orbits camera; `Right Thumb` centers camera (`V`).
4. **Combat Stance & Physics Swings:**
   - Press `Y` (`Tab`) to enter Combat Mode.
   - Sweep Right Stick around the character -> cursor follows an orbital arc inside the window bounds without hitting desktop edges.
   - Hold `RT` while sweeping Right Stick right-to-left and left-to-right -> character executes responsive horizontal/angled swings.
   - Hold `RB` -> executes clean double-tap LMB **overhead strike** and releases cleanly on button up.
   - Hold `LB` -> executes `Alt + LMB` **thrust strike** and releases both `LMB` and `Alt` on button up.
   - Press `B` (`X`) during an overhead strike -> character crouches into the downward blow.

---

## 3. Co-op Host Session (`Exanima Co-op.exe` + `steamjoin.py` / `handoff.py`)

1. Close `Exanima.exe`. Start `python -m rotulus launch-coop --mod-dir "<PathToModDir>" --start-sidecar` (or start `Exanima Co-op.exe` and `rotulus run` separately).
2. **Launcher Isolation:**
   - While `Exanima Co-op.exe` is focused, navigate the launcher GUI and click **Host** / generate a Steam join code (`steamjoin.py`).
   - **Pass Criteria:** Rotulus stays in `SUSPENDED_FOCUS` (`excluded_process:Exanima Co-op.exe`). Controller presses do not click buttons or type into the launcher.
   - Trigger a second `Exanima Co-op.exe` invocation / join-code handoff (`handoff.py`) if applicable -> verify single-instance window handoff succeeds without error.
3. **Host Gameplay & Peer Isolation:**
   - Launch into a co-op session and wait for 1+ client peers to join.
   - Walk, enter combat, swing, overhead, and thrust using the controller.
   - **Pass Criteria:**
     - Only the host's local character moves and swings.
     - Remote client characters do **not** mirror host inputs, warp, or suffer camera/cursor interference.
     - Frame rate and network sync remain smooth (no `SendInput` flooding when sticks are idle inside deadzone).

---

## 4. Co-op Client Session

1. On a client machine running `Exanima Co-op.exe` + `rotulus run`, join the host via Steam join code (`steamjoin.py`).
2. **Pass Criteria:**
   - Client controller drives **only** the client's local character and local window cursor.
   - Host sees client movement/combat replicate normally via `exanima_coop.dll`.
   - Opening the host's pause menu or alt-tabbing on the host does **not** affect the client's controller input, and vice versa.

---

## 5. Reconnect, Level Transitions & Teardown

1. **Client Disconnect & Rejoin:**
   - Disconnect client from the co-op session, return to menu/launcher, rejoin via Steam join code.
   - **Pass Criteria:** Rotulus automatically re-attaches when `Exanima.exe` regains foreground (`attach_delay_ms`) with zero stale held keys.
2. **Mid-Swing Controller Unplug / Battery Loss:**
   - Hold `RT` (swing) or `LB` (thrust) and physically unplug/power off the controller.
   - **Pass Criteria:** Within one tick, `RotulusEngine` detects disconnect and calls `release_all()` -> `LMB` and `LMENU` release immediately; no infinite spinning or stuck attack.
   - Plug controller back in -> reconnects automatically within `poll_reconnect_ms` (`750 ms`).
3. **Clean Exit (`Ctrl+C` or Window Close):**
   - Stop Rotulus while holding Left Stick forward -> `W` is released in `finally` block before process exit.

---

## 6. Chat, Inventory Menus & Mod UI Focus

1. **In-Game / Co-op Chat Suspension:**
   - While moving with Left Stick, press `Enter` (`RETURN`) or `T` to open chat.
   - **Pass Criteria:** Rotulus transitions to `SUSPENDED_CHAT` and releases `W/A/S/D` immediately. Moving controller sticks or pressing `A/B/X/Y` produces **zero** stray inputs while typing.
   - Press `Enter` or `Escape` to close chat -> gameplay bindings resume cleanly.
2. **Inventory & UI Cursor Mode:**
   - Press `BACK` (`I`) to open Inventory.
   - **Pass Criteria:** `I` opens inventory and Rotulus enters `UI_CURSOR`. Sticks move the cursor freely, `A` clicks/drags items, `X` right-clicks, `LB`/`RB` scrolls, `B` (`Escape`) or `BACK` exits UI mode.
3. **Alt-Tab & Steam Overlay (`GameOverlayUI.exe`):**
   - Open Steam Overlay (`Shift+Tab`) or Alt-Tab to `Exanima Co-op.exe` while holding `LT` (`RMB`).
   - **Pass Criteria:** Immediate `release_all()` on focus loss; cursor is free in the overlay/launcher.

---

## 7. Steam Input & External Remapper Coexistence

1. **Double-Input Prevention (`deduplication.mode = "auto"`):**
   - Enable Steam Input for *Exanima* with a default gamepad layout **while** `rotulus run` is active.
   - Press controller face buttons (`A`/`B`/`X`/`Y`) 3+ times.
   - **Pass Criteria:** `DeduplicationGuard` detects correlated external OS inputs alongside `steam_input_detected: true`, logs conflict threshold exceeded, and transitions to `YIELDED_DEDUP` (releasing all Rotulus keys so inputs do not double-fire).
2. **Recommended Coexistence Setup:**
   - Disable Steam Input for *Exanima* (Per-game Override -> **Disable Steam Input**) -> confirm `diagnose` shows `yielded: false` and full Rotulus control works.
   - Alternatively, set `deduplication.mode = "passthrough_native"` and disable conflicting channels under `[deduplication.owned_channels]` if intentionally splitting bindings.

---

## 8. Mod Update Survival Check

1. Record the SHA-256 of `%APPDATA%\ExanimaCoop\controller\config.toml` and customize a value (e.g., `sticks.right.inner_deadzone = 0.14`).
2. Run `Exanima Co-op.exe` -> **Uninstall** and then **Install** (simulating a `gui/game-files/` mod update).
3. Re-run `python -m rotulus diagnose --mod-dir "<PathToModDir>" --json`.
4. **Pass Criteria:**
   - `gui/game-files/winmm.dll` and `gui/game-files/exanima_coop.dll` updated cleanly by `coop_launcher.dll`.
   - `%APPDATA%\ExanimaCoop\controller\config.toml` is **unchanged** and all custom bindings/curves remain intact.
