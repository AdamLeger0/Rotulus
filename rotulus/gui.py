"""Steam-inspired Tkinter Hub GUI for Rotulus (Singleplayer + UEMM Co-op + Settings + Auto-Updater)."""

from __future__ import annotations

import copy
import ctypes
import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from dataclasses import asdict
from importlib import resources
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable

from rotulus import __version__
from rotulus.backends import create_backend
from rotulus.backends.win32_dispatch import Win32SendInputDispatcher
from rotulus.config import (
    ConfigValidationError,
    ControllerConfig,
    ensure_default_config,
    load_config,
    save_config,
)
from rotulus.dedup import DeduplicationGuard
from rotulus.focus import Win32WindowProbe
from rotulus.hub_state import HubState, load_hub_state, resolve_hub_state_path, save_hub_state
from rotulus.launcher_bridge import find_uemm_mod_dir, inspect_coop_mod_dir, launch_coop_launcher
from rotulus.paths import resolve_config_path, resolve_log_path
from rotulus.scheduler import RotulusEngine
from rotulus.single_instance import SingleInstanceGuard, is_another_instance_running
from rotulus.steam import (
    STEAM_CONTROLLER_CONFIG_URI,
    STEAM_EXANIMA_PROPERTIES_URI,
    STEAM_GLOBAL_CONTROLLER_SETTINGS_URI,
    build_steam_launch_option,
    disable_autostart,
    enable_autostart,
    find_steam_exanima_dir,
    inspect_steam_game_dir,
    is_autostart_enabled,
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

# Steam Client Palette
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
TEXT_MUTED = "#67707b"
WARN_AMBER = "#f59e0b"

BINDING_CHOICES = (
    "A",
    "B",
    "X",
    "Y",
    "LB",
    "RB",
    "LT",
    "RT",
    "BACK",
    "START",
    "LEFT_THUMB",
    "RIGHT_THUMB",
    "DPAD_UP",
    "DPAD_DOWN",
    "DPAD_LEFT",
    "DPAD_RIGHT",
    "BACK+START",
)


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
        candidate = resources.files("rotulus").joinpath("assets", filename)
        as_path = Path(str(candidate))
        if as_path.is_file():
            return as_path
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

    def _on_enter(_e: tk.Event[tk.Misc]) -> None:
        if str(btn["state"]) != "disabled":
            btn.configure(bg=hover_bg)

    def _on_leave(_e: tk.Event[tk.Misc]) -> None:
        btn.configure(bg=bg)

    btn.bind("<Enter>", _on_enter)
    btn.bind("<Leave>", _on_leave)
    return btn


class SidecarController:
    """Manages an in-process RotulusEngine background thread for the Hub GUI."""

    def __init__(self, on_state_change: Callable[[str, str], None] | None = None) -> None:
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop_event: threading.Event | None = None
        self._guard: SingleInstanceGuard | None = None
        self._on_state_change = on_state_change
        self.backend_name = ""
        self.last_error = ""

    @property
    def is_running_internal(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def start(self, cfg_path: Path, cfg: ControllerConfig) -> tuple[bool, str]:
        """Start the sidecar thread if no internal or external sidecar is active."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return True, f"Sidecar already active ({self.backend_name or cfg.backend.driver})."

            guard = SingleInstanceGuard()
            if not guard.acquire():
                return True, "External Rotulus sidecar already active."

            stop_event = threading.Event()
            self._guard = guard
            self._stop_event = stop_event
            self.last_error = ""

            def _worker() -> None:
                try:
                    backend = create_backend(cfg.backend)
                    self.backend_name = backend.name
                    dispatcher = Win32SendInputDispatcher(use_scancodes=cfg.combat.use_scancodes)
                    probe = Win32WindowProbe()
                    engine = RotulusEngine(cfg=cfg, backend=backend, dispatcher=dispatcher, probe=probe)
                    if self._on_state_change:
                        self._on_state_change("running", backend.name)
                    engine.run_forever(stop_event=stop_event)
                except Exception as exc:
                    self.last_error = str(exc)
                    if self._on_state_change:
                        self._on_state_change("error", str(exc))
                finally:
                    guard.release()
                    with self._lock:
                        self._guard = None
                        self._stop_event = None
                        self._thread = None
                    if self._on_state_change:
                        self._on_state_change("stopped", "")

            thread = threading.Thread(target=_worker, name="rotulus-hub-sidecar", daemon=True)
            self._thread = thread
            thread.start()
            return True, "Sidecar started."

    def stop(self, timeout_s: float = 1.5) -> None:
        with self._lock:
            stop_ev = self._stop_event
            thread = self._thread
        if stop_ev is not None:
            stop_ev.set()
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout_s)


class RotulusHubApp:
    """Steam-UX desktop hub for launching Exanima SP/MP, configuring controller, and updating."""

    def __init__(
        self,
        config_path: Path | None = None,
        hub_state_path: Path | None = None,
        auto_check_updates: bool | None = None,
        auto_start_sidecar: bool | None = None,
    ) -> None:
        _enable_dpi_awareness()
        self.root = tk.Tk()
        self.root.title(f"Rotulus — Exanima Controller & Co-op Hub (v{__version__})")
        self.root.geometry("1000x700")
        self.root.minsize(860, 600)
        self.root.configure(bg=BG_NAVY)

        self.config_path = config_path if config_path is not None else resolve_config_path()
        ensure_default_config(self.config_path, force=False)
        self.cfg: ControllerConfig = load_config(self.config_path)

        self.hub_state_path = (
            hub_state_path if hub_state_path is not None else resolve_hub_state_path(self.config_path)
        )
        self.hub_state: HubState = load_hub_state(self.hub_state_path)
        if auto_check_updates is not None:
            self.hub_state.auto_check_updates = auto_check_updates
        if auto_start_sidecar is not None:
            self.hub_state.auto_start_sidecar_on_launch = auto_start_sidecar

        self._ui_queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._images: list[tk.PhotoImage] = []
        self._latest_update: UpdateInfo | None = None
        self._closed = False
        self._sidecar = SidecarController(
            on_state_change=lambda st, detail: self._ui_queue.put(("sidecar_state", (st, detail)))
        )

        self._configure_icons()
        self._configure_ttk_styles()
        self._build_layout()
        self._auto_discover_paths_initial()
        self._refresh_all_views()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(120, self._drain_ui_queue)
        self.root.after(150, self._poll_hardware_status)

        if self.hub_state.auto_start_sidecar_on_launch:
            self.root.after(300, self._start_sidecar_quiet)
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
        # Top Navigation Bar
        topbar = tk.Frame(self.root, bg=BG_DARK, height=64)
        topbar.pack(fill="x", side="top")
        topbar.pack_propagate(False)

        brand_frame = tk.Frame(topbar, bg=BG_DARK)
        brand_frame.pack(side="left", padx=(16, 24), pady=8)

        emblem_path = _find_asset_path("rotulus_48.png")
        if emblem_path is not None:
            try:
                emblem = tk.PhotoImage(file=str(emblem_path))
                self._images.append(emblem)
                tk.Label(brand_frame, image=emblem, bg=BG_DARK).pack(side="left", padx=(0, 10))
            except Exception:
                pass

        title_col = tk.Frame(brand_frame, bg=BG_DARK)
        title_col.pack(side="left")
        tk.Label(
            title_col,
            text="ROTULUS",
            bg=BG_DARK,
            fg=TEXT_PRIMARY,
            font=("Segoe UI", 14, "bold"),
        ).pack(anchor="w")
        tk.Label(
            title_col,
            text=f"v{__version__} • EXANIMA HUB",
            bg=BG_DARK,
            fg=TEXT_SECONDARY,
            font=("Segoe UI", 8, "bold"),
        ).pack(anchor="w")

        # Navigation Tabs
        nav_frame = tk.Frame(topbar, bg=BG_DARK)
        nav_frame.pack(side="left", fill="y")

        self._tab_buttons: dict[str, tuple[tk.Button, tk.Frame]] = {}
        for tab_id, label in (
            ("play", "PLAY"),
            ("controller", "CONTROLLER"),
            ("paths", "PATHS & SETUP"),
            ("updates", "UPDATES & LOGS"),
        ):
            holder = tk.Frame(nav_frame, bg=BG_DARK)
            holder.pack(side="left", fill="y", padx=4)
            btn = tk.Button(
                holder,
                text=label,
                command=lambda tid=tab_id: self._select_tab(tid),
                bg=BG_DARK,
                fg=TEXT_SECONDARY,
                activebackground=BG_DARK,
                activeforeground=TEXT_PRIMARY,
                relief="flat",
                bd=0,
                cursor="hand2",
                font=("Segoe UI", 10, "bold"),
                padx=12,
            )
            btn.pack(side="top", fill="both", expand=True)
            underline = tk.Frame(holder, bg=BG_DARK, height=3)
            underline.pack(side="bottom", fill="x")
            self._tab_buttons[tab_id] = (btn, underline)

        # Status pills on right
        status_right = tk.Frame(topbar, bg=BG_DARK)
        status_right.pack(side="right", padx=16)

        self._update_pill = _make_button(
            status_right,
            text="↑ UPDATE",
            command=lambda: self._select_tab("updates"),
            bg=ACCENT_BLUE,
            hover_bg=ACCENT_BLUE_HOVER,
            font=("Segoe UI", 8, "bold"),
            padx=10,
            pady=4,
        )

        self._sidecar_pill = tk.Label(
            status_right,
            text="○ SIDECAR OFF",
            bg=BG_CARD_ALT,
            fg=TEXT_SECONDARY,
            font=("Segoe UI", 8, "bold"),
            padx=10,
            pady=5,
        )
        self._sidecar_pill.pack(side="right", padx=(6, 0))

        self._controller_pill = tk.Label(
            status_right,
            text="○ CHECKING PAD",
            bg=BG_CARD_ALT,
            fg=TEXT_SECONDARY,
            font=("Segoe UI", 8, "bold"),
            padx=10,
            pady=5,
        )
        self._controller_pill.pack(side="right", padx=(6, 0))

        tk.Frame(self.root, bg=BORDER, height=1).pack(fill="x", side="top")

        # Main tab container
        self._content = tk.Frame(self.root, bg=BG_NAVY)
        self._content.pack(fill="both", expand=True)

        # Bottom status bar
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
            "play": self._build_play_tab(self._content),
            "controller": self._build_controller_tab(self._content),
            "paths": self._build_paths_tab(self._content),
            "updates": self._build_updates_tab(self._content),
        }
        self._select_tab("play")

    def _select_tab(self, tab_id: str) -> None:
        for tid, frame in self._tabs.items():
            btn, underline = self._tab_buttons[tid]
            if tid == tab_id:
                frame.pack(fill="both", expand=True)
                btn.configure(fg=TEXT_PRIMARY)
                underline.configure(bg=ACCENT_BLUE)
            else:
                frame.pack_forget()
                btn.configure(fg=TEXT_SECONDARY)
                underline.configure(bg=BG_DARK)

        if tab_id == "updates":
            self._refresh_log_viewer()

    def _make_card(self, parent: tk.Misc, title: str, subtitle: str = "") -> tk.Frame:
        outer = tk.Frame(parent, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1)
        header = tk.Frame(outer, bg=BG_CARD)
        header.pack(fill="x", padx=16, pady=(14, 6))
        tk.Label(
            header,
            text=title,
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            font=("Segoe UI", 11, "bold"),
            anchor="w",
        ).pack(anchor="w")
        if subtitle:
            tk.Label(
                header,
                text=subtitle,
                bg=BG_CARD,
                fg=TEXT_SECONDARY,
                font=("Segoe UI", 9),
                anchor="w",
                wraplength=420,
                justify="left",
            ).pack(anchor="w", pady=(2, 0))
        body = tk.Frame(outer, bg=BG_CARD)
        body.pack(fill="both", expand=True, padx=16, pady=(4, 16))
        outer._body = body  # type: ignore[attr-defined]
        return outer

    # ------------------------------------------------------------------
    # Tab 1: PLAY
    # ------------------------------------------------------------------
    def _build_play_tab(self, parent: tk.Misc) -> tk.Frame:
        page = tk.Frame(parent, bg=BG_NAVY)

        cards_row = tk.Frame(page, bg=BG_NAVY)
        cards_row.pack(fill="x", padx=20, pady=(20, 12))
        cards_row.columnconfigure(0, weight=1, uniform="playcards")
        cards_row.columnconfigure(1, weight=1, uniform="playcards")

        # Singleplayer Card
        sp_card = self._make_card(
            cards_row,
            "EXANIMA — SINGLEPLAYER",
            "Plays your Steam or standalone copy with full controller support.",
        )
        sp_card.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        sp_body = sp_card._body  # type: ignore[attr-defined]

        self._sp_path_label = tk.Label(
            sp_body,
            text="Detecting Steam Exanima folder...",
            bg=BG_CARD,
            fg=TEXT_SECONDARY,
            font=("Segoe UI", 9),
            anchor="w",
            wraplength=410,
            justify="left",
        )
        self._sp_path_label.pack(fill="x", pady=(2, 8))

        self._sp_via_steam_var = tk.BooleanVar(value=self.hub_state.launch_singleplayer_via_steam)
        tk.Checkbutton(
            sp_body,
            text="Launch via Steam (Recommended)",
            variable=self._sp_via_steam_var,
            command=self._save_hub_prefs,
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            selectcolor=BG_INPUT,
            activebackground=BG_CARD,
            activeforeground=TEXT_PRIMARY,
            font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(0, 12))

        sp_btn_row = tk.Frame(sp_body, bg=BG_CARD)
        sp_btn_row.pack(fill="x")
        _make_button(
            sp_btn_row,
            text="▶  PLAY SINGLEPLAYER",
            command=self._launch_singleplayer,
            bg=STEAM_GREEN,
            hover_bg=STEAM_GREEN_HOVER,
            font=("Segoe UI", 11, "bold"),
            padx=18,
            pady=10,
        ).pack(side="left")
        _make_button(
            sp_btn_row,
            text="Browse...",
            command=self._browse_steam_dir,
            padx=12,
            pady=10,
        ).pack(side="right")

        # Multiplayer Card
        mp_card = self._make_card(
            cards_row,
            "EXANIMA — MULTIPLAYER (UEMM)",
            "Launches Exanima Co-op.exe alongside Rotulus.",
        )
        mp_card.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        mp_body = mp_card._body  # type: ignore[attr-defined]

        self._mp_path_label = tk.Label(
            mp_body,
            text="Detecting UnofficialExanimaMPMod folder...",
            bg=BG_CARD,
            fg=TEXT_SECONDARY,
            font=("Segoe UI", 9),
            anchor="w",
            wraplength=410,
            justify="left",
        )
        self._mp_path_label.pack(fill="x", pady=(2, 6))

        tk.Label(
            mp_body,
            text="Client-side only • Safe with friends who don't have Rotulus",
            bg=BG_CARD_ALT,
            fg=ACCENT_BLUE,
            font=("Segoe UI", 8, "bold"),
            padx=8,
            pady=4,
        ).pack(anchor="w", pady=(0, 12))

        mp_btn_row = tk.Frame(mp_body, bg=BG_CARD)
        mp_btn_row.pack(fill="x")
        _make_button(
            mp_btn_row,
            text="▶  PLAY MULTIPLAYER",
            command=self._launch_multiplayer,
            bg=ACCENT_BLUE,
            hover_bg=ACCENT_BLUE_HOVER,
            font=("Segoe UI", 11, "bold"),
            padx=18,
            pady=10,
        ).pack(side="left")
        _make_button(
            mp_btn_row,
            text="Browse...",
            command=self._browse_mod_dir,
            padx=12,
            pady=10,
        ).pack(side="right")

        # Sidecar Control Card
        ctrl_card = self._make_card(
            page,
            "CONTROLLER SIDECAR & STEAM INTEGRATION",
            "Rotulus runs safely out-of-process and only activates when Exanima.exe is focused.",
        )
        ctrl_card.pack(fill="x", padx=20, pady=(0, 12))
        ctrl_body = ctrl_card._body  # type: ignore[attr-defined]

        self._sidecar_detail_label = tk.Label(
            ctrl_body,
            text="Sidecar: stopped • Checking controller...",
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            font=("Segoe UI", 9),
            anchor="w",
        )
        self._sidecar_detail_label.pack(fill="x", pady=(0, 10))

        action_row = tk.Frame(ctrl_body, bg=BG_CARD)
        action_row.pack(fill="x")
        self._sidecar_toggle_btn = _make_button(
            action_row,
            text="Start Sidecar",
            command=self._toggle_sidecar,
            bg=STEAM_GREEN,
            hover_bg=STEAM_GREEN_HOVER,
        )
        self._sidecar_toggle_btn.pack(side="left", padx=(0, 8))
        _make_button(
            action_row,
            text="Steam Controller Settings",
            command=lambda: self._open_steam_link(STEAM_CONTROLLER_CONFIG_URI, "Steam Controller Settings"),
            bg=BTN_NEUTRAL,
            hover_bg=BTN_NEUTRAL_HOVER,
        ).pack(side="left", padx=(0, 8))
        _make_button(
            action_row,
            text="Refresh Status",
            command=self._poll_hardware_status_now,
        ).pack(side="left")

        self._auto_sidecar_var = tk.BooleanVar(value=self.hub_state.auto_start_sidecar_on_launch)
        tk.Checkbutton(
            action_row,
            text="Auto-start sidecar on launch",
            variable=self._auto_sidecar_var,
            command=self._save_hub_prefs,
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            selectcolor=BG_INPUT,
            activebackground=BG_CARD,
            activeforeground=TEXT_PRIMARY,
            font=("Segoe UI", 9),
        ).pack(side="right")

        # Quick Controls Card
        ref_card = self._make_card(page, "QUICK CONTROLS (DEFAULT PROFILE)")
        ref_card.pack(fill="both", expand=True, padx=20, pady=(0, 16))
        ref_body = ref_card._body  # type: ignore[attr-defined]
        ref_body.columnconfigure(0, weight=1)
        ref_body.columnconfigure(1, weight=1)

        controls = [
            ("Left Stick", "8-way movement (WASD)"),
            ("Right Stick", "Orbital combat aim / UI cursor"),
            ("RT / LT", "Swing / Move to cursor"),
            ("RB / LB", "Overhead strike / Thrust strike"),
            ("Y / B", "Toggle combat stance / Crouch"),
            ("BACK / START", "Inventory (UI mode) / Pause menu"),
            ("L-Stick / R-Stick Click", "Orbit camera / Center camera"),
            ("BACK + START", "Pause / resume Rotulus input"),
        ]
        for idx, (pad_btn, desc) in enumerate(controls):
            row = idx // 2
            col = idx % 2
            cell = tk.Frame(ref_body, bg=BG_CARD_ALT, padx=10, pady=5)
            cell.grid(row=row, column=col, sticky="ew", padx=4, pady=3)
            tk.Label(cell, text=pad_btn, bg=BG_CARD_ALT, fg=ACCENT_BLUE, font=("Segoe UI", 9, "bold")).pack(side="left")
            tk.Label(cell, text=f"  —  {desc}", bg=BG_CARD_ALT, fg=TEXT_PRIMARY, font=("Segoe UI", 9)).pack(
                side="left"
            )

        return page

    # ------------------------------------------------------------------
    # Tab 2: CONTROLLER SETTINGS
    # ------------------------------------------------------------------
    def _build_controller_tab(self, parent: tk.Misc) -> tk.Frame:
        page = tk.Frame(parent, bg=BG_NAVY)

        # Sticky bottom bar packed first so it always stays visible
        bottom = tk.Frame(page, bg=BG_DARK, height=56)
        bottom.pack(side="bottom", fill="x")
        bottom.pack_propagate(False)
        tk.Frame(page, bg=BORDER, height=1).pack(side="bottom", fill="x")

        _make_button(
            bottom,
            text="Save & Apply Settings",
            command=self._save_controller_settings,
            bg=STEAM_GREEN,
            hover_bg=STEAM_GREEN_HOVER,
        ).pack(side="left", padx=(20, 8), pady=10)
        _make_button(
            bottom,
            text="Reset to Defaults",
            command=self._reset_controller_defaults,
            bg=DANGER_RED,
            hover_bg=DANGER_RED_HOVER,
        ).pack(side="left", padx=4, pady=10)
        _make_button(
            bottom,
            text="Edit Raw config.toml",
            command=self._open_raw_config,
        ).pack(side="right", padx=20, pady=10)

        # Scrollable canvas
        canvas = tk.Canvas(page, bg=BG_NAVY, highlightthickness=0, bd=0)
        scrollbar = ttk.Scrollbar(page, orient="vertical", command=canvas.yview, style="Steam.Vertical.TScrollbar")
        scroll_inner = tk.Frame(canvas, bg=BG_NAVY)

        win_id = canvas.create_window((0, 0), window=scroll_inner, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)

        def _on_frame_configure(_e: tk.Event[tk.Misc]) -> None:
            canvas.configure(scrollregion=canvas.bbox("all"))

        def _on_canvas_configure(e: tk.Event[tk.Misc]) -> None:
            canvas.itemconfigure(win_id, width=e.width)

        scroll_inner.bind("<Configure>", _on_frame_configure)
        canvas.bind("<Configure>", _on_canvas_configure)

        def _on_mousewheel(e: tk.Event[tk.Misc]) -> None:
            canvas.yview_scroll(int(-1 * (e.delta / 120)), "units")

        canvas.bind("<Enter>", lambda _e: canvas.bind_all("<MouseWheel>", _on_mousewheel))
        canvas.bind("<Leave>", lambda _e: canvas.unbind_all("<MouseWheel>"))

        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        self._ctrl_vars: dict[str, tk.Variable] = {}

        # Card 1: Steam & Backend
        steam_card = self._make_card(
            scroll_inner,
            "STEAM CONTROLLER & BACKEND",
            "Recommended: disable Steam Input for Exanima if using Rotulus exclusively, or leave Deduplication on 'auto'.",
        )
        steam_card.pack(fill="x", padx=20, pady=(16, 10))
        sb = steam_card._body  # type: ignore[attr-defined]

        steam_btns = tk.Frame(sb, bg=BG_CARD)
        steam_btns.pack(fill="x", pady=(0, 12))
        _make_button(
            steam_btns,
            text="Steam Controller Config (Exanima)",
            command=lambda: self._open_steam_link(STEAM_CONTROLLER_CONFIG_URI, "Exanima Steam Controller Config"),
            bg=ACCENT_BLUE,
            hover_bg=ACCENT_BLUE_HOVER,
        ).pack(side="left", padx=(0, 8))
        _make_button(
            steam_btns,
            text="Steam Global Controller Settings",
            command=lambda: self._open_steam_link(STEAM_GLOBAL_CONTROLLER_SETTINGS_URI, "Steam Global Controller Settings"),
        ).pack(side="left", padx=(0, 8))
        _make_button(
            steam_btns,
            text="Exanima Steam Properties",
            command=lambda: self._open_steam_link(STEAM_EXANIMA_PROPERTIES_URI, "Exanima Steam Properties"),
        ).pack(side="left")

        grid1 = tk.Frame(sb, bg=BG_CARD)
        grid1.pack(fill="x")
        self._add_combo_field(grid1, 0, 0, "Backend Driver", "backend.driver", ("auto", "xinput", "sdl2", "winmm", "noop"))
        self._add_combo_field(grid1, 0, 1, "Controller Slot", "backend.controller_index", ("0", "1", "2", "3"))
        self._add_combo_field(
            grid1,
            1,
            0,
            "Steam/Remapper Dedup",
            "dedup.mode",
            ("auto", "suppress_duplicates", "yield_to_steam_input", "passthrough_native", "off"),
        )
        self._add_entry_field(grid1, 1, 1, "Attach Delay (ms)", "target.attach_delay_ms")

        # Card 2: Sticks
        sticks_card = self._make_card(scroll_inner, "THUMBSTICK TUNING (DEADZONES, CURVES & SMOOTHING)")
        sticks_card.pack(fill="x", padx=20, pady=10)
        stb = sticks_card._body  # type: ignore[attr-defined]
        stb.columnconfigure(0, weight=1)
        stb.columnconfigure(1, weight=1)

        for col_idx, (prefix, heading) in enumerate((("sticks.left", "Left Stick (Movement)"), ("sticks.right", "Right Stick (Aim / Cursor)"))):
            sub = tk.Frame(stb, bg=BG_CARD_ALT, padx=12, pady=10)
            sub.grid(row=0, column=col_idx, sticky="nsew", padx=6)
            tk.Label(sub, text=heading, bg=BG_CARD_ALT, fg=ACCENT_BLUE, font=("Segoe UI", 9, "bold")).grid(
                row=0, column=0, columnspan=2, sticky="w", pady=(0, 6)
            )
            self._add_entry_field(sub, 1, 0, "Inner Deadzone (0-0.9)", f"{prefix}.inner_deadzone", bg=BG_CARD_ALT)
            self._add_entry_field(sub, 2, 0, "Exponent (0.5-5.0)", f"{prefix}.exponent", bg=BG_CARD_ALT)
            self._add_combo_field(
                sub, 3, 0, "Response Curve", f"{prefix}.curve", ("linear", "power", "s_curve", "cubic"), bg=BG_CARD_ALT
            )
            self._add_combo_field(
                sub, 4, 0, "Smoothing", f"{prefix}.smoothing_mode", ("none", "ema", "one_euro"), bg=BG_CARD_ALT
            )
            self._add_check_field(sub, 5, 0, "Invert X", f"{prefix}.invert_x", bg=BG_CARD_ALT)
            self._add_check_field(sub, 6, 0, "Invert Y", f"{prefix}.invert_y", bg=BG_CARD_ALT)

        # Card 3: Movement & Cursor
        move_card = self._make_card(scroll_inner, "MOVEMENT & COMBAT CURSOR")
        move_card.pack(fill="x", padx=20, pady=10)
        mvb = move_card._body  # type: ignore[attr-defined]
        self._add_combo_field(mvb, 0, 0, "Movement Mode", "movement.mode", ("wasd_8way", "cursor_guided"))
        self._add_combo_field(mvb, 0, 1, "Combat Cursor Mode", "cursor.combat_mode", ("orbital_tether", "free_relative"))
        self._add_entry_field(mvb, 1, 0, "Orbit Radius X (px)", "cursor.orbit_radius_x_px")
        self._add_entry_field(mvb, 1, 1, "Orbit Radius Y (px)", "cursor.orbit_radius_y_px")
        self._add_entry_field(mvb, 2, 0, "Free Cursor Speed", "cursor.free_speed_px_per_sec")
        self._add_entry_field(mvb, 2, 1, "UI Cursor Speed", "cursor.ui_speed_px_per_sec")
        self._add_check_field(mvb, 3, 0, "Crouch Toggle Mode", "combat.crouch_toggle")

        # Card 4: Gameplay Bindings
        bind_card = self._make_card(scroll_inner, "GAMEPLAY BUTTON BINDINGS")
        bind_card.pack(fill="x", padx=20, pady=(10, 20))
        bb = bind_card._body  # type: ignore[attr-defined]
        binding_fields = (
            ("swing", "Swing / Attack"),
            ("move_to_cursor", "Move to Cursor"),
            ("overhead_strike", "Overhead Strike"),
            ("thrust_strike", "Thrust Strike"),
            ("toggle_combat", "Toggle Combat"),
            ("crouch", "Crouch"),
            ("inventory", "Inventory / UI Mode"),
            ("center_camera", "Center Camera"),
            ("camera_orbit_hold", "Camera Orbit Hold"),
            ("interact", "Interact"),
            ("pause_menu", "Pause Menu"),
            ("quick_slot_1", "Quick Slot 1"),
            ("quick_slot_2", "Quick Slot 2"),
            ("suspend_chord", "Pause/Resume Rotulus"),
        )
        for idx, (field_name, label_text) in enumerate(binding_fields):
            self._add_combo_field(
                bb,
                idx // 2,
                idx % 2,
                label_text,
                f"bind.{field_name}",
                BINDING_CHOICES,
                readonly=False,
            )

        return page

    def _add_entry_field(
        self,
        parent: tk.Misc,
        row: int,
        col_pair: int,
        label: str,
        key: str,
        bg: str = BG_CARD,
    ) -> None:
        var = tk.StringVar()
        self._ctrl_vars[key] = var
        base_col = col_pair * 2
        tk.Label(parent, text=label, bg=bg, fg=TEXT_SECONDARY, font=("Segoe UI", 9), anchor="w").grid(
            row=row, column=base_col, sticky="w", padx=(4, 8), pady=4
        )
        entry = tk.Entry(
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
        )
        entry.grid(row=row, column=base_col + 1, sticky="ew", padx=(0, 16), pady=4)

    def _add_combo_field(
        self,
        parent: tk.Misc,
        row: int,
        col_pair: int,
        label: str,
        key: str,
        values: tuple[str, ...],
        bg: str = BG_CARD,
        readonly: bool = True,
    ) -> None:
        var = tk.StringVar()
        self._ctrl_vars[key] = var
        base_col = col_pair * 2
        tk.Label(parent, text=label, bg=bg, fg=TEXT_SECONDARY, font=("Segoe UI", 9), anchor="w").grid(
            row=row, column=base_col, sticky="w", padx=(4, 8), pady=4
        )
        combo = ttk.Combobox(
            parent,
            textvariable=var,
            values=list(values),
            state="readonly" if readonly else "normal",
            style="Steam.TCombobox",
            width=18,
            font=("Segoe UI", 9),
        )
        combo.grid(row=row, column=base_col + 1, sticky="ew", padx=(0, 16), pady=4)

    def _add_check_field(self, parent: tk.Misc, row: int, col_pair: int, label: str, key: str, bg: str = BG_CARD) -> None:
        var = tk.BooleanVar()
        self._ctrl_vars[key] = var
        base_col = col_pair * 2
        tk.Checkbutton(
            parent,
            text=label,
            variable=var,
            bg=bg,
            fg=TEXT_PRIMARY,
            selectcolor=BG_INPUT,
            activebackground=bg,
            activeforeground=TEXT_PRIMARY,
            font=("Segoe UI", 9),
        ).grid(row=row, column=base_col, columnspan=2, sticky="w", padx=4, pady=3)

    # ------------------------------------------------------------------
    # Tab 3: PATHS & SETUP
    # ------------------------------------------------------------------
    def _build_paths_tab(self, parent: tk.Misc) -> tk.Frame:
        page = tk.Frame(parent, bg=BG_NAVY)

        # Steam Game Card
        steam_card = self._make_card(
            page,
            "STEAM EXANIMA INSTALL LOCATION",
            "Auto-detected from Steam's libraryfolders.vdf, or set manually if moved / non-Steam.",
        )
        steam_card.pack(fill="x", padx=20, pady=(20, 12))
        sb = steam_card._body  # type: ignore[attr-defined]

        self._steam_dir_var = tk.StringVar(value=self.hub_state.manual_steam_game_dir)
        row1 = tk.Frame(sb, bg=BG_CARD)
        row1.pack(fill="x", pady=(0, 8))
        tk.Entry(
            row1,
            textvariable=self._steam_dir_var,
            bg=BG_INPUT,
            fg=TEXT_PRIMARY,
            insertbackground=TEXT_PRIMARY,
            relief="flat",
            highlightbackground=BORDER,
            highlightthickness=1,
            font=("Segoe UI", 9),
        ).pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))
        _make_button(row1, "Auto-Detect", self._auto_detect_steam).pack(side="left", padx=(0, 6))
        _make_button(row1, "Browse...", self._browse_steam_dir).pack(side="left", padx=(0, 6))
        _make_button(row1, "Open Folder", lambda: self._open_folder(self._steam_dir_var.get())).pack(side="left")

        self._steam_status_label = tk.Label(sb, text="", bg=BG_CARD, fg=TEXT_SECONDARY, font=("Segoe UI", 9), anchor="w")
        self._steam_status_label.pack(fill="x")

        # UEMM Mod Card
        mod_card = self._make_card(
            page,
            "UNOFFICIAL EXANIMA MULTIPLAYER MOD (UEMM) LOCATION",
            "Folder containing Exanima Co-op.exe. Rotulus never modifies any file inside this folder.",
        )
        mod_card.pack(fill="x", padx=20, pady=(0, 12))
        mb = mod_card._body  # type: ignore[attr-defined]

        self._mod_dir_var = tk.StringVar(value=self.cfg.coop_safety.mod_dir or self.hub_state.manual_mod_dir)
        row2 = tk.Frame(mb, bg=BG_CARD)
        row2.pack(fill="x", pady=(0, 8))
        tk.Entry(
            row2,
            textvariable=self._mod_dir_var,
            bg=BG_INPUT,
            fg=TEXT_PRIMARY,
            insertbackground=TEXT_PRIMARY,
            relief="flat",
            highlightbackground=BORDER,
            highlightthickness=1,
            font=("Segoe UI", 9),
        ).pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))
        _make_button(row2, "Auto-Detect", self._auto_detect_mod).pack(side="left", padx=(0, 6))
        _make_button(row2, "Browse...", self._browse_mod_dir).pack(side="left", padx=(0, 6))
        _make_button(row2, "Save Path", self._save_manual_paths, bg=STEAM_GREEN, hover_bg=STEAM_GREEN_HOVER).pack(
            side="left"
        )

        self._mod_status_label = tk.Label(mb, text="", bg=BG_CARD, fg=TEXT_SECONDARY, font=("Segoe UI", 9), anchor="w")
        self._mod_status_label.pack(fill="x")

        # Integration Card
        integ_card = self._make_card(
            page,
            "SEAMLESS STEAM & WINDOWS STARTUP INTEGRATION",
            "Optional helpers so Steam Play / Join Invites and Exanima Co-op.exe always have controller support.",
        )
        integ_card.pack(fill="x", padx=20, pady=(0, 16))
        ib = integ_card._body  # type: ignore[attr-defined]

        tk.Label(
            ib,
            text="Steam Launch Option (paste into Steam -> Exanima -> Properties -> Launch Options):",
            bg=BG_CARD,
            fg=TEXT_SECONDARY,
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(fill="x", pady=(0, 4))

        self._launch_opt_var = tk.StringVar(value=build_steam_launch_option())
        row3 = tk.Frame(ib, bg=BG_CARD)
        row3.pack(fill="x", pady=(0, 12))
        tk.Entry(
            row3,
            textvariable=self._launch_opt_var,
            state="readonly",
            readonlybackground=BG_INPUT,
            fg=TEXT_PRIMARY,
            relief="flat",
            highlightbackground=BORDER,
            highlightthickness=1,
            font=("Consolas", 9),
        ).pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))
        _make_button(row3, "Copy Launch Option", self._copy_launch_option, bg=ACCENT_BLUE, hover_bg=ACCENT_BLUE_HOVER).pack(
            side="left", padx=(0, 6)
        )
        _make_button(
            row3,
            "Open Exanima Properties",
            lambda: self._open_steam_link(STEAM_EXANIMA_PROPERTIES_URI, "Exanima Steam Properties"),
        ).pack(side="left")

        row4 = tk.Frame(ib, bg=BG_CARD)
        row4.pack(fill="x")
        self._autostart_btn = _make_button(row4, "Enable Background Auto-Start", self._toggle_autostart)
        self._autostart_btn.pack(side="left", padx=(0, 12))
        self._autostart_status_label = tk.Label(
            row4, text="", bg=BG_CARD, fg=TEXT_SECONDARY, font=("Segoe UI", 9), anchor="w"
        )
        self._autostart_status_label.pack(side="left")

        return page

    # ------------------------------------------------------------------
    # Tab 4: UPDATES & LOGS
    # ------------------------------------------------------------------
    def _build_updates_tab(self, parent: tk.Misc) -> tk.Frame:
        page = tk.Frame(parent, bg=BG_NAVY)

        upd_card = self._make_card(
            page,
            "ROTULUS AUTO-UPDATER",
            "Checks GitHub (AdamLeger0/Rotulus) for newer releases or main branch updates without overwriting your config.",
        )
        upd_card.pack(fill="x", padx=20, pady=(20, 12))
        ub = upd_card._body  # type: ignore[attr-defined]

        self._update_status_label = tk.Label(
            ub,
            text=self._format_current_install_line(),
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            font=("Segoe UI", 9),
            anchor="w",
            justify="left",
            wraplength=880,
        )
        self._update_status_label.pack(fill="x", pady=(0, 10))

        ubtn_row = tk.Frame(ub, bg=BG_CARD)
        ubtn_row.pack(fill="x")
        self._check_upd_btn = _make_button(
            ubtn_row,
            text="Check for Updates",
            command=lambda: self._check_updates_async(silent_errors=False),
            bg=ACCENT_BLUE,
            hover_bg=ACCENT_BLUE_HOVER,
        )
        self._check_upd_btn.pack(side="left", padx=(0, 8))

        self._apply_upd_btn = _make_button(
            ubtn_row,
            text="Download & Install Update",
            command=self._apply_update_async,
            bg=STEAM_GREEN,
            hover_bg=STEAM_GREEN_HOVER,
        )
        self._apply_upd_btn.pack(side="left", padx=(0, 8))
        self._apply_upd_btn.configure(state="disabled")

        _make_button(
            ubtn_row,
            text="Open GitHub Page",
            command=lambda: webbrowser.open(GITHUB_REPO_URL),
        ).pack(side="left")

        self._auto_check_upd_var = tk.BooleanVar(value=self.hub_state.auto_check_updates)
        tk.Checkbutton(
            ubtn_row,
            text="Check automatically on startup",
            variable=self._auto_check_upd_var,
            command=self._save_hub_prefs,
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            selectcolor=BG_INPUT,
            activebackground=BG_CARD,
            activeforeground=TEXT_PRIMARY,
            font=("Segoe UI", 9),
        ).pack(side="right")

        log_card = self._make_card(page, "DIAGNOSTICS & LOGS")
        log_card.pack(fill="both", expand=True, padx=20, pady=(0, 16))
        lb = log_card._body  # type: ignore[attr-defined]

        lbtn_row = tk.Frame(lb, bg=BG_CARD)
        lbtn_row.pack(fill="x", pady=(0, 8))
        _make_button(lbtn_row, "Run Diagnostics", self._run_diagnostics_to_log).pack(side="left", padx=(0, 8))
        _make_button(lbtn_row, "Refresh Log", self._refresh_log_viewer).pack(side="left", padx=(0, 8))
        _make_button(
            lbtn_row,
            "Open Logs Folder",
            lambda: self._open_folder(str(resolve_log_path(self.config_path).parent)),
        ).pack(side="left")

        text_frame = tk.Frame(lb, bg=BG_INPUT, highlightbackground=BORDER, highlightthickness=1)
        text_frame.pack(fill="both", expand=True)
        self._log_text = tk.Text(
            text_frame,
            bg=BG_INPUT,
            fg=TEXT_PRIMARY,
            insertbackground=TEXT_PRIMARY,
            relief="flat",
            font=("Consolas", 9),
            wrap="none",
        )
        lscroll = ttk.Scrollbar(text_frame, orient="vertical", command=self._log_text.yview, style="Steam.Vertical.TScrollbar")
        self._log_text.configure(yscrollcommand=lscroll.set, state="disabled")
        lscroll.pack(side="right", fill="y")
        self._log_text.pack(side="left", fill="both", expand=True, padx=6, pady=6)

        return page

    # ------------------------------------------------------------------
    # State Sync & Actions
    # ------------------------------------------------------------------
    def _set_status(self, text: str) -> None:
        self._status_var.set(text)

    def _auto_discover_paths_initial(self) -> None:
        if not self._steam_dir_var.get().strip():
            found_steam = find_steam_exanima_dir()
            if found_steam is not None:
                self._steam_dir_var.set(str(found_steam))
                self.hub_state.manual_steam_game_dir = str(found_steam)

        steam_path = Path(self._steam_dir_var.get().strip()) if self._steam_dir_var.get().strip() else None
        if not self._mod_dir_var.get().strip():
            found_mod = find_uemm_mod_dir(self.cfg.coop_safety.mod_dir, steam_game_dir=steam_path)
            if found_mod is not None:
                self._mod_dir_var.set(str(found_mod))
                self.hub_state.manual_mod_dir = str(found_mod)

    def _refresh_all_views(self) -> None:
        self._populate_controller_fields()
        self._refresh_path_labels()
        self._refresh_autostart_label()
        self._refresh_sidecar_labels()

    def _populate_controller_fields(self) -> None:
        mapping: dict[str, Any] = {
            "backend.driver": self.cfg.backend.driver,
            "backend.controller_index": str(self.cfg.backend.controller_index),
            "dedup.mode": self.cfg.deduplication.mode,
            "target.attach_delay_ms": str(self.cfg.target.attach_delay_ms),
            "sticks.left.inner_deadzone": str(self.cfg.sticks.left.inner_deadzone),
            "sticks.left.exponent": str(self.cfg.sticks.left.exponent),
            "sticks.left.curve": self.cfg.sticks.left.curve,
            "sticks.left.smoothing_mode": self.cfg.sticks.left.smoothing_mode,
            "sticks.left.invert_x": self.cfg.sticks.left.invert_x,
            "sticks.left.invert_y": self.cfg.sticks.left.invert_y,
            "sticks.right.inner_deadzone": str(self.cfg.sticks.right.inner_deadzone),
            "sticks.right.exponent": str(self.cfg.sticks.right.exponent),
            "sticks.right.curve": self.cfg.sticks.right.curve,
            "sticks.right.smoothing_mode": self.cfg.sticks.right.smoothing_mode,
            "sticks.right.invert_x": self.cfg.sticks.right.invert_x,
            "sticks.right.invert_y": self.cfg.sticks.right.invert_y,
            "movement.mode": self.cfg.movement.mode,
            "cursor.combat_mode": self.cfg.cursor.combat_mode,
            "cursor.orbit_radius_x_px": str(self.cfg.cursor.orbit_radius_x_px),
            "cursor.orbit_radius_y_px": str(self.cfg.cursor.orbit_radius_y_px),
            "cursor.free_speed_px_per_sec": str(self.cfg.cursor.free_speed_px_per_sec),
            "cursor.ui_speed_px_per_sec": str(self.cfg.cursor.ui_speed_px_per_sec),
            "combat.crouch_toggle": self.cfg.combat.crouch_toggle,
        }
        for field_name, val in asdict(self.cfg.bindings.gameplay).items():
            mapping[f"bind.{field_name}"] = str(val)

        for key, value in mapping.items():
            var = self._ctrl_vars.get(key)
            if var is not None:
                var.set(value)

    def _refresh_path_labels(self) -> None:
        steam_raw = self._steam_dir_var.get().strip()
        if steam_raw and (Path(steam_raw) / "Exanima.exe").is_file():
            rep = inspect_steam_game_dir(Path(steam_raw))
            uemm_note = "UEMM DLLs active" if rep.uemm_active else "Vanilla Exanima"
            self._sp_path_label.configure(text=f"Found: {rep.game_dir} ({uemm_note})", fg=TEXT_SECONDARY)
            self._steam_status_label.configure(text=f"✓ Valid Exanima folder ({uemm_note})", fg=STEAM_GREEN_HOVER)
        else:
            self._sp_path_label.configure(
                text="Steam folder not detected — Steam URI still works, or click Browse...", fg=WARN_AMBER
            )
            self._steam_status_label.configure(
                text="Exanima.exe not found at current path (click Auto-Detect or Browse).", fg=WARN_AMBER
            )

        mod_raw = self._mod_dir_var.get().strip()
        if mod_raw:
            mrep = inspect_coop_mod_dir(Path(mod_raw))
            if mrep.is_valid_layout:
                self._mp_path_label.configure(text=f"Ready: {mrep.mod_dir}", fg=TEXT_SECONDARY)
                self._mod_status_label.configure(
                    text=f"✓ Valid UEMM layout (Exanima Co-op.exe + gui/game-files verified)", fg=STEAM_GREEN_HOVER
                )
            elif mrep.launcher_exe_present:
                self._mp_path_label.configure(text=f"Found launcher: {mrep.mod_dir}", fg=TEXT_SECONDARY)
                self._mod_status_label.configure(
                    text="Exanima Co-op.exe found (some gui/game-files missing).", fg=WARN_AMBER
                )
            else:
                self._mp_path_label.configure(text="Exanima Co-op.exe not found at selected path.", fg=WARN_AMBER)
                self._mod_status_label.configure(text="Exanima Co-op.exe not found in this folder.", fg=WARN_AMBER)
        else:
            self._mp_path_label.configure(text="Not set — click Browse to locate Exanima Co-op.exe.", fg=WARN_AMBER)
            self._mod_status_label.configure(text="UEMM folder not set yet.", fg=WARN_AMBER)

    def _refresh_autostart_label(self) -> None:
        if sys.platform != "win32":
            self._autostart_btn.configure(state="disabled")
            self._autostart_status_label.configure(text="Windows only")
            return
        enabled = is_autostart_enabled()
        if enabled:
            self._autostart_btn.configure(text="Disable Background Auto-Start", bg=DANGER_RED)
            self._autostart_status_label.configure(
                text="Enabled — runs silently on Windows sign-in for Steam & UEMM", fg=STEAM_GREEN_HOVER
            )
        else:
            self._autostart_btn.configure(text="Enable Background Auto-Start", bg=BTN_NEUTRAL)
            self._autostart_status_label.configure(text="Disabled", fg=TEXT_SECONDARY)

    def _refresh_sidecar_labels(self) -> None:
        internal = self._sidecar.is_running_internal
        external = (not internal) and is_another_instance_running()
        if internal:
            self._sidecar_pill.configure(text="● SIDECAR ON", bg=STEAM_GREEN, fg=TEXT_PRIMARY)
            self._sidecar_toggle_btn.configure(text="Stop Sidecar", bg=DANGER_RED)
            self._sidecar_detail_label.configure(
                text=f"Sidecar running ({self._sidecar.backend_name or self.cfg.backend.driver}) — waiting for Exanima.exe focus."
            )
        elif external:
            self._sidecar_pill.configure(text="● EXTERNAL SIDECAR", bg=ACCENT_BLUE, fg=TEXT_PRIMARY)
            self._sidecar_toggle_btn.configure(text="Start Sidecar", bg=BTN_NEUTRAL)
            self._sidecar_detail_label.configure(
                text="An external Rotulus sidecar instance is already active in the background."
            )
        else:
            self._sidecar_pill.configure(text="○ SIDECAR OFF", bg=BG_CARD_ALT, fg=TEXT_SECONDARY)
            self._sidecar_toggle_btn.configure(text="Start Sidecar", bg=STEAM_GREEN)
            self._sidecar_detail_label.configure(
                text="Sidecar stopped — click Start Sidecar or just click Play."
            )

    def _save_hub_prefs(self) -> None:
        self.hub_state.launch_singleplayer_via_steam = bool(self._sp_via_steam_var.get())
        self.hub_state.auto_start_sidecar_on_launch = bool(self._auto_sidecar_var.get())
        self.hub_state.auto_check_updates = bool(self._auto_check_upd_var.get())
        self.hub_state.manual_steam_game_dir = self._steam_dir_var.get().strip()
        self.hub_state.manual_mod_dir = self._mod_dir_var.get().strip()
        try:
            save_hub_state(self.hub_state, self.hub_state_path)
        except Exception as exc:
            self._set_status(f"Could not save hub preferences: {exc}")

    def _start_sidecar_quiet(self) -> None:
        if not self._sidecar.is_running_internal and not is_another_instance_running():
            ok, msg = self._sidecar.start(self.config_path, self.cfg)
            if ok:
                self._set_status(msg)
            self._refresh_sidecar_labels()

    def _toggle_sidecar(self) -> None:
        if self._sidecar.is_running_internal:
            self._sidecar.stop()
            self._set_status("Sidecar stopped.")
            self._refresh_sidecar_labels()
            return
        if is_another_instance_running():
            messagebox.showinfo(
                "Rotulus Sidecar Active",
                "Another Rotulus background sidecar is already running (from Startup or Steam Launch Option).",
                parent=self.root,
            )
            return
        ok, msg = self._sidecar.start(self.config_path, self.cfg)
        self._set_status(msg if ok else f"Sidecar error: {msg}")
        self._refresh_sidecar_labels()

    def _launch_singleplayer(self) -> None:
        if self.hub_state.auto_start_sidecar_on_launch:
            self._start_sidecar_quiet()

        via_steam = bool(self._sp_via_steam_var.get())
        steam_dir_str = self._steam_dir_var.get().strip()
        steam_dir = Path(steam_dir_str) if steam_dir_str else None
        if not via_steam and (steam_dir is None or not (steam_dir / "Exanima.exe").is_file()):
            messagebox.showwarning(
                "Exanima.exe Not Found",
                "Please browse to your Exanima folder first, or enable 'Launch via Steam'.",
                parent=self.root,
            )
            return
        try:
            launch_steam_exanima(manual_game_dir=steam_dir, direct_exe=not via_steam)
            self._set_status("Launched Singleplayer Exanima.")
        except Exception as exc:
            messagebox.showerror("Launch Failed", str(exc), parent=self.root)

    def _launch_multiplayer(self) -> None:
        mod_str = self._mod_dir_var.get().strip()
        if not mod_str:
            self._browse_mod_dir()
            mod_str = self._mod_dir_var.get().strip()
        if not mod_str:
            return

        mod_dir = Path(mod_str)
        if not (mod_dir / "Exanima Co-op.exe").is_file():
            messagebox.showwarning(
                "Exanima Co-op.exe Not Found",
                f"Could not find Exanima Co-op.exe in:\n{mod_dir}\n\nPlease select your UnofficialExanimaMPMod folder.",
                parent=self.root,
            )
            return

        if self.hub_state.auto_start_sidecar_on_launch:
            self._start_sidecar_quiet()

        try:
            launch_coop_launcher(mod_dir)
            self._set_status(f"Launched Exanima Co-op.exe from {mod_dir}.")
        except Exception as exc:
            messagebox.showerror("Co-op Launch Failed", str(exc), parent=self.root)

    def _open_steam_link(self, uri: str, label: str) -> None:
        try:
            open_steam_uri(uri)
            self._set_status(f"Opened {label} in Steam.")
        except Exception as exc:
            messagebox.showerror("Steam Link Error", f"Could not open {label}:\n{exc}", parent=self.root)

    def _auto_detect_steam(self) -> None:
        found = find_steam_exanima_dir()
        if found is None:
            messagebox.showinfo(
                "Steam Auto-Detect",
                "Could not automatically locate Exanima in Steam libraries. Use Browse... to pick the folder manually.",
                parent=self.root,
            )
            return
        self._steam_dir_var.set(str(found))
        self._save_manual_paths()

    def _auto_detect_mod(self) -> None:
        steam_raw = self._steam_dir_var.get().strip()
        found = find_uemm_mod_dir(steam_game_dir=Path(steam_raw) if steam_raw else None)
        if found is None:
            messagebox.showinfo(
                "UEMM Auto-Detect",
                "Could not find Exanima Co-op.exe in common folders. Click Browse... to select your UEMM folder.",
                parent=self.root,
            )
            return
        self._mod_dir_var.set(str(found))
        self._save_manual_paths()

    def _browse_steam_dir(self) -> None:
        chosen = filedialog.askdirectory(title="Select Steam Exanima Folder (containing Exanima.exe)", parent=self.root)
        if not chosen:
            return
        self._steam_dir_var.set(chosen)
        self._save_manual_paths()

    def _browse_mod_dir(self) -> None:
        chosen = filedialog.askdirectory(
            title="Select UnofficialExanimaMPMod Folder (containing Exanima Co-op.exe)", parent=self.root
        )
        if not chosen:
            return
        self._mod_dir_var.set(chosen)
        self._save_manual_paths()

    def _save_manual_paths(self) -> None:
        self._save_hub_prefs()
        mod_str = self._mod_dir_var.get().strip()
        try:
            updated = copy.deepcopy(self.cfg)
            updated.coop_safety.mod_dir = mod_str
            save_config(updated, self.config_path)
            self.cfg = updated
            self._set_status("Saved game & mod paths.")
        except ConfigValidationError as exc:
            messagebox.showerror("Path Error", str(exc), parent=self.root)
        self._refresh_path_labels()

    def _open_folder(self, path_str: str) -> None:
        if not path_str:
            return
        target = Path(path_str)
        if not target.exists():
            messagebox.showinfo("Folder Missing", f"Folder does not exist yet:\n{target}", parent=self.root)
            return
        if sys.platform == "win32":
            os.startfile(str(target))  # type: ignore[attr-defined]

    def _copy_launch_option(self) -> None:
        val = self._launch_opt_var.get()
        self.root.clipboard_clear()
        self.root.clipboard_append(val)
        self._set_status("Copied Steam Launch Option to clipboard.")

    def _toggle_autostart(self) -> None:
        try:
            if is_autostart_enabled():
                disable_autostart()
                self._set_status("Disabled Windows background auto-start.")
            else:
                enable_autostart()
                self._set_status("Enabled Windows background auto-start.")
        except Exception as exc:
            messagebox.showerror("Auto-Start Error", str(exc), parent=self.root)
        self._refresh_autostart_label()

    def _save_controller_settings(self) -> None:
        try:
            updated = copy.deepcopy(self.cfg)
            updated.backend.driver = str(self._ctrl_vars["backend.driver"].get()).strip()
            updated.backend.controller_index = int(str(self._ctrl_vars["backend.controller_index"].get()).strip())
            updated.deduplication.mode = str(self._ctrl_vars["dedup.mode"].get()).strip()
            updated.target.attach_delay_ms = int(str(self._ctrl_vars["target.attach_delay_ms"].get()).strip())

            for side, attr in (("sticks.left", updated.sticks.left), ("sticks.right", updated.sticks.right)):
                attr.inner_deadzone = float(str(self._ctrl_vars[f"{side}.inner_deadzone"].get()).strip())
                attr.exponent = float(str(self._ctrl_vars[f"{side}.exponent"].get()).strip())
                attr.curve = str(self._ctrl_vars[f"{side}.curve"].get()).strip()
                attr.smoothing_mode = str(self._ctrl_vars[f"{side}.smoothing_mode"].get()).strip()
                attr.invert_x = bool(self._ctrl_vars[f"{side}.invert_x"].get())
                attr.invert_y = bool(self._ctrl_vars[f"{side}.invert_y"].get())

            updated.movement.mode = str(self._ctrl_vars["movement.mode"].get()).strip()
            updated.cursor.combat_mode = str(self._ctrl_vars["cursor.combat_mode"].get()).strip()
            updated.cursor.orbit_radius_x_px = int(str(self._ctrl_vars["cursor.orbit_radius_x_px"].get()).strip())
            updated.cursor.orbit_radius_y_px = int(str(self._ctrl_vars["cursor.orbit_radius_y_px"].get()).strip())
            updated.cursor.free_speed_px_per_sec = float(str(self._ctrl_vars["cursor.free_speed_px_per_sec"].get()).strip())
            updated.cursor.ui_speed_px_per_sec = float(str(self._ctrl_vars["cursor.ui_speed_px_per_sec"].get()).strip())
            updated.combat.crouch_toggle = bool(self._ctrl_vars["combat.crouch_toggle"].get())

            for field_name in asdict(updated.bindings.gameplay):
                setattr(updated.bindings.gameplay, field_name, str(self._ctrl_vars[f"bind.{field_name}"].get()).strip().upper())

            save_config(updated, self.config_path)
            self.cfg = updated
        except (ValueError, ConfigValidationError) as exc:
            messagebox.showerror("Invalid Controller Settings", str(exc), parent=self.root)
            return

        if self._sidecar.is_running_internal:
            self._sidecar.stop()
            self._sidecar.start(self.config_path, self.cfg)
            self._refresh_sidecar_labels()
            self._set_status("Controller settings saved and applied to active sidecar.")
        else:
            self._set_status("Controller settings saved.")

    def _reset_controller_defaults(self) -> None:
        if not messagebox.askyesno(
            "Reset Controller Settings",
            "Reset all controller settings back to Exanima defaults? (Your UEMM mod path will be kept.)",
            parent=self.root,
        ):
            return
        fresh = ControllerConfig()
        fresh.coop_safety.mod_dir = self.cfg.coop_safety.mod_dir
        save_config(fresh, self.config_path)
        self.cfg = fresh
        self._populate_controller_fields()
        if self._sidecar.is_running_internal:
            self._sidecar.stop()
            self._sidecar.start(self.config_path, self.cfg)
        self._set_status("Reset controller settings to defaults.")

    def _open_raw_config(self) -> None:
        ensure_default_config(self.config_path, force=False)
        if sys.platform == "win32":
            subprocess.Popen(["notepad.exe", str(self.config_path)])

    # ------------------------------------------------------------------
    # Updates & Diagnostics
    # ------------------------------------------------------------------
    def _format_current_install_line(self) -> str:
        root = detect_install_root()
        meta = read_installed_metadata(root)
        commit = meta.get("commit", "")
        commit_txt = f" (commit {commit})" if commit else ""
        mode = f"Windows Installer ({root})" if root else "Source / pip installation"
        return f"Current: v{__version__}{commit_txt} • {mode}"

    def _check_updates_async(self, silent_errors: bool = False) -> None:
        self._check_upd_btn.configure(state="disabled")
        self._set_status("Checking GitHub for updates...")

        def _worker() -> None:
            try:
                info = check_for_updates()
                self._ui_queue.put(("update_checked", (info, None, silent_errors)))
            except Exception as exc:
                self._ui_queue.put(("update_checked", (None, str(exc), silent_errors)))

        threading.Thread(target=_worker, name="rotulus-update-check", daemon=True).start()

    def _apply_update_async(self) -> None:
        info = self._latest_update
        if info is None:
            return
        if detect_install_root() is None:
            messagebox.showinfo(
                "Manual Update Required",
                "In-place auto-update is available for Windows Installer builds.\n"
                "For git/pip installs, run:\n"
                "  git pull\n"
                "or:\n"
                "  pip install --upgrade --force-reinstall git+https://github.com/AdamLeger0/Rotulus.git",
                parent=self.root,
            )
            return

        if self._sidecar.is_running_internal:
            self._sidecar.stop()
            self._refresh_sidecar_labels()

        self._apply_upd_btn.configure(state="disabled")
        self._check_upd_btn.configure(state="disabled")
        self._set_status("Downloading and installing Rotulus update...")

        def _worker() -> None:
            try:
                updated_root = apply_update(info)
                self._ui_queue.put(("update_applied", (str(updated_root), None)))
            except Exception as exc:
                self._ui_queue.put(("update_applied", (None, str(exc))))

        threading.Thread(target=_worker, name="rotulus-update-apply", daemon=True).start()

    def _run_diagnostics_to_log(self) -> None:
        try:
            backend = create_backend(self.cfg.backend)
            try:
                gp = backend.poll(self.cfg.backend.controller_index, now_ns=1)
            finally:
                backend.close()
            procs = Win32WindowProbe().get_running_process_names() if sys.platform == "win32" else set()
            steam_det, remappers = DeduplicationGuard(self.cfg.deduplication).detect_environment(procs)
            steam_dir = find_steam_exanima_dir()
            mod_str = self._mod_dir_var.get().strip()
            diag = {
                "version": __version__,
                "config_path": str(self.config_path),
                "backend": gp.backend_name,
                "controller_connected": gp.connected,
                "steam_input_detected": steam_det,
                "remappers": list(remappers),
                "steam_game_dir": str(steam_dir) if steam_dir else None,
                "mod_dir": mod_str or None,
                "autostart_enabled": is_autostart_enabled() if sys.platform == "win32" else False,
            }
            self._write_log_viewer(json.dumps(diag, indent=2))
            self._set_status("Diagnostics updated.")
        except Exception as exc:
            self._write_log_viewer(f"Diagnostics failed: {exc}")

    def _refresh_log_viewer(self) -> None:
        log_file = resolve_log_path(self.config_path)
        if not log_file.is_file():
            self._write_log_viewer(f"No log file yet at {log_file}.\nClick 'Run Diagnostics' or start the sidecar.")
            return
        try:
            lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()[-120:]
            self._write_log_viewer("\n".join(lines))
        except OSError as exc:
            self._write_log_viewer(f"Failed to read log file: {exc}")

    def _write_log_viewer(self, content: str) -> None:
        self._log_text.configure(state="normal")
        self._log_text.delete("1.0", "end")
        self._log_text.insert("1.0", content)
        self._log_text.configure(state="disabled")

    # ------------------------------------------------------------------
    # Background Polling & Queue Drain
    # ------------------------------------------------------------------
    def _poll_hardware_status_now(self) -> None:
        def _worker() -> None:
            try:
                backend = create_backend(self.cfg.backend)
                try:
                    gp = backend.poll(self.cfg.backend.controller_index, now_ns=1)
                finally:
                    backend.close()
                self._ui_queue.put(("pad_status", (gp.connected, gp.backend_name)))
            except Exception as exc:
                self._ui_queue.put(("pad_status", (False, str(exc))))

        threading.Thread(target=_worker, name="rotulus-pad-poll", daemon=True).start()

    def _poll_hardware_status(self) -> None:
        if self._closed:
            return
        self._poll_hardware_status_now()
        self._refresh_sidecar_labels()
        self.root.after(2500, self._poll_hardware_status)

    def _drain_ui_queue(self) -> None:
        if self._closed:
            return
        try:
            while True:
                kind, payload = self._ui_queue.get_nowait()
                if kind == "pad_status":
                    connected, backend_name = payload
                    if connected:
                        short_drv = backend_name.split(":")[0].upper()
                        self._controller_pill.configure(
                            text=f"● PAD READY ({short_drv})",
                            bg=STEAM_GREEN,
                            fg=TEXT_PRIMARY,
                        )
                        if not self._sidecar.is_running_internal and not is_another_instance_running():
                            self._sidecar_detail_label.configure(
                                text=f"Controller detected ({backend_name}) — click Start Sidecar or just click Play."
                            )
                    else:
                        self._controller_pill.configure(
                            text="○ NO CONTROLLER",
                            bg=BG_CARD_ALT,
                            fg=TEXT_SECONDARY,
                        )
                        if not self._sidecar.is_running_internal and not is_another_instance_running():
                            self._sidecar_detail_label.configure(
                                text="No controller detected yet — plug in pad or click Refresh Status."
                            )
                elif kind == "sidecar_state":
                    state, detail = payload
                    self._refresh_sidecar_labels()
                    if state == "error":
                        self._set_status(f"Sidecar error: {detail}")
                elif kind == "update_checked":
                    info, err, silent = payload
                    self._check_upd_btn.configure(state="normal")
                    if err is not None:
                        if not silent:
                            self._update_status_label.configure(
                                text=f"{self._format_current_install_line()}\nUpdate check failed: {err}", fg=WARN_AMBER
                            )
                            self._set_status("Update check failed.")
                    elif info is not None:
                        self._latest_update = info
                        root = detect_install_root()
                        if info.update_available:
                            self._update_pill.pack(side="right", padx=(6, 0))
                            self._apply_upd_btn.configure(state="normal")
                            self._update_status_label.configure(
                                text=(
                                    f"Update available! ({info.source}: v{info.latest_version}"
                                    + (f" / {info.latest_commit}" if info.latest_commit else "")
                                    + f")\n{info.summary}"
                                ),
                                fg=ACCENT_BLUE_HOVER,
                            )
                            self._set_status("A Rotulus update is available on GitHub.")
                        else:
                            self._apply_upd_btn.configure(state="disabled")
                            self._update_status_label.configure(
                                text=(
                                    f"{self._format_current_install_line()}\n"
                                    f"Up to date (latest: v{info.latest_version}"
                                    + (f" / {info.latest_commit}" if info.latest_commit else "")
                                    + f") — {info.summary}"
                                ),
                                fg=STEAM_GREEN_HOVER,
                            )
                            if not silent:
                                self._set_status("Rotulus is up to date.")
                elif kind == "update_applied":
                    updated_root, err = payload
                    self._check_upd_btn.configure(state="normal")
                    if err is not None:
                        self._apply_upd_btn.configure(state="normal")
                        messagebox.showerror("Update Failed", str(err), parent=self.root)
                        self._set_status("Update failed.")
                    else:
                        self._update_pill.pack_forget()
                        self._update_status_label.configure(
                            text=f"Update installed cleanly in {updated_root}! Restart Rotulus Hub to load the new version.",
                            fg=STEAM_GREEN_HOVER,
                        )
                        self._set_status("Update installed.")
                        if messagebox.askyesno(
                            "Update Installed",
                            "Rotulus has been updated!\n\nRestart Rotulus Hub now to run the updated version?",
                            parent=self.root,
                        ):
                            self._restart_self(Path(updated_root))
        except queue.Empty:
            pass
        self.root.after(120, self._drain_ui_queue)

    def _restart_self(self, install_root: Path) -> None:
        cli_script = install_root / "bin" / "rotulus_cli.py"
        if cli_script.is_file():
            subprocess.Popen([sys.executable, str(cli_script), "gui"])
        else:
            subprocess.Popen([sys.executable, "-m", "rotulus", "gui"])
        self._on_close()

    def _on_close(self) -> None:
        self._closed = True
        self._sidecar.stop(timeout_s=1.5)
        self.root.destroy()

    def run(self) -> int:
        self.root.mainloop()
        return 0


def main(_argv: list[str] | None = None) -> int:
    app = RotulusHubApp()
    return app.run()


if __name__ == "__main__":
    raise SystemExit(main())
