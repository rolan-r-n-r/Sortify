"""Shared pytest fixtures ensuring complete filesystem and database isolation."""

import os
import sys
from pathlib import Path

# Pre-warm PyTorch DLLs before any test module imports PyQt6 on Windows
try:
    import torch  # noqa: F401
except Exception:
    pass

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.history import HistoryManager


@pytest.fixture(autouse=True)
def _isolate_sortify_dirs(tmp_path, monkeypatch):
    """Isolate Sortify runtime data/config directories for every test."""
    data_dir = tmp_path / "sortify_data"
    config_dir = tmp_path / "sortify_config"
    data_dir.mkdir(parents=True, exist_ok=True)
    config_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("SORTIFY_DATA_DIR", str(data_dir))
    monkeypatch.setenv("SORTIFY_CONFIG_DIR", str(config_dir))

    old_instance = HistoryManager._instance
    old_pid = HistoryManager._owner_pid
    HistoryManager._instance = None
    HistoryManager._owner_pid = None

    yield

    if HistoryManager._instance is not None:
        try:
            HistoryManager._instance.close()
        except Exception:
            pass
    HistoryManager._instance = old_instance
    HistoryManager._owner_pid = old_pid
