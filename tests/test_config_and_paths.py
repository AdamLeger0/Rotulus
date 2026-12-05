from __future__ import annotations

import io
import json
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from dataclasses import asdict
from pathlib import Path

from rotulus.__main__ import main as cli_main
from rotulus.config import (
    ConfigValidationError,
    ControllerConfig,
    _serialize_toml,
    default_config_toml_text,
    ensure_default_config,
    load_config,
)
from rotulus.paths import is_unsafe_mod_payload_path, resolve_config_path, resolve_log_path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _validate_against_schema(node: object, schema: dict, root_schema: dict, path: str = "$") -> None:
    if "$ref" in schema:
        ref = schema["$ref"]
        assert ref.startswith("#/$defs/")
        target_name = ref.split("/", 2)[2]
        schema = root_schema["$defs"][target_name]

    expected_type = schema.get("type")
    if expected_type == "object":
        assert isinstance(node, dict), f"{path} expected object, got {type(node).__name__}"
        required = set(schema.get("required", []))
        missing = required - set(node.keys())
        assert not missing, f"{path} missing required keys: {sorted(missing)}"
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            extra = set(node.keys()) - set(props.keys())
            assert not extra, f"{path} has unexpected keys: {sorted(extra)}"
        for key, val in node.items():
            if key in props:
                _validate_against_schema(val, props[key], root_schema, f"{path}.{key}")
    elif expected_type == "array":
        assert isinstance(node, list), f"{path} expected array, got {type(node).__name__}"
        if "minItems" in schema:
            assert len(node) >= schema["minItems"], f"{path} length < minItems"
        item_schema = schema.get("items", {})
        for idx, item in enumerate(node):
            _validate_against_schema(item, item_schema, root_schema, f"{path}[{idx}]")
    elif expected_type == "string":
        assert isinstance(node, str), f"{path} expected str, got {type(node).__name__}"
        if "enum" in schema:
            assert node in schema["enum"], f"{path}={node!r} not in {schema['enum']}"
        if "minLength" in schema:
            assert len(node) >= schema["minLength"], f"{path} empty string"
    elif expected_type == "integer":
        assert isinstance(node, int) and not isinstance(node, bool), f"{path} expected int"
        if "const" in schema:
            assert node == schema["const"], f"{path} expected {schema['const']}"
        if "minimum" in schema:
            assert node >= schema["minimum"], f"{path} < minimum"
        if "maximum" in schema:
            assert node <= schema["maximum"], f"{path} > maximum"
    elif expected_type == "number":
        assert isinstance(node, (int, float)) and not isinstance(node, bool), f"{path} expected number"
        if "minimum" in schema:
            assert node >= schema["minimum"], f"{path} < minimum"
        if "maximum" in schema:
            assert node <= schema["maximum"], f"{path} > maximum"
    elif expected_type == "boolean":
        assert isinstance(node, bool), f"{path} expected bool"


class TestConfigAndPaths(unittest.TestCase):
    def test_config_path_priority(self) -> None:
        env = {
            "ROTULUS_CONFIG_PATH": "D:/Custom/rotulus.toml",
            "APPDATA": "C:/Users/Test/AppData/Roaming",
        }
        self.assertEqual(resolve_config_path("E:/Explicit/cfg.toml", env), Path("E:/Explicit/cfg.toml"))
        self.assertEqual(resolve_config_path(None, env), Path("D:/Custom/rotulus.toml"))
        self.assertEqual(
            resolve_config_path(None, {"APPDATA": "C:/Users/Test/AppData/Roaming"}),
            Path("C:/Users/Test/AppData/Roaming/ExanimaCoop/controller/config.toml"),
        )
        self.assertEqual(
            resolve_log_path(Path("C:/Users/Test/AppData/Roaming/ExanimaCoop/controller/config.toml")),
            Path("C:/Users/Test/AppData/Roaming/ExanimaCoop/controller/logs/rotulus.log"),
        )

    def test_unsafe_mod_payload_paths_blocked(self) -> None:
        self.assertTrue(is_unsafe_mod_payload_path(Path("C:/Mods/Coop/gui/game-files/config.toml")))
        self.assertTrue(is_unsafe_mod_payload_path(Path("C:/Games/Exanima/winmm.dll")))
        self.assertTrue(is_unsafe_mod_payload_path(Path("C:/Games/Exanima/exanima_coop.dll")))
        self.assertTrue(is_unsafe_mod_payload_path(Path("C:/Mods/Coop/gui/coop_launcher.dll")))
        self.assertFalse(is_unsafe_mod_payload_path(Path("C:/Users/Test/AppData/Roaming/ExanimaCoop/controller/config.toml")))

    def test_default_toml_matches_json_schema_and_loads(self) -> None:
        default_toml = REPO_ROOT / "config" / "default_config.toml"
        schema_path = REPO_ROOT / "config" / "controller.schema.json"

        raw_toml = tomllib.loads(default_toml.read_text(encoding="utf-8"))
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        _validate_against_schema(raw_toml, schema, schema)

        cfg = load_config(default_toml)
        self.assertEqual(cfg.schema_version, 1)
        self.assertEqual(cfg.timing.tick_rate_hz, 120)
        self.assertEqual(cfg.target.process_names, ["Exanima.exe"])

    def test_json_roundtrip_and_ensure_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cfg_path = tmp_dir / "ExanimaCoop" / "controller" / "config.toml"
            ensure_default_config(cfg_path)
            self.assertTrue(cfg_path.is_file())
            cfg = load_config(cfg_path)
            self.assertEqual(cfg.backend.driver, "auto")

            json_path = tmp_dir / "controller.json"
            raw = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
            raw["timing"]["tick_rate_hz"] = 144
            json_path.write_text(json.dumps(raw), encoding="utf-8")
            cfg_json = load_config(json_path)
            self.assertEqual(cfg_json.timing.tick_rate_hz, 144)

    def test_invalid_configs_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_path = Path(tmp) / "bad.toml"
            bad_path.write_text(
                """
schema_version = 1
[sticks.left]
inner_deadzone = 0.8
outer_deadzone = 0.5
[triggers.left]
press_threshold = 0.2
release_threshold = 0.4
[bindings.keys]
toggle_combat = "NOT_A_REAL_KEY"
[timing]
tick_rate_hz = 1000
""",
                encoding="utf-8",
            )
            with self.assertRaises(ConfigValidationError) as ctx:
                load_config(bad_path)
            msg = str(ctx.exception)
            self.assertIn("inner_deadzone", msg)
            self.assertIn("release_threshold", msg)
            self.assertIn("NOT_A_REAL_KEY", msg)
            self.assertIn("tick_rate_hz", msg)

    def test_packaged_default_config_matches_repo_and_loads(self) -> None:
        repo_default = REPO_ROOT / "config" / "default_config.toml"
        pkg_default = REPO_ROOT / "rotulus" / "default_config.toml"
        self.assertTrue(pkg_default.is_file())
        self.assertEqual(pkg_default.read_text(encoding="utf-8"), repo_default.read_text(encoding="utf-8"))

        text = default_config_toml_text()
        parsed = tomllib.loads(text)
        self.assertEqual(parsed["schema_version"], 1)
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg_path.write_text(text, encoding="utf-8")
            cfg = load_config(cfg_path)
            self.assertEqual(cfg.timing.tick_rate_hz, 120)

    def test_toml_serializer_fallback_roundtrips(self) -> None:
        serialized = _serialize_toml(asdict(ControllerConfig()))
        parsed = tomllib.loads(serialized)
        self.assertEqual(parsed["schema_version"], 1)
        self.assertIs(parsed["timing"]["high_res_timer"], True)
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "fallback.toml"
            cfg_path.write_text(serialized, encoding="utf-8")
            cfg = load_config(cfg_path)
            self.assertEqual(cfg, ControllerConfig())

    def test_cli_version_flag(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            with self.assertRaises(SystemExit) as ctx:
                cli_main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("rotulus 0.2.0", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
