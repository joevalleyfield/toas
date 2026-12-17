"""Loaders and source helpers for packaged baseline configuration assets."""
from __future__ import annotations

from typing import Any

import tomllib

from .assets.loader import load_packaged_asset

DEFAULT_CONFIG_ASSET_SOURCE = "asset:defaults.toml"


def load_default_config_nested() -> dict[str, Any]:
    """Load the packaged baseline configuration asset as a nested dict."""
    return tomllib.loads(load_packaged_asset("config", "defaults", suffix=".toml").content)


def default_asset_has_key(defaults_nested: dict[str, Any], dotted_key: str) -> bool:
    """Return True when the packaged baseline asset explicitly supplies ``dotted_key``."""
    lookup = "shell.allowed_commands" if dotted_key == "shell.allowed" else dotted_key
    current: object = defaults_nested
    for part in lookup.split("."):
        if not isinstance(current, dict) or part not in current:
            return False
        current = current[part]
    return True
