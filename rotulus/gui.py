"""Steam-UX Rotulus Manager GUI (Deploy + Launch SP/UEMM + Steam Controller + rotulus.ini + Updater)."""

from __future__ import annotations

import copy
import ctypes
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from importlib import resources
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable

from rotulus import __version__
from rotulus.deploy import (
    GameInstallStatus,
    find_dist_game_files,
    find_uemm_mod_dir,
    inspect_game_install,
    install_mod,
    launch_coop_launcher,
    uninstall_mod,
)
from rotulus.hub_state import HubState, load_hub_state, resolve_hub_state_path, save_hub_state
from rotulus.ini_config import (
    ACTION_SPECS,
    KEY_CHOICES,
    IniConfig,
    ensure_default_ini_config,
    load_ini_config,
    resolve_ini_path,
    resolve_log_path,
    save_ini_config,
)
from rotulus.steam import (
    STEAM_CONTROLLER_CONFIG_URI,
    STEAM_EXANIMA_PROPERTIES_URI,
    STEAM_GLOBAL_CONTROLLER_SETTINGS_URI,
    find_steam_exanima_dir,
    launch_steam_exanima,
    open_steam_uri,
)
from rotulus.updater import (
    GITHUB_REPO_URL,
    UpdateInfo,
    apply_update,
    check_for_updates,
    detect_install_root,
    read_installed_metadata,
)

# Steam Desktop Palette
BG_DARK = "#171a21"
BG_NAVY = "#1b2838"
BG_CARD = "#213042"
BG_CARD_ALT = "#1a2533"
BG_INPUT = "#121820"
BORDER = "#2a475e"
ACCENT_BLUE = "#1a9fff"
ACCENT_BLUE_HOVER = "#47bfff"
STEAM_GREEN = "#5ba32b"
STEAM_GREEN_HOVER = "#75c23d"
DANGER_RED = "#c94a4a"
DANGER_RED_HOVER = "#e05c5c"
BTN_NEUTRAL = "#2c3d50"
BTN_NEUTRAL_HOVER = "#384e66"
TEXT_PRIMARY = "#edf2f7"
TEXT_SECONDARY = "#8f98a0"
WARN_AMBER = "#f59e0b"

BACKEND_LABELS = (
    "0: Auto (Steam/XInput -> SDL2 -> WinMM)",
    "1: XInput Only (Steam Input / Xbox)",
    "2: SDL2 Only (PlayStation / Switch / Pro)",
    "3: WinMM HID Only (DirectInput)",
)
MODE_LABELS = ("0: Hold", "1: Pulse", "2: Toggle")


def _enable_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _find_asset_path(filename: str) -> Path | None:
    try:
        cand = resources.files("rotulus").joinpath("assets", filename)
        p = Path(str(cand))
        if p.is_file():
            return p
    except Exception:
        pass
    local = Path(__file__).resolve().parent / "assets" / filename
    return local if local.is_file() else None


def _make_button(
    parent: tk.Misc,
    text: str,
    command: Callable[[], None],
    bg: str = BTN_NEUTRAL,
    hover_bg: str = BTN_NEUTRAL_HOVER,
    fg: str = TEXT_PRIMARY,
    font: tuple[str, int, str] | tuple[str, int] = ("Segoe UI", 10, "bold"),
    padx: int = 14,
    pady: int = 7,
) -> tk.Button:
    btn = tk.Button(
        parent,
        text=text,
        command=command,
        bg=bg,
        fg=fg,
        activebackground=hover_bg,
        activeforeground=fg,
        relief="flat",
        bd=0,
        highlightthickness=0,
        cursor="hand2",
        font=font,
        padx=padx,
        pady=pady,
    )
    btn.bind("<Enter>", lambda _e: btn.configure(bg=hover_bg) if str(btn["state"]) != "disabled" else None)
    btn.bind("<Leave>", lambda _e: btn.configure(bg=bg))
    return btn


def probe_native_controller(backend_mode: int, controller_index: int) -> tuple[bool, str]:
    """Probe connected controller using rotulus_controller.dll if present."""
    if sys.platform != "win32":
        return False, "windows-only"
    gf = find_dist_game_files()
    if gf is None:
        return False, "dll-not-found"
    ctrl_dll = gf / "mods" / "rotulus" / "rotulus_controller.dll"
    if not ctrl_dll.is_file():
        return False, "dll-not-found"
    try:
        lib = ctypes.WinDLL(str(ctrl_dll))
        lib.RotulusProbeController.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
        lib.RotulusProbeController.restype = ctypes.c_int
        buf = ctypes.create_string_buffer(64)
        ok = bool(lib.RotulusProbeController(int(backend_mode), int(controller_index), buf, 64))
        return ok, buf.value.decode("utf-8", errors="replace")
    except Exception as exc:
        return False, str(exc)


class RotulusManagerApp:
    """Steam-UX Rotulus v2.0 Manager: Install/Uninstall, Launch SP/UEMM, Settings & Updater."""

    def __init__(
        self,
        config_path: Path | None = None,
        hub_state_path: Path | None = None,
        auto_check_updates: bool | None = None,
    ) -> None:
        _enable_dpi_awareness()
        self.root = tk.Tk()
        self.root.title(f"Rotulus — Exanima Controller & Co-op Manager (v{__version__})")
        self.root.geometry("1020x720")
        self.root.minsize(880, 620)
        self.root.configure(bg=BG_NAVY)

        self.config_path = config_path if config_path is not None else resolve_ini_path()
        ensure_default_ini_config(self.config_path)
        self.cfg: IniConfig = load_ini_config(self.config_path)

        self.hub_state_path = (
            hub_state_path if hub_state_path is not None else resolve_hub_state_path(self.config_path)
        )
        self.hub_state: HubState = load_hub_state(self.hub_state_path)
        if auto_check_updates is not None:
            self.hub_state.auto_check_updates = auto_check_updates

        self._ui_queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._images: list[tk.PhotoImage] = []
        self._latest_update: UpdateInfo | None = None
        self._closed = False

        self._configure_icons()
        self._configure_ttk_styles()
        self._build_layout()
        self._auto_discover_paths_initial()
        self._refresh_all_views()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(120, self._drain_ui_queue)
        self.root.after(200, self._poll_pad_loop)

        if self.hub_state.auto_check_updates:
            self.root.after(700, lambda: self._check_updates_async(silent_errors=True))

    def _configure_icons(self) -> None:
        png_path = _find_asset_path("rotulus.png")
        if png_path is not None:
            try:
                img = tk.PhotoImage(file=str(png_path))
                self._images.append(img)
                self.root.iconphoto(True, img)
            except Exception:
                pass
        ico_path = _find_asset_path("rotulus.ico")
        if sys.platform == "win32" and ico_path is not None:
            try:
                self.root.iconbitmap(default=str(ico_path))
            except Exception:
                pass

    def _configure_ttk_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "Steam.TCombobox",
            fieldbackground=BG_INPUT,
            background=BTN_NEUTRAL,
            foreground=TEXT_PRIMARY,
            arrowcolor=TEXT_PRIMARY,
            bordercolor=BORDER,
            lightcolor=BORDER,
            darkcolor=BORDER,
        )
        style.map(
            "Steam.TCombobox",
            fieldbackground=[("readonly", BG_INPUT)],
            foreground=[("readonly", TEXT_PRIMARY)],
            selectbackground=[("readonly", ACCENT_BLUE)],
            selectforeground=[("readonly", TEXT_PRIMARY)],
        )
        style.configure(
            "Steam.Vertical.TScrollbar",
            background=BTN_NEUTRAL,
            troughcolor=BG_DARK,
            bordercolor=BG_DARK,
            arrowcolor=TEXT_SECONDARY,
        )

    def _build_layout(self) -> None:
        topbar = tk.Frame(self.root, bg=BG_DARK, height=64)
        topbar.pack(fill="x", side="top")
        topbar.pack_propagate(False)

        brand = tk.Frame(topbar, bg=BG_DARK)
        brand.pack(side="left", padx=(16, 24), pady=8)
        emblem_path = _find_asset_path("rotulus_48.png")
        if emblem_path is not None:
            try:
                emblem = tk.PhotoImage(file=str(emblem_path))
                self._images.append(emblem)
                tk.Label(brand, image=emblem, bg=BG_DARK).pack(side="left", padx=(0, 10))
            except Exception:
                pass

        tcol = tk.Frame(brand, bg=BG_DARK)
        tcol.pack(side="left")
        tk.Label(tcol, text="ROTULUS", bg=BG_DARK, fg=TEXT_PRIMARY, font=("Segoe UI", 14, "bold")).pack(anchor="w")
        tk.Label(
            tcol,
            text=f"v{__version__} • EXANIMA CONTROLLER & CO-OP",
            bg=BG_DARK,
            fg=TEXT_SECONDARY,
            font=("Segoe UI", 8, "bold"),
        ).pack(anchor="w")

        nav = tk.Frame(topbar, bg=BG_DARK)
        nav.pack(side="left", fill="y")
        self._tab_buttons: dict[str, tuple[tk.Button, tk.Frame]] = {}
        for tid, label in (("hub", "HUB & PLAY"), ("controller", "CONTROLLER"), ("updates", "UPDATES & LOGS")):
            holder = tk.Frame(nav, bg=BG_DARK)
            holder.pack(side="left", fill="y", padx=4)
            btn = tk.Button(
                holder,
                text=label,
                command=lambda t=tid: self._select_tab(t),
                bg=BG_DARK,
                fg=TEXT_SECONDARY,
                activebackground=BG_DARK,
                activeforeground=TEXT_PRIMARY,
                relief="flat",
                bd=0,
                cursor="hand2",
                font=("Segoe UI", 10, "bold"),
                padx=14,
            )
            btn.pack(side="top", fill="both", expand=True)
            line = tk.Frame(holder, bg=BG_DARK, height=3)
            line.pack(side="bottom", fill="x")
            self._tab_buttons[tid] = (btn, line)

        right = tk.Frame(topbar, bg=BG_DARK)
        right.pack(side="right", padx=16)

        self._update_pill = _make_button(
            right,
            text="↑ UPDATE",
            command=lambda: self._select_tab("updates"),
            bg=ACCENT_BLUE,
            hover_bg=ACCENT_BLUE_HOVER,
            font=("Segoe UI", 8, "bold"),
            padx=10,
            pady=4,
        )
        self._mod_pill = tk.Label(
            right,
            text="○ MOD NOT INSTALLED",
            bg=BG_CARD_ALT,
            fg=TEXT_SECONDARY,
            font=("Segoe UI", 8, "bold"),
            padx=10,
            pady=5,
        )
        self._mod_pill.pack(side="right", padx=(6, 0))

        self._pad_pill = tk.Label(
            right,
            text="○ CHECKING PAD",
            bg=BG_CARD_ALT,
            fg=TEXT_SECONDARY,
            font=("Segoe UI", 8, "bold"),
            padx=10,
            pady=5,
        )
        self._pad_pill.pack(side="right", padx=(6, 0))

        tk.Frame(self.root, bg=BORDER, height=1).pack(fill="x", side="top")

        self._content = tk.Frame(self.root, bg=BG_NAVY)
        self._content.pack(fill="both", expand=True)

        statusbar = tk.Frame(self.root, bg=BG_DARK, height=28)
        statusbar.pack(fill="x", side="bottom")
        statusbar.pack_propagate(False)
        self._status_var = tk.StringVar(value="Ready.")
        tk.Label(
            statusbar,
            textvariable=self._status_var,
            bg=BG_DARK,
            fg=TEXT_SECONDARY,
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(side="left", padx=14)

        self._tabs: dict[str, tk.Frame] = {
            "hub": self._build_hub_tab(self._content),
            "controller": self._build_controller_tab(self._content),
            "updates": self._build_updates_tab(self._content),
        }
        self._select_tab("hub")

    def _select_tab(self, tab_id: str) -> None:
        for tid, frame in self._tabs.items():
            btn, line = self._tab_buttons[tid]
            if tid == tab_id:
                frame.pack(fill="both", expand=True)
                btn.configure(fg=TEXT_PRIMARY)
                line.configure(bg=ACCENT_BLUE)
            else:
                frame.pack_forget()
                btn.configure(fg=TEXT_SECONDARY)
                line.configure(bg=BG_DARK)
        if tab_id == "updates":
            self._refresh_log_viewer()

    def _make_card(self, parent: tk.Misc, title: str, subtitle: str = "") -> tk.Frame:
        outer = tk.Frame(parent, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1)
        hdr = tk.Frame(outer, bg=BG_CARD)
        hdr.pack(fill="x", padx=16, pady=(12, 4))
        tk.Label(hdr, text=title, bg=BG_CARD, fg=TEXT_PRIMARY, font=("Segoe UI", 10, "bold"), anchor="w").pack(
            anchor="w"
        )
        if subtitle:
            tk.Label(
                hdr,
                text=subtitle,
                bg=BG_CARD,
                fg=TEXT_SECONDARY,
                font=("Segoe UI", 9),
                anchor="w",
                wraplength=860,
                justify="left",
            ).pack(anchor="w", pady=(2, 0))
        body = tk.Frame(outer, bg=BG_CARD)
        body.pack(fill="both", expand=True, padx=16, pady=(4, 14))
        outer._body = body  # type: ignore[attr-defined]
        return outer

    # ------------------------------------------------------------------
    # Tab 1: HUB & PLAY
    # ------------------------------------------------------------------
    def _build_hub_tab(self, parent: tk.Misc) -> tk.Frame:
        page = tk.Frame(parent, bg=BG_NAVY)

        # Card 1: Mod Installation (UEMM-style)
        inst_card = self._make_card(
            page,
            "1. INSTALL ROTULUS INTO EXANIMA (SELF-SUPPORTING FOR SINGLEPLAYER & UEMM)",
            "Installs opengl32.dll + mods\\rotulus\\ into your Exanima folder. Never touches winmm.dll (UEMM) or affects friends without Rotulus.",
        )
        inst_card.pack(fill="x", padx=20, pady=(16, 10))
        ib = inst_card._body  # type: ignore[attr-defined]

        self._game_dir_var = tk.StringVar(value=self.hub_state.manual_steam_game_dir)
        row_dir = tk.Frame(ib, bg=BG_CARD)
        row_dir.pack(fill="x", pady=(2, 8))
        tk.Label(row_dir, text="Exanima Folder:", bg=BG_CARD, fg=TEXT_SECONDARY, font=("Segoe UI", 9)).pack(
            side="left", padx=(0, 8)
        )
        tk.Entry(
            row_dir,
            textvariable=self._game_dir_var,
            bg=BG_INPUT,
            fg=TEXT_PRIMARY,
            insertbackground=TEXT_PRIMARY,
            relief="flat",
            highlightbackground=BORDER,
            highlightthickness=1,
            font=("Segoe UI", 9),
        ).pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))
        _make_button(row_dir, "Auto-Detect", self._auto_detect_game).pack(side="left", padx=(0, 6))
        _make_button(row_dir, "Browse...", self._browse_game_dir).pack(side="left", padx=(0, 6))
        _make_button(row_dir, "Open Folder", lambda: self._open_folder(self._game_dir_var.get())).pack(side="left")

        row_status = tk.Frame(ib, bg=BG_CARD)
        row_status.pack(fill="x")
        self._install_status_label = tk.Label(
            row_status,
            text="Checking game folder...",
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        )
        self._install_status_label.pack(side="left", fill="x", expand=True)

        self._install_btn = _make_button(
            row_status,
            text="Install Rotulus Mod",
            command=self._on_install_clicked,
            bg=STEAM_GREEN,
            hover_bg=STEAM_GREEN_HOVER,
            padx=18,
            pady=8,
        )
        self._install_btn.pack(side="right", padx=(8, 0))

        self._uninstall_btn = _make_button(
            row_status,
            text="Uninstall Mod",
            command=self._on_uninstall_clicked,
            bg=DANGER_RED,
            hover_bg=DANGER_RED_HOVER,
            padx=14,
            pady=8,
        )
        self._uninstall_btn.pack(side="right")

        # Row 2: Play Singleplayer & Play Multiplayer side by side
        play_row = tk.Frame(page, bg=BG_NAVY)
        play_row.pack(fill="x", padx=20, pady=(0, 10))
        play_row.columnconfigure(0, weight=1, uniform="playrow")
        play_row.columnconfigure(1, weight=1, uniform="playrow")

        sp_card = self._make_card(play_row, "2A. EXANIMA — SINGLEPLAYER", "Launches through Steam (supports Steam Controller system).")
        sp_card.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        spb = sp_card._body  # type: ignore[attr-defined]

        self._sp_via_steam_var = tk.BooleanVar(value=self.hub_state.launch_singleplayer_via_steam)
        tk.Checkbutton(
            spb,
            text="Launch via Steam (Recommended for Steam Input)",
            variable=self._sp_via_steam_var,
            command=self._save_hub_prefs,
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            selectcolor=BG_INPUT,
            activebackground=BG_CARD,
            activeforeground=TEXT_PRIMARY,
            font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(0, 10))

        _make_button(
            spb,
            text="▶  PLAY SINGLEPLAYER",
            command=self._launch_singleplayer,
            bg=STEAM_GREEN,
            hover_bg=STEAM_GREEN_HOVER,
            font=("Segoe UI", 11, "bold"),
            padx=20,
            pady=10,
        ).pack(anchor="w")

        mp_card = self._make_card(
            play_row,
            "2B. EXANIMA — MULTIPLAYER (UEMM)",
            "Launches Exanima Co-op.exe. Compatible with friends who don't have Rotulus.",
        )
        mp_card.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        mpb = mp_card._body  # type: ignore[attr-defined]

        self._mod_dir_var = tk.StringVar(value=self.hub_state.manual_mod_dir)
        mp_dir_row = tk.Frame(mpb, bg=BG_CARD)
        mp_dir_row.pack(fill="x", pady=(0, 10))
        tk.Entry(
            mp_dir_row,
            textvariable=self._mod_dir_var,
            bg=BG_INPUT,
            fg=TEXT_PRIMARY,
            insertbackground=TEXT_PRIMARY,
            relief="flat",
            highlightbackground=BORDER,
            highlightthickness=1,
            font=("Segoe UI", 9),
        ).pack(side="left", fill="x", expand=True, ipady=4, padx=(0, 6))
        _make_button(mp_dir_row, "Find", self._auto_detect_mod, padx=10, pady=4).pack(side="left", padx=(0, 4))
        _make_button(mp_dir_row, "Browse...", self._browse_mod_dir, padx=10, pady=4).pack(side="left")

        _make_button(
            mpb,
            text="▶  PLAY MULTIPLAYER (UEMM)",
            command=self._launch_multiplayer,
            bg=ACCENT_BLUE,
            hover_bg=ACCENT_BLUE_HOVER,
            font=("Segoe UI", 11, "bold"),
            padx=20,
            pady=10,
        ).pack(anchor="w")

        # Card 3: Steam Controller System & Zero-UI In-Game Toggle
        steam_card = self._make_card(
            page,
            "3. STEAM CONTROLLER SYSTEM & ZERO-UI TOGGLE",
            "Works automatically inside Exanima via Steam Input (Gamepad template) or built-in SDL2/WinMM. Press F8 or Back + Start anytime in-game to pause/resume Rotulus.",
        )
        steam_card.pack(fill="both", expand=True, padx=20, pady=(0, 14))
        stb = steam_card._body  # type: ignore[attr-defined]

        btn_row = tk.Frame(stb, bg=BG_CARD)
        btn_row.pack(fill="x", pady=(2, 10))
        _make_button(
            btn_row,
            text="Open Steam Controller Config (Exanima)",
            command=lambda: self._open_steam_link(STEAM_CONTROLLER_CONFIG_URI, "Exanima Steam Controller Config"),
            bg=ACCENT_BLUE,
            hover_bg=ACCENT_BLUE_HOVER,
        ).pack(side="left", padx=(0, 8))
        _make_button(
            btn_row,
            text="Steam Global Controller Settings",
            command=lambda: self._open_steam_link(STEAM_GLOBAL_CONTROLLER_SETTINGS_URI, "Steam Controller Settings"),
        ).pack(side="left", padx=(0, 8))
        _make_button(
            btn_row,
            text="Exanima Steam Properties",
            command=lambda: self._open_steam_link(STEAM_EXANIMA_PROPERTIES_URI, "Exanima Steam Properties"),
        ).pack(side="left", padx=(0, 8))
        _make_button(btn_row, "Edit Bindings & Deadzones", lambda: self._select_tab("controller")).pack(side="right")

        tips = (
            "• Steam Controller Tip: Enable Steam Input for Exanima with a standard Gamepad template to use ANY Xbox, DualSense, Switch, or Steam Deck layout.\n"
            "• Instant Toggle (No UI needed): Press F8 or Back + Start together in-game (rising tone = ON, falling tone = PAUSED)."
        )
        tk.Label(stb, text=tips, bg=BG_CARD_ALT, fg=TEXT_SECONDARY, font=("Segoe UI", 9), justify="left", padx=12, pady=8).pack(
            fill="x"
        )

        return page

    # ------------------------------------------------------------------
    # Tab 2: CONTROLLER SETTINGS (rotulus.ini)
    # ------------------------------------------------------------------
    def _build_controller_tab(self, parent: tk.Misc) -> tk.Frame:
        page = tk.Frame(parent, bg=BG_NAVY)

        bottom = tk.Frame(page, bg=BG_DARK, height=56)
        bottom.pack(side="bottom", fill="x")
        bottom.pack_propagate(False)
        tk.Frame(page, bg=BORDER, height=1).pack(side="bottom", fill="x")

        _make_button(
            bottom,
            text="Save & Hot-Reload rotulus.ini",
            command=self._save_controller_settings,
            bg=STEAM_GREEN,
            hover_bg=STEAM_GREEN_HOVER,
        ).pack(side="left", padx=(20, 8), pady=10)
        _make_button(
            bottom,
            text="Reset Defaults",
            command=self._reset_controller_defaults,
            bg=DANGER_RED,
            hover_bg=DANGER_RED_HOVER,
        ).pack(side="left", padx=4, pady=10)
        _make_button(
            bottom,
            text="Open Steam Controller Settings",
            command=lambda: self._open_steam_link(STEAM_CONTROLLER_CONFIG_URI, "Exanima Steam Controller Config"),
            bg=ACCENT_BLUE,
            hover_bg=ACCENT_BLUE_HOVER,
        ).pack(side="right", padx=(4, 20), pady=10)
        _make_button(bottom, text="Edit Raw rotulus.ini", command=self._open_raw_ini).pack(side="right", padx=4, pady=10)

        canvas = tk.Canvas(page, bg=BG_NAVY, highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(page, orient="vertical", command=canvas.yview, style="Steam.Vertical.TScrollbar")
        inner = tk.Frame(canvas, bg=BG_NAVY)
        win_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win_id, width=e.width))
        canvas.bind("<Enter>", lambda _e: canvas.bind_all("<MouseWheel>", lambda ev: canvas.yview_scroll(int(-1 * (ev.delta / 120)), "units")))
        canvas.bind("<Leave>", lambda _e: canvas.unbind_all("<MouseWheel>"))
        sb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        self._vars: dict[str, tk.Variable] = {}

        # Card 1: General & Toggle
        g_card = self._make_card(inner, "GENERAL, BACKEND & ZERO-UI TOGGLE")
        g_card.pack(fill="x", padx=20, pady=(16, 10))
        gb = g_card._body  # type: ignore[attr-defined]
        self._add_combo(gb, 0, 0, "Backend", "backend", BACKEND_LABELS, width=32)
        self._add_combo(gb, 0, 1, "Controller Slot", "controller_index", ("0", "1", "2", "3"))
        self._add_entry(gb, 1, 0, "Poll Rate (Hz)", "poll_hz")
        self._add_entry(gb, 1, 1, "Auto-Connect Rest (ms)", "auto_connect_rest_ms")
        self._add_combo(gb, 2, 0, "Toggle Key", "toggle_key", ("F8", "F9", "F10", "F11", "F12", "NONE"), readonly=False)
        self._add_check(gb, 2, 1, "Start Enabled on Game Launch", "enabled")
        self._add_check(gb, 3, 0, "Enable Back + Start Toggle Chord", "toggle_chord_back_start")
        self._add_check(gb, 3, 1, "Play Audio Tone on Toggle", "toggle_beep")
        self._add_check(gb, 4, 0, "Short Rumble on Resume", "toggle_rumble")

        # Card 2: Anvil Movement & Cursor
        mc_card = self._make_card(inner, "ANVIL MOVEMENT & RIGHT-STICK CURSOR")
        mc_card.pack(fill="x", padx=20, pady=10)
        mcb = mc_card._body  # type: ignore[attr-defined]
        self._add_entry(mcb, 0, 0, "Left Deadzone (%)", "left_deadzone_pct")
        self._add_entry(mcb, 0, 1, "Move Threshold (%)", "move_threshold_pct")
        self._add_entry(mcb, 1, 0, "8-Way Hysteresis (deg)", "sector_hysteresis_deg")
        self._add_entry(mcb, 1, 1, "Trigger Threshold (%)", "trigger_threshold_pct")
        self._add_entry(mcb, 2, 0, "Right Deadzone (%)", "right_deadzone_pct")
        self._add_entry(mcb, 2, 1, "Cursor Speed (px/s)", "cursor_speed")
        self._add_entry(mcb, 3, 0, "Cursor Curve (0.5-4.0)", "cursor_curve")
        self._add_entry(mcb, 3, 1, "Cursor Smoothing (ms)", "cursor_smoothing_ms")
        self._add_check(mcb, 4, 0, "Invert Right-Stick Y", "invert_y")
        self._add_check(mcb, 4, 1, "Clamp Cursor Inside Game Window", "clamp_to_client")

        # Card 3: 20 Anvil Bindings
        b_card = self._make_card(inner, "20 ACTION BINDINGS & MODES (HOLD / PULSE / TOGGLE)")
        b_card.pack(fill="x", padx=20, pady=(10, 20))
        bb = b_card._body  # type: ignore[attr-defined]
        for idx, (act_name, act_label, _def_k, _def_m) in enumerate(ACTION_SPECS):
            tk.Label(bb, text=act_label, bg=BG_CARD, fg=TEXT_SECONDARY, font=("Segoe UI", 9), anchor="w").grid(
                row=idx, column=0, sticky="w", padx=(4, 12), pady=3
            )
            kvar = tk.StringVar()
            self._vars[f"bind.{act_name}"] = kvar
            ttk.Combobox(
                bb, textvariable=kvar, values=list(KEY_CHOICES), state="normal", style="Steam.TCombobox", width=16
            ).grid(row=idx, column=1, sticky="w", padx=(0, 12), pady=3)

            mvar = tk.StringVar()
            self._vars[f"mode.{act_name}"] = mvar
            ttk.Combobox(
                bb, textvariable=mvar, values=list(MODE_LABELS), state="readonly", style="Steam.TCombobox", width=12
            ).grid(row=idx, column=2, sticky="w", pady=3)

        return page

    def _add_entry(self, parent: tk.Misc, row: int, col_pair: int, label: str, key: str) -> None:
        var = tk.StringVar()
        self._vars[key] = var
        c = col_pair * 2
        tk.Label(parent, text=label, bg=BG_CARD, fg=TEXT_SECONDARY, font=("Segoe UI", 9), anchor="w").grid(
            row=row, column=c, sticky="w", padx=(4, 8), pady=4
        )
        tk.Entry(
            parent,
            textvariable=var,
            bg=BG_INPUT,
            fg=TEXT_PRIMARY,
            insertbackground=TEXT_PRIMARY,
            relief="flat",
            highlightbackground=BORDER,
            highlightthickness=1,
            width=18,
            font=("Segoe UI", 9),
        ).grid(row=row, column=c + 1, sticky="w", padx=(0, 18), pady=4)

    def _add_combo(
        self,
        parent: tk.Misc,
        row: int,
        col_pair: int,
        label: str,
        key: str,
        values: tuple[str, ...],
        readonly: bool = True,
        width: int = 18,
    ) -> None:
        var = tk.StringVar()
        self._vars[key] = var
        c = col_pair * 2
        tk.Label(parent, text=label, bg=BG_CARD, fg=TEXT_SECONDARY, font=("Segoe UI", 9), anchor="w").grid(
            row=row, column=c, sticky="w", padx=(4, 8), pady=4
        )
        ttk.Combobox(
            parent,
            textvariable=var,
            values=list(values),
            state="readonly" if readonly else "normal",
            style="Steam.TCombobox",
            width=width,
        ).grid(row=row, column=c + 1, sticky="w", padx=(0, 18), pady=4)

    def _add_check(self, parent: tk.Misc, row: int, col_pair: int, label: str, key: str) -> None:
        var = tk.BooleanVar()
        self._vars[key] = var
        c = col_pair * 2
        tk.Checkbutton(
            parent,
            text=label,
            variable=var,
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            selectcolor=BG_INPUT,
            activebackground=BG_CARD,
            activeforeground=TEXT_PRIMARY,
            font=("Segoe UI", 9),
        ).grid(row=row, column=c, columnspan=2, sticky="w", padx=4, pady=3)

    # ------------------------------------------------------------------
    # Tab 3: UPDATES & LOGS
    # ------------------------------------------------------------------
    def _build_updates_tab(self, parent: tk.Misc) -> tk.Frame:
        page = tk.Frame(parent, bg=BG_NAVY)

        ucard = self._make_card(
            page,
            "ROTULUS GITHUB AUTO-UPDATER",
            "Updates Manager & native DLLs from AdamLeger0/Rotulus while preserving rotulus.ini.",
        )
        ucard.pack(fill="x", padx=20, pady=(16, 12))
        ub = ucard._body  # type: ignore[attr-defined]

        self._upd_label = tk.Label(
            ub,
            text=self._format_install_line(),
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            font=("Segoe UI", 9),
            anchor="w",
            justify="left",
            wraplength=920,
        )
        self._upd_label.pack(fill="x", pady=(0, 10))

        brow = tk.Frame(ub, bg=BG_CARD)
        brow.pack(fill="x")
        self._check_upd_btn = _make_button(
            brow,
            text="Check for Updates",
            command=lambda: self._check_updates_async(silent_errors=False),
            bg=ACCENT_BLUE,
            hover_bg=ACCENT_BLUE_HOVER,
        )
        self._check_upd_btn.pack(side="left", padx=(0, 8))
        self._apply_upd_btn = _make_button(
            brow,
            text="Download & Install Update",
            command=self._apply_update_async,
            bg=STEAM_GREEN,
            hover_bg=STEAM_GREEN_HOVER,
        )
        self._apply_upd_btn.pack(side="left", padx=(0, 8))
        self._apply_upd_btn.configure(state="disabled")
        _make_button(brow, text="Open GitHub", command=lambda: webbrowser.open(GITHUB_REPO_URL)).pack(side="left")

        self._auto_upd_var = tk.BooleanVar(value=self.hub_state.auto_check_updates)
        tk.Checkbutton(
            brow,
            text="Check automatically on startup",
            variable=self._auto_upd_var,
            command=self._save_hub_prefs,
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            selectcolor=BG_INPUT,
            activebackground=BG_CARD,
            activeforeground=TEXT_PRIMARY,
            font=("Segoe UI", 9),
        ).pack(side="right")

        lcard = self._make_card(page, "IN-GAME LOG (rotulus.log)")
        lcard.pack(fill="both", expand=True, padx=20, pady=(0, 16))
        lb = lcard._body  # type: ignore[attr-defined]

        lbtns = tk.Frame(lb, bg=BG_CARD)
        lbtns.pack(fill="x", pady=(0, 8))
        _make_button(lbtns, "Refresh Log", self._refresh_log_viewer).pack(side="left", padx=(0, 8))
        _make_button(lbtns, "Open Logs Folder", lambda: self._open_folder(str(resolve_log_path(self.config_path).parent))).pack(
            side="left"
        )

        tf = tk.Frame(lb, bg=BG_INPUT, highlightbackground=BORDER, highlightthickness=1)
        tf.pack(fill="both", expand=True)
        self._log_text = tk.Text(tf, bg=BG_INPUT, fg=TEXT_PRIMARY, relief="flat", font=("Consolas", 9), wrap="none")
        lscroll = ttk.Scrollbar(tf, orient="vertical", command=self._log_text.yview, style="Steam.Vertical.TScrollbar")
        self._log_text.configure(yscrollcommand=lscroll.set, state="disabled")
        lscroll.pack(side="right", fill="y")
        self._log_text.pack(side="left", fill="both", expand=True, padx=6, pady=6)

        return page

    # ------------------------------------------------------------------
    # Actions & Refresh
    # ------------------------------------------------------------------
    def _auto_discover_paths_initial(self) -> None:
        if not self._game_dir_var.get().strip():
            found = find_steam_exanima_dir()
            if found is not None:
                self._game_dir_var.set(str(found))
                self.hub_state.manual_steam_game_dir = str(found)
        steam_p = Path(self._game_dir_var.get().strip()) if self._game_dir_var.get().strip() else None
        if not self._mod_dir_var.get().strip():
            found_mod = find_uemm_mod_dir(steam_game_dir=steam_p)
            if found_mod is not None:
                self._mod_dir_var.set(str(found_mod))
                self.hub_state.manual_mod_dir = str(found_mod)

    def _refresh_all_views(self) -> None:
        self._refresh_install_status()
        self._populate_controller_fields()

    def _refresh_install_status(self) -> None:
        raw = self._game_dir_var.get().strip()
        if not raw or not (Path(raw) / "Exanima.exe").is_file():
            self._install_status_label.configure(
                text="Exanima.exe not found — click Auto-Detect or Browse to select your Steam Exanima folder.",
                fg=WARN_AMBER,
            )
            self._mod_pill.configure(text="○ GAME NOT FOUND", bg=BG_CARD_ALT, fg=TEXT_SECONDARY)
            self._install_btn.configure(state="normal", text="Install Rotulus Mod")
            self._uninstall_btn.configure(state="disabled")
            return

        st: GameInstallStatus = inspect_game_install(Path(raw))
        uemm_txt = "UEMM Detected (winmm.dll preserved)" if (st.uemm_winmm_present or st.uemm_coop_present) else "Vanilla Exanima"
        if st.foreign_opengl32_present:
            self._install_status_label.configure(
                text=f"Foreign opengl32.dll detected (e.g. ReShade). Remove it before installing Rotulus. • {uemm_txt}",
                fg=WARN_AMBER,
            )
            self._mod_pill.configure(text="⚠ FOREIGN OPENGL32", bg=DANGER_RED, fg=TEXT_PRIMARY)
            self._install_btn.configure(state="disabled")
            self._uninstall_btn.configure(state="disabled")
        elif st.rotulus_installed:
            sdl_txt = " + SDL2" if st.sdl2_present else ""
            self._install_status_label.configure(
                text=f"✓ Rotulus Installed (opengl32.dll + rotulus_controller.dll{sdl_txt}) • {uemm_txt}",
                fg=STEAM_GREEN_HOVER,
            )
            self._mod_pill.configure(text="● MOD INSTALLED", bg=STEAM_GREEN, fg=TEXT_PRIMARY)
            self._install_btn.configure(state="normal", text="Reinstall / Repair Mod")
            self._uninstall_btn.configure(state="normal")
        else:
            self._install_status_label.configure(
                text=f"Ready to install Rotulus • {uemm_txt}",
                fg=TEXT_SECONDARY,
            )
            self._mod_pill.configure(text="○ MOD NOT INSTALLED", bg=BG_CARD_ALT, fg=TEXT_SECONDARY)
            self._install_btn.configure(state="normal", text="Install Rotulus Mod")
            self._uninstall_btn.configure(state="disabled")

    def _populate_controller_fields(self) -> None:
        self._vars["backend"].set(BACKEND_LABELS[self.cfg.backend])
        self._vars["controller_index"].set(str(self.cfg.controller_index))
        self._vars["poll_hz"].set(str(self.cfg.poll_hz))
        self._vars["auto_connect_rest_ms"].set(str(self.cfg.auto_connect_rest_ms))
        self._vars["toggle_key"].set(self.cfg.toggle_key)
        self._vars["enabled"].set(self.cfg.enabled)
        self._vars["toggle_chord_back_start"].set(self.cfg.toggle_chord_back_start)
        self._vars["toggle_beep"].set(self.cfg.toggle_beep)
        self._vars["toggle_rumble"].set(self.cfg.toggle_rumble)

        self._vars["left_deadzone_pct"].set(str(self.cfg.left_deadzone_pct))
        self._vars["move_threshold_pct"].set(str(self.cfg.move_threshold_pct))
        self._vars["sector_hysteresis_deg"].set(str(self.cfg.sector_hysteresis_deg))
        self._vars["trigger_threshold_pct"].set(str(self.cfg.trigger_threshold_pct))

        self._vars["right_deadzone_pct"].set(str(self.cfg.right_deadzone_pct))
        self._vars["cursor_speed"].set(str(self.cfg.cursor_speed))
        self._vars["cursor_curve"].set(str(self.cfg.cursor_curve))
        self._vars["cursor_smoothing_ms"].set(str(self.cfg.cursor_smoothing_ms))
        self._vars["invert_y"].set(self.cfg.invert_y)
        self._vars["clamp_to_client"].set(self.cfg.clamp_to_client)

        for act_name, _lbl, def_k, def_m in ACTION_SPECS:
            self._vars[f"bind.{act_name}"].set(self.cfg.bindings.get(act_name, def_k))
            m = self.cfg.modes.get(act_name, def_m)
            self._vars[f"mode.{act_name}"].set(MODE_LABELS[m])

    def _save_hub_prefs(self) -> None:
        self.hub_state.manual_steam_game_dir = self._game_dir_var.get().strip()
        self.hub_state.manual_mod_dir = self._mod_dir_var.get().strip()
        self.hub_state.launch_singleplayer_via_steam = bool(self._sp_via_steam_var.get())
        self.hub_state.auto_check_updates = bool(self._auto_upd_var.get())
        try:
            save_hub_state(self.hub_state, self.hub_state_path)
        except Exception as exc:
            self._status_var.set(f"Could not save hub.json: {exc}")

    def _auto_detect_game(self) -> None:
        found = find_steam_exanima_dir()
        if found is None:
            messagebox.showinfo("Auto-Detect", "Could not locate Exanima in Steam libraries. Click Browse...", parent=self.root)
            return
        self._game_dir_var.set(str(found))
        self._save_hub_prefs()
        self._refresh_install_status()

    def _browse_game_dir(self) -> None:
        chosen = filedialog.askdirectory(title="Select Exanima Folder (containing Exanima.exe)", parent=self.root)
        if chosen:
            self._game_dir_var.set(chosen)
            self._save_hub_prefs()
            self._refresh_install_status()

    def _auto_detect_mod(self) -> None:
        raw = self._game_dir_var.get().strip()
        found = find_uemm_mod_dir(steam_game_dir=Path(raw) if raw else None)
        if found is None:
            messagebox.showinfo("UEMM Auto-Detect", "Could not find Exanima Co-op.exe. Click Browse...", parent=self.root)
            return
        self._mod_dir_var.set(str(found))
        self._save_hub_prefs()

    def _browse_mod_dir(self) -> None:
        chosen = filedialog.askdirectory(title="Select UnofficialExanimaMPMod Folder (Exanima Co-op.exe)", parent=self.root)
        if chosen:
            self._mod_dir_var.set(chosen)
            self._save_hub_prefs()

    def _on_install_clicked(self) -> None:
        raw = self._game_dir_var.get().strip()
        if not raw:
            self._browse_game_dir()
            raw = self._game_dir_var.get().strip()
        if not raw:
            return
        try:
            install_mod(Path(raw))
            self._save_hub_prefs()
            self._refresh_install_status()
            self._status_var.set(f"Installed Rotulus into {raw}.")
        except Exception as exc:
            messagebox.showerror("Install Failed", str(exc), parent=self.root)

    def _on_uninstall_clicked(self) -> None:
        raw = self._game_dir_var.get().strip()
        if not raw:
            return
        try:
            uninstall_mod(Path(raw))
            self._refresh_install_status()
            self._status_var.set(f"Uninstalled Rotulus from {raw} (UEMM & configs preserved).")
        except Exception as exc:
            messagebox.showerror("Uninstall Failed", str(exc), parent=self.root)

    def _ensure_installed_before_play(self) -> bool:
        raw = self._game_dir_var.get().strip()
        if not raw or not (Path(raw) / "Exanima.exe").is_file():
            return True
        st = inspect_game_install(Path(raw))
        if not st.rotulus_installed and not st.foreign_opengl32_present:
            if messagebox.askyesno(
                "Install Rotulus First?",
                "Rotulus is not installed in your Exanima folder yet.\n\nInstall it now before launching?",
                parent=self.root,
            ):
                self._on_install_clicked()
        return True

    def _launch_singleplayer(self) -> None:
        self._ensure_installed_before_play()
        via_steam = bool(self._sp_via_steam_var.get())
        raw = self._game_dir_var.get().strip()
        game_dir = Path(raw) if raw else None
        try:
            launch_steam_exanima(manual_game_dir=game_dir, direct_exe=not via_steam)
            self._status_var.set("Launched Singleplayer Exanima.")
        except Exception as exc:
            messagebox.showerror("Launch Failed", str(exc), parent=self.root)

    def _launch_multiplayer(self) -> None:
        self._ensure_installed_before_play()
        mod_str = self._mod_dir_var.get().strip()
        if not mod_str:
            self._browse_mod_dir()
            mod_str = self._mod_dir_var.get().strip()
        if not mod_str:
            return
        try:
            launch_coop_launcher(Path(mod_str))
            self._save_hub_prefs()
            self._status_var.set(f"Launched Exanima Co-op.exe from {mod_str}.")
        except Exception as exc:
            messagebox.showerror("Co-op Launch Failed", str(exc), parent=self.root)

    def _open_steam_link(self, uri: str, label: str) -> None:
        try:
            open_steam_uri(uri)
            self._status_var.set(f"Opened {label} in Steam.")
        except Exception as exc:
            messagebox.showerror("Steam Error", f"Could not open {label}:\n{exc}", parent=self.root)

    def _open_folder(self, path_str: str) -> None:
        if path_str and Path(path_str).exists() and sys.platform == "win32":
            os.startfile(path_str)  # type: ignore[attr-defined]

    def _save_controller_settings(self) -> None:
        try:
            updated = copy.deepcopy(self.cfg)
            updated.backend = int(str(self._vars["backend"].get()).split(":", 1)[0])
            updated.controller_index = int(str(self._vars["controller_index"].get()))
            updated.poll_hz = int(str(self._vars["poll_hz"].get()))
            updated.auto_connect_rest_ms = int(str(self._vars["auto_connect_rest_ms"].get()))
            updated.toggle_key = str(self._vars["toggle_key"].get())
            updated.enabled = bool(self._vars["enabled"].get())
            updated.toggle_chord_back_start = bool(self._vars["toggle_chord_back_start"].get())
            updated.toggle_beep = bool(self._vars["toggle_beep"].get())
            updated.toggle_rumble = bool(self._vars["toggle_rumble"].get())

            updated.left_deadzone_pct = float(str(self._vars["left_deadzone_pct"].get()))
            updated.move_threshold_pct = float(str(self._vars["move_threshold_pct"].get()))
            updated.sector_hysteresis_deg = float(str(self._vars["sector_hysteresis_deg"].get()))
            updated.trigger_threshold_pct = float(str(self._vars["trigger_threshold_pct"].get()))

            updated.right_deadzone_pct = float(str(self._vars["right_deadzone_pct"].get()))
            updated.cursor_speed = float(str(self._vars["cursor_speed"].get()))
            updated.cursor_curve = float(str(self._vars["cursor_curve"].get()))
            updated.cursor_smoothing_ms = float(str(self._vars["cursor_smoothing_ms"].get()))
            updated.invert_y = bool(self._vars["invert_y"].get())
            updated.clamp_to_client = bool(self._vars["clamp_to_client"].get())

            for act_name, _lbl, _dk, _dm in ACTION_SPECS:
                updated.bindings[act_name] = str(self._vars[f"bind.{act_name}"].get())
                updated.modes[act_name] = int(str(self._vars[f"mode.{act_name}"].get()).split(":", 1)[0])

            save_ini_config(updated, self.config_path)
            self.cfg = load_ini_config(self.config_path)
            self._populate_controller_fields()
            self._status_var.set("Saved rotulus.ini (hot-reloads automatically if Exanima is running).")
        except Exception as exc:
            messagebox.showerror("Invalid Controller Settings", str(exc), parent=self.root)

    def _reset_controller_defaults(self) -> None:
        if not messagebox.askyesno("Reset Defaults", "Reset all controller settings & bindings to defaults?", parent=self.root):
            return
        fresh = IniConfig()
        save_ini_config(fresh, self.config_path)
        self.cfg = fresh
        self._populate_controller_fields()
        self._status_var.set("Reset rotulus.ini to defaults.")

    def _open_raw_ini(self) -> None:
        ensure_default_ini_config(self.config_path)
        if sys.platform == "win32":
            subprocess.Popen(["notepad.exe", str(self.config_path)])

    # ------------------------------------------------------------------
    # Updates, Hardware Polling & Logs
    # ------------------------------------------------------------------
    def _format_install_line(self) -> str:
        root = detect_install_root()
        meta = read_installed_metadata(root)
        c = meta.get("commit", "")
        ctxt = f" (commit {c})" if c else ""
        mode = f"Windows Installer ({root})" if root else "Source / dev checkout"
        return f"Current: v{__version__}{ctxt} • {mode}"

    def _check_updates_async(self, silent_errors: bool = False) -> None:
        self._check_upd_btn.configure(state="disabled")
        self._status_var.set("Checking GitHub for updates...")

        def _worker() -> None:
            try:
                info = check_for_updates()
                self._ui_queue.put(("upd_checked", (info, None, silent_errors)))
            except Exception as exc:
                self._ui_queue.put(("upd_checked", (None, str(exc), silent_errors)))

        threading.Thread(target=_worker, name="rotulus-upd-check", daemon=True).start()

    def _apply_update_async(self) -> None:
        info = self._latest_update
        if info is None or detect_install_root() is None:
            return
        self._apply_upd_btn.configure(state="disabled")
        self._check_upd_btn.configure(state="disabled")
        self._status_var.set("Downloading and installing Rotulus update...")

        def _worker() -> None:
            try:
                root = apply_update(info)
                game_raw = self._game_dir_var.get().strip()
                if game_raw and (Path(game_raw) / "Exanima.exe").is_file():
                    st = inspect_game_install(Path(game_raw))
                    if st.rotulus_installed:
                        install_mod(Path(game_raw), source_game_files=root / "game-files")
                self._ui_queue.put(("upd_applied", (str(root), None)))
            except Exception as exc:
                self._ui_queue.put(("upd_applied", (None, str(exc))))

        threading.Thread(target=_worker, name="rotulus-upd-apply", daemon=True).start()

    def _refresh_log_viewer(self) -> None:
        log_file = resolve_log_path(self.config_path)
        content = (
            f"No log file yet at {log_file}.\nLaunch Exanima after installing Rotulus to see in-game logs."
            if not log_file.is_file()
            else "\n".join(log_file.read_text(encoding="utf-8", errors="replace").splitlines()[-150:])
        )
        self._log_text.configure(state="normal")
        self._log_text.delete("1.0", "end")
        self._log_text.insert("1.0", content)
        self._log_text.configure(state="disabled")

    def _poll_pad_loop(self) -> None:
        if self._closed:
            return
        bmode = self.cfg.backend
        cidx = self.cfg.controller_index

        def _worker() -> None:
            ok, label = probe_native_controller(bmode, cidx)
            self._ui_queue.put(("pad", (ok, label)))

        threading.Thread(target=_worker, name="rotulus-pad-probe", daemon=True).start()
        self.root.after(2500, self._poll_pad_loop)

    def _drain_ui_queue(self) -> None:
        if self._closed:
            return
        try:
            while True:
                kind, payload = self._ui_queue.get_nowait()
                if kind == "pad":
                    ok, label = payload
                    if ok:
                        drv = label.split(":", 1)[0].upper()
                        self._pad_pill.configure(text=f"● PAD READY ({drv})", bg=STEAM_GREEN, fg=TEXT_PRIMARY)
                    else:
                        self._pad_pill.configure(text="○ NO CONTROLLER", bg=BG_CARD_ALT, fg=TEXT_SECONDARY)
                elif kind == "upd_checked":
                    info, err, silent = payload
                    self._check_upd_btn.configure(state="normal")
                    if err is not None:
                        if not silent:
                            self._upd_label.configure(text=f"{self._format_install_line()}\nCheck failed: {err}", fg=WARN_AMBER)
                            self._status_var.set("Update check failed.")
                    elif info is not None:
                        self._latest_update = info
                        if info.update_available:
                            self._update_pill.pack(side="right", padx=(6, 0))
                            if detect_install_root() is not None:
                                self._apply_upd_btn.configure(state="normal")
                            self._upd_label.configure(
                                text=f"Update available! (v{info.latest_version} {info.latest_commit})\n{info.summary}",
                                fg=ACCENT_BLUE_HOVER,
                            )
                            self._status_var.set("A Rotulus update is available.")
                        else:
                            if detect_install_root() is not None:
                                self._apply_upd_btn.configure(state="normal")
                            self._upd_label.configure(
                                text=f"{self._format_install_line()}\nUp to date — {info.summary}",
                                fg=STEAM_GREEN_HOVER,
                            )
                            if not silent:
                                self._status_var.set("Rotulus is up to date.")
                elif kind == "upd_applied":
                    root_str, err = payload
                    self._check_upd_btn.configure(state="normal")
                    if err is not None:
                        self._apply_upd_btn.configure(state="normal")
                        messagebox.showerror("Update Failed", str(err), parent=self.root)
                    else:
                        self._update_pill.pack_forget()
                        self._refresh_install_status()
                        self._upd_label.configure(
                            text=f"Updated cleanly in {root_str}. Restart Rotulus Manager to reload.", fg=STEAM_GREEN_HOVER
                        )
                        if messagebox.askyesno("Update Complete", "Restart Rotulus Manager now?", parent=self.root):
                            cli = Path(root_str) / "bin" / "rotulus_cli.py"
                            subprocess.Popen([sys.executable, str(cli), "gui"] if cli.is_file() else [sys.executable, "-m", "rotulus", "gui"])
                            self._on_close()
        except queue.Empty:
            pass
        self.root.after(120, self._drain_ui_queue)

    def _on_close(self) -> None:
        self._closed = True
        self.root.destroy()

    def run(self) -> int:
        self.root.mainloop()
        return 0


def main(_argv: list[str] | None = None) -> int:
    return RotulusManagerApp().run()


if __name__ == "__main__":
    raise SystemExit(main())
