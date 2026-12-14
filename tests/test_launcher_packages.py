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


def test_pypi_launcher_runs_the_installer_from_a_private_folder(monkeypatch, tmp_path):
    import importlib.util
    import os
    import stat
    import sys

    spec = importlib.util.spec_from_file_location(
        "trumanbox_launcher", ROOT / "packaging/pypi/src/trumanbox_launcher/__init__.py")
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"#!/bin/sh\n"

    monkeypatch.setattr(launcher.urllib.request, "urlopen", lambda url, timeout: Resp())
    monkeypatch.setattr(launcher.tempfile, "tempdir", str(tmp_path))
    seen = {}

    def call(cmd):
        path = Path(cmd[-2] if sys.platform == "win32" else cmd[1])
        seen["dir"] = path.parent
        seen["mode"] = stat.S_IMODE(os.stat(path.parent).st_mode)
        return 0

    monkeypatch.setattr(launcher.subprocess, "call", call)
    assert launcher.install(["--help"]) == 0
    assert seen["dir"] != tmp_path and seen["dir"].parent == tmp_path, "its own folder, not the shared temp dir"
    assert seen["mode"] == 0o700
    assert not seen["dir"].exists(), "cleaned up after"
