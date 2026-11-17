"""Application data root for both an editable checkout and an installed wheel."""

import os
from pathlib import Path


def project_root():
    configured = os.environ.get("HUNTER_HOME")
    if configured:
        path = Path(configured)
        if not path.is_absolute():
            raise ValueError("HUNTER_HOME must be absolute")
        return path.resolve()
    checkout = Path(__file__).resolve().parents[2]
    return checkout if (checkout / "pyproject.toml").is_file() else Path.cwd()
