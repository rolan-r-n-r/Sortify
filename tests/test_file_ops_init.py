"""Pytest suite for FileOperations initialization and dependency injection."""

import importlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.file_operations import FileOperations
from core.history import HistoryManager


def test_fail_fast_on_none_values():
    with pytest.raises(ValueError, match="base_path and folder_name are required"):
        FileOperations(base_path=None, folder_name=None, dry_run=False)


def test_dry_run_accepts_none(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    file_ops = FileOperations(base_path=None, folder_name=None, dry_run=True)
    expected_path = tmp_path / "Documents" / "Organized Files"
    assert file_ops.base_dir == expected_path


def test_valid_parameters(tmp_path):
    file_ops = FileOperations(base_path=tmp_path, folder_name="TestOrg", dry_run=False)
    assert file_ops.base_dir.exists()


def test_partial_none_values(tmp_path):
    with pytest.raises(ValueError):
        FileOperations(base_path=str(tmp_path), folder_name=None, dry_run=False)


def test_dependency_injection_history_manager(tmp_path):
    hm = HistoryManager()
    file_ops = FileOperations(
        base_path=tmp_path,
        folder_name="TestOrg",
        history_manager=hm,
    )
    assert file_ops.history is hm


def test_no_circular_import():
    import subprocess
    root = str(Path(__file__).parent.parent)
    result = subprocess.run(
        [sys.executable, "-c", "import core.file_operations as m; assert hasattr(m, 'FileOperations')"],
        cwd=root,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
