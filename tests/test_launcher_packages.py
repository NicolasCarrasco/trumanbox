"""The PyPI and npm launchers carry the same version as TrumanBox itself."""

import json
import re
from pathlib import Path

import trumanbox

ROOT = Path(__file__).resolve().parent.parent


def test_launcher_versions_match():
    py = (ROOT / "packaging/pypi/src/trumanbox_launcher/__init__.py").read_text()
    assert re.search(r'__version__ = "([^"]+)"', py).group(1) == trumanbox.__version__
    npm = json.loads((ROOT / "packaging/npm/package.json").read_text())
    assert npm["version"] == trumanbox.__version__
