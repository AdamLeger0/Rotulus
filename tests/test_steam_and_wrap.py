from __future__ import annotations

import io
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from rotulus.__main__ import main as cli_main
from rotulus.config import ConfigValidationError
from rotulus.single_instance import SingleInstanceGuard, is_another_instance_running
from rotulus.steam import (
    build_steam_launch_option,
    find_steam_exanima_dir,
    inspect_steam_game_dir,
    parse_libraryfolders_vdf,
)


class TestSteamAndWrap(unittest.TestCase):
    def test_parse_libraryfolders_vdf_modern_and_legacy(self) -> None:
        vdf = r'''
"libraryfolders"
{
    "0"
    {
        "path"        "C:\\Program Files (x86)\\Steam"
    }
    "1"
    {
        "path"        "D:\\SteamLibrary"
    }
    "2"        "E:\\LegacySteam"
    "3"        "D:\\SteamLibrary"
}
'''
        roots = parse_libraryfolders_vdf(vdf)
        self.assertEqual(
            roots,
            [
                Path(r"C:\Program Files (x86)\Steam"),
                Path(r"D:\SteamLibrary"),
                Path(r"E:\LegacySteam"),
            ],
        )

    def test_find_and_inspect_steam_game_dir_vanilla_and_uemm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            steam_root = Path(tmp) / "Steam"
            lib2 = Path(tmp) / "GamesLib"
            (steam_root / "steamapps").mkdir(parents=True)
            vdf_path = steam_root / "steamapps" / "libraryfolders.vdf"
            escaped_lib2 = str(lib2).replace("\\", "\\\\")
            vdf_path.write_text(
                f'"libraryfolders"\n{{\n  "0" {{ "path" "{escaped_lib2}" }}\n}}\n',
                encoding="utf-8",
            )

            game_dir = lib2 / "steamapps" / "common" / "Exanima"
            game_dir.mkdir(parents=True)
            (game_dir / "Exanima.exe").write_bytes(b"MOCK_EXANIMA")

            found = find_steam_exanima_dir(steam_root=steam_root)
            self.assertEqual(found, game_dir)

            vanilla_report = inspect_steam_game_dir(game_dir)
            self.assertTrue(vanilla_report.exanima_exe_present)
            self.assertFalse(vanilla_report.uemm_active)

            (game_dir / "winmm.dll").write_bytes(b"MOCK_WINMM")
            (game_dir / "exanima_coop.dll").write_bytes(b"MOCK_COOP")
            uemm_report = inspect_steam_game_dir(game_dir)
            self.assertTrue(uemm_report.uemm_winmm_installed)
            self.assertTrue(uemm_report.uemm_coop_dll_installed)
            self.assertTrue(uemm_report.uemm_active)

    def test_build_steam_launch_option_prefers_pythonw_and_quotes_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            py_dir = tmp_dir / "Python Path"
            py_dir.mkdir()
            py_exe = py_dir / "python.exe"
            pyw_exe = py_dir / "pythonw.exe"
            py_exe.write_bytes(b"")
            pyw_exe.write_bytes(b"")
            cli_script = tmp_dir / "App Dir" / "rotulus_cli.py"
            cli_script.parent.mkdir()
            cli_script.write_text("", encoding="utf-8")

            opt = build_steam_launch_option(python_exe=py_exe, cli_script=cli_script)
            self.assertEqual(opt, f'"{pyw_exe.resolve()}" "{cli_script.resolve()}" wrap -- %command%')

    def test_single_instance_guard_blocks_duplicate_and_releases(self) -> None:
        mutex_name = f"Local\\RotulusTest_{uuid.uuid4().hex}"
        g1 = SingleInstanceGuard(mutex_name)
        g2 = SingleInstanceGuard(mutex_name)
        try:
            self.assertTrue(g1.acquire())
            if sys.platform == "win32":
                self.assertTrue(is_another_instance_running(mutex_name))
                self.assertFalse(g2.acquire())
        finally:
            g2.release()
            g1.release()

        self.assertFalse(is_another_instance_running(mutex_name))
        g3 = SingleInstanceGuard(mutex_name)
        try:
            self.assertTrue(g3.acquire())
        finally:
            g3.release()

    def test_wrap_forwards_args_preserves_exit_code_and_handles_held_mutex(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cfg_path = tmp_dir / "config.toml"
            out_file = tmp_dir / "args.txt"
            mutex_name = f"Local\\RotulusWrapTest_{uuid.uuid4().hex}"

            env = dict(os.environ)
            env["ROTULUS_CONFIG_PATH"] = str(cfg_path)

            child_code = (
                "import sys; from pathlib import Path; "
                f"Path(r'{out_file}').write_text('|'.join(sys.argv[1:]), encoding='utf-8'); "
                "sys.exit(int(sys.argv[1]))"
            )

            # 1. Non-zero exit code + Steam join args forwarded verbatim
            res = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "rotulus",
                    "wrap",
                    "--dry-run",
                    "--backend",
                    "noop",
                    "--mutex-name",
                    mutex_name,
                    "--",
                    sys.executable,
                    "-c",
                    child_code,
                    "7",
                    "+connect_lobby",
                    "987654321",
                ],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 7, msg=res.stderr)
            self.assertEqual(out_file.read_text(encoding="utf-8"), "7|+connect_lobby|987654321")

            # 2. Mutex already held by background sidecar -> wrap still launches child and returns 0
            out_file.unlink()
            with SingleInstanceGuard(mutex_name) as acquired:
                self.assertTrue(acquired)
                res2 = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "rotulus",
                        "wrap",
                        "--dry-run",
                        "--backend",
                        "noop",
                        "--mutex-name",
                        mutex_name,
                        "--",
                        sys.executable,
                        "-c",
                        child_code,
                        "0",
                        "+connect_lobby",
                        "111222333",
                    ],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
            self.assertEqual(res2.returncode, 0, msg=res2.stderr)
            self.assertEqual(out_file.read_text(encoding="utf-8"), "0|+connect_lobby|111222333")

    def test_cli_steam_launch_option_output(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["steam-launch-option"])
        self.assertEqual(rc, 0)
        self.assertTrue(buf.getvalue().strip().endswith("wrap -- %command%"))

    def test_launch_coop_rejects_invalid_config_before_launching(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config_path.write_text(
                "[sticks.left]\ninner_deadzone = 0.8\nouter_deadzone = 0.5\n",
                encoding="utf-8",
            )
            stderr = io.StringIO()
            with redirect_stderr(stderr), patch(
                "rotulus.__main__.launch_coop_launcher"
            ) as launch_coop:
                result = cli_main(
                    [
                        "launch-coop",
                        "--mod-dir",
                        tmp,
                        "--config",
                        str(config_path),
                    ]
                )

        self.assertEqual(result, 2)
        self.assertIn("inner_deadzone", stderr.getvalue())
        launch_coop.assert_not_called()


if __name__ == "__main__":
    unittest.main()
