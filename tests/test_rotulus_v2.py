from __future__ import annotations

import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path

from rotulus.deploy import (
    find_dist_game_files,
    find_uemm_mod_dir,
    inspect_game_install,
    install_mod,
    is_rotulus_proxy_dll,
    uninstall_mod,
)
from rotulus.gui import RotulusManagerApp
from rotulus.hub_state import HubState, load_hub_state, save_hub_state
from rotulus.ini_config import (
    IniConfig,
    ensure_default_ini_config,
    load_ini_config,
    normalize_output_label,
    save_ini_config,
)
from rotulus.steam import parse_libraryfolders_vdf
from rotulus.updater import UpdateInfo, apply_update, detect_install_root, parse_semver, read_installed_metadata

REPO_ROOT = Path(__file__).resolve().parent.parent


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestRotulusV2(unittest.TestCase):
    def test_dist_game_files_present_and_marked(self) -> None:
        gf = find_dist_game_files()
        self.assertIsNotNone(gf)
        assert gf is not None
        self.assertTrue((gf / "opengl32.dll").is_file())
        self.assertTrue(is_rotulus_proxy_dll(gf / "opengl32.dll"))
        self.assertTrue((gf / "mods" / "rotulus" / "rotulus_controller.dll").is_file())
        self.assertTrue((gf / "mods" / "rotulus" / "SDL2.dll").is_file())

    def test_install_and_uninstall_preserves_uemm_and_blocks_foreign_opengl32(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            game_dir = Path(tmp) / "Exanima"
            game_dir.mkdir()
            (game_dir / "Exanima.exe").write_bytes(b"MOCK_EXANIMA")

            # Simulate UEMM installed in the same Exanima directory
            winmm = game_dir / "winmm.dll"
            coop_dll = game_dir / "exanima_coop.dll"
            winmm.write_bytes(b"UEMM_WINMM_PROXY")
            coop_dll.write_bytes(b"UEMM_COOP_RUNTIME")
            winmm_hash = _sha256(winmm)
            coop_hash = _sha256(coop_dll)

            st = install_mod(game_dir)
            self.assertTrue(st.rotulus_installed)
            self.assertTrue(st.uemm_winmm_present)
            self.assertTrue(st.uemm_coop_present)
            self.assertFalse(st.foreign_opengl32_present)
            self.assertEqual(_sha256(winmm), winmm_hash)
            self.assertEqual(_sha256(coop_dll), coop_hash)

            # Uninstall removes only Rotulus and keeps UEMM 100% untouched
            st_after = uninstall_mod(game_dir)
            self.assertFalse(st_after.rotulus_installed)
            self.assertFalse((game_dir / "opengl32.dll").exists())
            self.assertFalse((game_dir / "mods" / "rotulus").exists())
            self.assertEqual(_sha256(winmm), winmm_hash)
            self.assertEqual(_sha256(coop_dll), coop_hash)

            # Foreign opengl32.dll (e.g. ReShade) must be refused and never deleted
            foreign = game_dir / "opengl32.dll"
            foreign.write_bytes(b"MZ" + b"\x00" * 512)
            st_foreign = inspect_game_install(game_dir)
            self.assertTrue(st_foreign.foreign_opengl32_present)
            with self.assertRaises(RuntimeError):
                install_mod(game_dir)
            uninstall_mod(game_dir)
            self.assertTrue(foreign.is_file())

    def test_ini_config_roundtrip_and_anvil_numeric_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ini_path = Path(tmp) / "rotulus.ini"
            ensure_default_ini_config(ini_path)
            cfg = load_ini_config(ini_path)
            self.assertEqual(cfg.backend, 0)
            self.assertEqual(cfg.bindings["RightTrigger"], "MOUSE_LEFT")
            self.assertEqual(cfg.bindings["West"], "TAB")
            self.assertEqual(cfg.modes["West"], 1)

            cfg.backend = 2
            cfg.cursor_speed = 1100.0
            cfg.invert_y = True
            cfg.bindings["South"] = "F"
            cfg.modes["South"] = 2
            save_ini_config(cfg, ini_path)

            reloaded = load_ini_config(ini_path)
            self.assertEqual(reloaded.backend, 2)
            self.assertEqual(reloaded.cursor_speed, 1100.0)
            self.assertTrue(reloaded.invert_y)
            self.assertEqual(reloaded.bindings["South"], "F")
            self.assertEqual(reloaded.modes["South"], 2)

            self.assertEqual(normalize_output_label("256"), "MOUSE_LEFT")
            self.assertEqual(normalize_output_label("257"), "MOUSE_RIGHT")
            self.assertEqual(normalize_output_label("87"), "W")
            self.assertEqual(normalize_output_label("9"), "9")

    def test_hub_state_and_vdf_and_uemm_discovery(self) -> None:
        vdf = r'"libraryfolders" { "0" { "path" "D:\\SteamLibrary" } }'
        self.assertEqual(parse_libraryfolders_vdf(vdf), [Path(r"D:\SteamLibrary")])

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            state_path = tmp_dir / "hub.json"
            st = HubState(manual_steam_game_dir=r"D:\Exanima", manual_mod_dir=r"D:\UEMM", auto_check_updates=False)
            save_hub_state(st, state_path)
            self.assertEqual(load_hub_state(state_path), st)

            uemm = tmp_dir / "Exanima Multiplayer"
            uemm.mkdir()
            (uemm / "Exanima Co-op.exe").write_bytes(b"MOCK")
            self.assertEqual(find_uemm_mod_dir(configured_mod_dir=str(uemm)), uemm.resolve())

    def test_updater_applies_update_and_preserves_ini(self) -> None:
        self.assertGreater(parse_semver("v2.1.0"), parse_semver("2.0.0"))
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            install_root = tmp_dir / "Rotulus"
            app_rot = install_root / "app" / "rotulus"
            bin_dir = install_root / "bin"
            app_rot.mkdir(parents=True)
            bin_dir.mkdir(parents=True)
            (app_rot / "__main__.py").write_text("# old\n", encoding="utf-8")
            (bin_dir / "rotulus_cli.py").write_text("# cli\n", encoding="utf-8")
            self.assertEqual(detect_install_root(app_rot / "updater.py"), install_root)

            ini_path = tmp_dir / "UserCfg" / "rotulus.ini"
            cfg = IniConfig()
            cfg.cursor_speed = 1350.0
            save_ini_config(cfg, ini_path)

            zip_path = tmp_dir / "update.zip"
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("Rotulus-main/rotulus/__init__.py", '__version__ = "2.1.0"\n')
                zf.writestr("Rotulus-main/rotulus/__main__.py", "# new\n")
                zf.writestr("Rotulus-main/dist/game-files/opengl32.dll", "MOCK_GL")
                zf.writestr("Rotulus-main/uninstall.ps1", "# new uninstaller\n")

            info = UpdateInfo(
                update_available=True,
                current_version="2.0.0",
                latest_version="2.1.0",
                current_commit="111",
                latest_commit="222",
                download_url=zip_path.resolve().as_uri(),
                release_url="https://github.com/AdamLeger0/Rotulus",
                summary="Test update",
                source="release",
            )
            apply_update(info, install_root=install_root)

            self.assertEqual((app_rot / "__main__.py").read_text(encoding="utf-8"), "# new\n")
            self.assertTrue((install_root / "game-files" / "opengl32.dll").is_file())
            self.assertEqual(read_installed_metadata(install_root)["version"], "2.1.0")
            self.assertEqual(load_ini_config(ini_path).cursor_speed, 1350.0)

    def test_manager_gui_builds_all_tabs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            app = RotulusManagerApp(
                config_path=tmp_dir / "rotulus.ini",
                hub_state_path=tmp_dir / "hub.json",
                auto_check_updates=False,
            )
            try:
                app.root.withdraw()
                app.root.update_idletasks()
                self.assertEqual(set(app._tabs.keys()), {"hub", "controller", "updates"})
                self.assertTrue((tmp_dir / "rotulus.ini").is_file())
            finally:
                app._on_close()


if __name__ == "__main__":
    unittest.main()
