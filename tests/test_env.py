"""Report the Python environment: versions and whether required packages import."""
import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))

import importlib
import platform
import sys

print(f"python {sys.version.split()[0]} on {platform.platform()}")
for name in ("yaml", "webview", "winpty"):
    try:
        module = importlib.import_module(name)
        print(f"{name}: ok {getattr(module, '__version__', '')}")
    except Exception as exc:
        print(f"{name}: MISSING ({exc})")
