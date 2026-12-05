"""Rotulus: Out-of-process controller support for Exanima and Veliathon/UnofficialExanimaMPMod."""

from __future__ import annotations

from rotulus.config import ConfigValidationError, ControllerConfig, ensure_default_config, load_config
from rotulus.paths import is_unsafe_mod_payload_path, resolve_config_path, resolve_log_path
from rotulus.types import Button, ControlMode, GamepadState, ROTULUS_EXTRA_INFO, WindowInfo

__version__ = "0.2.0"

__all__ = [
    "__version__",
    "Button",
    "ConfigValidationError",
    "ControlMode",
    "ControllerConfig",
    "GamepadState",
    "ROTULUS_EXTRA_INFO",
    "WindowInfo",
    "ensure_default_config",
    "is_unsafe_mod_payload_path",
    "load_config",
    "resolve_config_path",
    "resolve_log_path",
]
