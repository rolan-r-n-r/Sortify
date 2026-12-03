"""Regression tests for T-2.1 (OS paths), T-1.7 (private permissions), and T-2.2 (Qt decoupling)."""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import core.paths as paths_mod


def test_cross_platform_app_data_root_not_hardcoded_appdata(tmp_path, monkeypatch):
    monkeypatch.delenv("SORTIFY_DATA_DIR", raising=False)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))

    monkeypatch.setattr(sys, "platform", "darwin")
    assert paths_mod.get_app_data_root() == tmp_path / "Library" / "Application Support" / "Sortify"

    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    assert paths_mod.get_app_data_root() == tmp_path / ".local" / "share" / "sortify"

    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setattr(sys, "platform", "win32")
    assert paths_mod.get_app_data_root() == tmp_path / "Roaming" / "Sortify"


def test_log_file_uses_app_data_root(tmp_path, monkeypatch):
    monkeypatch.delenv("SORTIFY_DATA_DIR", raising=False)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setattr(sys, "platform", "linux")
    assert paths_mod.get_log_file() == tmp_path / ".local" / "share" / "sortify" / "debug.log"


def test_no_everyone_or_world_writable_permissions_in_code():
    root = Path(__file__).parent.parent
    for rel in ["main.py", "core/history.py", "build_tools/build.py"]:
        text = (root / rel).read_text(encoding="utf-8")
        assert "Everyone:F" not in text, f"Everyone:F still present in {rel}"
        assert "0o666" not in text, f"0o666 still present in {rel}"
        assert "0o777" not in text, f"0o777 still present in {rel}"


def test_core_modules_import_without_pyqt6():
    """T-2.2: core.file_operations and core.safety_manager must not require PyQt6 at import time."""
    import subprocess
    root = str(Path(__file__).parent.parent)
    code = (
        "import sys; "
        "sys.modules['PyQt6'] = None; "
        "sys.modules['PyQt6.QtWidgets'] = None; "
        "from core.safety_manager import SafetyManager; "
        "from core.file_operations import FileOperations; "
        "assert SafetyManager is not None and FileOperations is not None"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=root,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
