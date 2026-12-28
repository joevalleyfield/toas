from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

_VIM_TESTS_DIR = Path(__file__).resolve().parent / "vim"


def load_vim_driver(script_name: str) -> ModuleType:
    vim_dir = str(_VIM_TESTS_DIR)
    if vim_dir not in sys.path:
        sys.path.insert(0, vim_dir)
    module_name = f"_toas_vim_driver_{Path(script_name).stem}"
    existing = sys.modules.get(module_name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(module_name, _VIM_TESTS_DIR / script_name)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    spec.loader.exec_module(mod)
    return mod
