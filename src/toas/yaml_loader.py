from __future__ import annotations

from typing import Any

import yaml

_SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def safe_load_yaml(text: str) -> Any:
    """Parse YAML using LibYAML's CSafeLoader when available, else SafeLoader."""
    return yaml.load(text, Loader=_SAFE_LOADER)
