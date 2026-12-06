from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from rotulus.config import ControllerConfig, load_config, save_config
from rotulus.gui import RotulusHubApp
from rotulus.hub_state import HubState, load_hub_state, save_hub_state
from rotulus.launcher_bridge import find_uemm_mod_dir
from rotulus.updater import UpdateInfo, apply_update, detect_install_root, parse_semver, read_installed_metadata

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestGuiAndUpdater(unittest.TestCase):
    def test_icon_assets_present_and_valid_ico_header(self) -> None:
        assets_dir = REPO_ROOT / "rotulus" / "assets"
        for name in ("rotulus.png", "rotulus_64.png", "rotulus_48.png", "rotulus.ico"):
            self.assertTrue((assets_dir / name).is_file(), f"Missing asset: {name}")

        ico_bytes = (assets_dir / "rotulus.ico").read_bytes()
        self.assertGreater(len(ico_bytes), 1024)
        self.assertEqual(ico_bytes[:4], b"\x00\x00\x01\x00")

    def test_hub_state_roundtrip_and_unsafe_path_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            state_path = tmp_dir / "hub.json"
            original = HubState(
                manual_steam_game_dir=r"D:\SteamLibrary\steamapps\common\Exanima",
                manual_mod_dir=r"D:\Games\ExanimaCoop",
                launch_singleplayer_via_steam=False,
                auto_check_updates=False,
                auto_start_sidecar_on_launch=True,
            )
            save_hub_state(original, state_path)
            loaded = load_hub_state(state_path)
            self.assertEqual(loaded, original)

            with self.assertRaises(ValueError):
                save_hub_state(original, tmp_dir / "gui" / "game-files" / "hub.json")

    def test_save_config_roundtrips_through_load_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg = ControllerConfig()
            cfg.sticks.right.inner_deadzone = 0.19
            cfg.coop_safety.mod_dir = r"C:\Mods\ExanimaCoop"
            save_config(cfg, cfg_path)

            reloaded = load_config(cfg_path)
            self.assertEqual(reloaded, cfg)

    def test_find_uemm_mod_dir_from_configured_and_launcher_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            mod_dir = tmp_dir / "ExanimaCoop"
            mod_dir.mkdir()
            (mod_dir / "Exanima Co-op.exe").write_bytes(b"MOCK")

            self.assertEqual(find_uemm_mod_dir(configured_mod_dir=str(mod_dir)), mod_dir.resolve())

            appdata = tmp_dir / "AppData"
            (appdata / "ExanimaCoop").mkdir(parents=True)
            (appdata / "ExanimaCoop" / "launcher.json").write_text(
                json.dumps({"mod_dir": str(mod_dir)}),
                encoding="utf-8",
            )
            self.assertEqual(
                find_uemm_mod_dir(configured_mod_dir=None, appdata=str(appdata)),
                mod_dir.resolve(),
            )

    def test_parse_semver_and_apply_update_preserves_user_config(self) -> None:
        self.assertGreater(parse_semver("v0.2.0"), parse_semver("0.1.9"))
        self.assertEqual(parse_semver("v1.0.0"), (1, 0, 0))

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            install_root = tmp_dir / "Rotulus"
            app_rotulus = install_root / "app" / "rotulus"
            bin_dir = install_root / "bin"
            app_rotulus.mkdir(parents=True)
            bin_dir.mkdir(parents=True)
            (app_rotulus / "__main__.py").write_text("# old\n", encoding="utf-8")
            (bin_dir / "rotulus_cli.py").write_text("# cli\n", encoding="utf-8")

            self.assertEqual(detect_install_root(app_rotulus / "updater.py"), install_root)

            user_cfg = tmp_dir / "UserConfig" / "config.toml"
            cfg = ControllerConfig()
            cfg.sticks.left.inner_deadzone = 0.22
            save_config(cfg, user_cfg)

            zip_path = tmp_dir / "release.zip"
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("Rotulus-main/rotulus/__init__.py", '__version__ = "0.2.0"\n')
                zf.writestr("Rotulus-main/rotulus/__main__.py", "# updated\n")
                zf.writestr("Rotulus-main/config/default_config.toml", "schema_version = 1\n")
                zf.writestr("Rotulus-main/README.md", "# Updated\n")
                zf.writestr("Rotulus-main/uninstall.ps1", "# updated uninstaller\n")

            info = UpdateInfo(
                update_available=True,
                current_version="0.1.0",
                latest_version="0.2.0",
                current_commit="aaa111",
                latest_commit="bbb222",
                download_url=zip_path.resolve().as_uri(),
                release_url="https://github.com/AdamLeger0/Rotulus",
                summary="Test release",
                source="release",
            )
            apply_update(info, install_root=install_root)

            self.assertEqual((app_rotulus / "__main__.py").read_text(encoding="utf-8"), "# updated\n")
            self.assertTrue((install_root / "uninstall.ps1").is_file())
            meta = read_installed_metadata(install_root)
            self.assertEqual(meta["version"], "0.2.0")
            self.assertEqual(meta["commit"], "bbb222")
            self.assertEqual(load_config(user_cfg).sticks.left.inner_deadzone, 0.22)

    def test_gui_hub_builds_all_tabs_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cfg_path = tmp_dir / "config.toml"
            hub_path = tmp_dir / "hub.json"
            app = RotulusHubApp(
                config_path=cfg_path,
                hub_state_path=hub_path,
                auto_check_updates=False,
                auto_start_sidecar=False,
            )
            try:
                app.root.withdraw()
                app.root.update_idletasks()
                self.assertEqual(set(app._tabs.keys()), {"play", "controller", "paths", "updates"})
                self.assertTrue(cfg_path.is_file())
            finally:
                app._on_close()

    def test_updater_stays_disabled_when_install_is_current(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            app = RotulusHubApp(
                config_path=tmp_dir / "config.toml",
                hub_state_path=tmp_dir / "hub.json",
                auto_check_updates=False,
                auto_start_sidecar=False,
            )
            try:
                app._apply_upd_btn.configure(state="normal")
                app._ui_queue.put(
                    (
                        "update_checked",
                        (
                            UpdateInfo(
                                update_available=False,
                                current_version="0.3.0",
                                latest_version="0.3.0",
                                current_commit="",
                                latest_commit="",
                                download_url="",
                                release_url="",
                                summary="Up to date",
                                source="release",
                            ),
                            None,
                            False,
                        ),
                    )
                )
                app._drain_ui_queue()
                self.assertEqual(app._apply_upd_btn["state"], "disabled")
            finally:
                app._on_close()


if __name__ == "__main__":
    unittest.main()
