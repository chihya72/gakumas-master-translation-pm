"""Locate the public compiler and the optional installed client test adapter."""
import os
from pathlib import Path


def locations(root):
    wheel = Path(os.environ.get("GKMS_WHEEL_ROOT", r"D:\chinosk6\gkms-local-wheel")).resolve()
    configured = os.environ.get("GKMS_CORE_ROOT")
    options = [Path(configured)] if configured else [
        root.parent / "GKMSMainWheel", wheel / "upstream" / "GKMSMainWheel"]
    core = next((path.resolve() for path in options
                 if (path / "solver" / "tools" / "solver_update.py").is_file()), None)
    adapter = (wheel / "tools" / "solver_integration.py").is_file()
    return core, wheel if adapter else None
