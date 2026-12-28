from __future__ import annotations

from typing import TYPE_CHECKING, Any

import yaml

if TYPE_CHECKING:  # pragma: no cover
    from yaml import SafeDumper as SAFE_DUMPER
else:
    SAFE_DUMPER = getattr(yaml, "CSafeDumper", yaml.SafeDumper)

_SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def safe_load_yaml(text: str) -> Any:
    """Parse YAML using LibYAML's CSafeLoader when available, else SafeLoader."""
    return yaml.load(text, Loader=_SAFE_LOADER)


def safe_dump_yaml(data: Any, **kwargs: Any) -> str:
    """Serialize YAML using LibYAML's CSafeDumper when available, else SafeDumper."""
    return yaml.dump(data, Dumper=SAFE_DUMPER, **kwargs)
