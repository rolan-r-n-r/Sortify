"""Regression tests for T-1.1: atomic non-overwriting file move, copy, and rename."""

import errno
import shutil
import sqlite3
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.config_manager import ConfigManager
from core.file_operations import FileOperations
from core.history import HistoryManager


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    """Provide isolated data/config/home directories and a clean HistoryManager."""
    data_dir = tmp_path / "app_data"
    data_dir.mkdir()
    db_path = data_dir / "history.db"

    # Pre-create schema matching main.py
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            file_name TEXT NOT NULL,
            original_path TEXT NOT NULL,
            new_path TEXT NOT NULL,
            file_size INTEGER,
            operation_type TEXT,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
            status TEXT DEFAULT 'success',
            session_id TEXT
        )
        """
    )
    conn.commit()
    conn.close()

    # Isolate HistoryManager singleton to tmp_path
    old_instance = HistoryManager._instance
    old_pid = HistoryManager._owner_pid
    HistoryManager._instance = None
    HistoryManager._owner_pid = None
    monkeypatch.setattr("core.history.get_data_dir", lambda: data_dir)

    hm = HistoryManager()
    cm = ConfigManager(config_file=tmp_path / "config" / "config.json")

    yield tmp_path, hm, cm

    hm.close()
    HistoryManager._instance = old_instance
    HistoryManager._owner_pid = old_pid


def test_move_file_does_not_overwrite_existing_different_file(isolated_env):
    tmp_path, hm, cm = isolated_env
    src1 = tmp_path / "src1"
    src2 = tmp_path / "src2"
    dest_base = tmp_path / "dest"
    src1.mkdir()
    src2.mkdir()
    dest_base.mkdir()

    f1 = src1 / "report.txt"
    f2 = src2 / "report.txt"
    f1.write_text("first version", encoding="utf-8")
    f2.write_text("second version - different content", encoding="utf-8")

    fo = FileOperations(
        base_path=dest_base,
        folder_name="Organized",
        skip_confirmations=True,
        allowed_dirs=[src1, src2],
        config_manager=cm,
        history_manager=hm,
    )

    p1 = fo.move_file(f1, "documents/text", skip_confirmation=True)
    p2 = fo.move_file(f2, "documents/text", skip_confirmation=True)

    assert p1 is not None and p1.exists()
    assert p2 is not None and p2.exists()
    assert p1 != p2
    assert p1.read_text(encoding="utf-8") == "first version"
    assert p2.read_text(encoding="utf-8") == "second version - different content"
    assert p2.name == "report_1.txt"


def test_copy_file_does_not_overwrite_existing_different_file(isolated_env):
    tmp_path, hm, cm = isolated_env
    src1 = tmp_path / "src1"
    src2 = tmp_path / "src2"
    dest_base = tmp_path / "dest"
    src1.mkdir()
    src2.mkdir()
    dest_base.mkdir()

    f1 = src1 / "notes.txt"
    f2 = src2 / "notes.txt"
    f1.write_text("alpha", encoding="utf-8")
    f2.write_text("beta", encoding="utf-8")

    fo = FileOperations(
        base_path=dest_base,
        folder_name="Organized",
        skip_confirmations=True,
        allowed_dirs=[src1, src2],
        config_manager=cm,
        history_manager=hm,
    )

    p1 = fo.copy_file(f1, "documents/text")
    p2 = fo.copy_file(f2, "documents/text")

    assert p1 != p2
    assert p1.read_text(encoding="utf-8") == "alpha"
    assert p2.read_text(encoding="utf-8") == "beta"
    assert f1.exists() and f2.exists()


def test_move_file_insufficient_disk_space_cleans_up_and_keeps_source(isolated_env):
    tmp_path, hm, cm = isolated_env
    src = tmp_path / "src"
    dest_base = tmp_path / "dest"
    src.mkdir()
    dest_base.mkdir()

    f = src / "big.bin"
    f.write_bytes(b"1234567890")

    fo = FileOperations(
        base_path=dest_base,
        folder_name="Organized",
        skip_confirmations=True,
        allowed_dirs=[src],
        config_manager=cm,
        history_manager=hm,
    )

    fake_usage = shutil._ntuple_diskusage(total=100, used=99, free=1)
    with patch("os.replace", side_effect=OSError(errno.EXDEV, "Cross-device")), \
         patch("shutil.disk_usage", return_value=fake_usage):
        with pytest.raises(OSError, match="Not enough disk space"):
            fo.move_file(f, "misc/other", skip_confirmation=True)

    # Source must still exist and no orphan file left in destination
    assert f.exists()
    dest_folder = dest_base / "Organized" / "misc" / "other"
    assert not (dest_folder / "big.bin").exists()


def test_rename_file_without_sequence_refuses_overwrite(isolated_env):
    tmp_path, hm, cm = isolated_env
    work = tmp_path / "work"
    dest_base = tmp_path / "dest"
    work.mkdir()
    dest_base.mkdir()

    existing = work / "target.txt"
    source = work / "source.txt"
    existing.write_text("keep me", encoding="utf-8")
    source.write_text("source content", encoding="utf-8")

    fo = FileOperations(
        base_path=dest_base,
        folder_name="Organized",
        skip_confirmations=True,
        allowed_dirs=[work],
        config_manager=cm,
        history_manager=hm,
    )

    with pytest.raises(FileExistsError):
        fo.rename_file(source, new_name="target", options={"add_sequence": False})

    assert existing.read_text(encoding="utf-8") == "keep me"
    assert source.read_text(encoding="utf-8") == "source content"


def test_dry_run_preview_detects_planned_collisions(isolated_env):
    tmp_path, hm, cm = isolated_env
    src1 = tmp_path / "src1"
    src2 = tmp_path / "src2"
    src1.mkdir()
    src2.mkdir()
    f1 = src1 / "dup.txt"
    f2 = src2 / "dup.txt"
    f1.write_text("one", encoding="utf-8")
    f2.write_text("two", encoding="utf-8")

    fo = FileOperations(
        base_path=tmp_path / "dest",
        folder_name="Organized",
        dry_run=True,
        allowed_dirs=[src1, src2],
        config_manager=cm,
        history_manager=hm,
    )

    p1 = fo.move_file(f1, "documents/text", skip_confirmation=True)
    p2 = fo.move_file(f2, "documents/text", skip_confirmation=True)
    assert p1.name == "dup.txt"
    assert p2.name == "dup_1.txt"
