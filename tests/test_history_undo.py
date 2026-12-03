"""Regression tests for T-1.2 and T-1.3: history status, ordering, and safe undo/rollback."""

import errno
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
def isolated_history(tmp_path, monkeypatch):
    data_dir = tmp_path / "app_data"
    data_dir.mkdir()
    db_path = data_dir / "history.db"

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


def test_failed_and_copy_operations_not_returned_as_undoable(isolated_history):
    tmp_path, hm, cm = isolated_history
    src = tmp_path / "src"
    dest_base = tmp_path / "dest"
    src.mkdir()
    dest_base.mkdir()

    real_file = src / "good.txt"
    real_file.write_text("hello", encoding="utf-8")

    fo = FileOperations(
        base_path=dest_base,
        folder_name="Organized",
        skip_confirmations=True,
        allowed_dirs=[src],
        config_manager=cm,
        history_manager=hm,
    )

    # Copy should not appear in undoable move/rename list
    copied = fo.copy_file(real_file, "documents/text")
    assert copied.exists()

    # Failed move (nonexistent source) should log status='failed'
    with pytest.raises(FileNotFoundError):
        fo.move_file(src / "missing.txt", "documents/text", skip_confirmation=True)

    undoable = hm.get_operations_with_id(limit=20)
    assert undoable == []

    # Direct undo_operation_by_id on a copy record must refuse
    copy_row = hm.db_manager.execute_query(
        "SELECT id FROM history WHERE operation_type = 'copy'",
        fetch_mode="one",
    )
    assert copy_row is not None
    ok, msg = hm.undo_operation_by_id(copy_row[0])
    assert ok is False
    assert "copy" in msg.lower()


def test_undo_operation_by_id_refuses_to_overwrite_existing_original(isolated_history):
    tmp_path, hm, cm = isolated_history
    src = tmp_path / "src"
    dest_base = tmp_path / "dest"
    src.mkdir()
    dest_base.mkdir()

    orig = src / "doc.txt"
    orig.write_text("original content", encoding="utf-8")

    fo = FileOperations(
        base_path=dest_base,
        folder_name="Organized",
        skip_confirmations=True,
        allowed_dirs=[src],
        config_manager=cm,
        history_manager=hm,
    )

    moved = fo.move_file(orig, "documents/text", skip_confirmation=True)
    assert moved.exists() and not orig.exists()

    # Simulate a new file created at original path before undo
    orig.write_text("new important file", encoding="utf-8")

    ops = hm.get_operations_with_id(limit=10)
    assert len(ops) == 1
    ok, msg = hm.undo_operation_by_id(ops[0]["id"])

    assert ok is False
    assert "occupied" in msg.lower()
    assert orig.read_text(encoding="utf-8") == "new important file"
    assert moved.read_text(encoding="utf-8") == "original content"


def test_undo_last_operation_orders_subsecond_moves_deterministically(isolated_history):
    tmp_path, hm, cm = isolated_history
    src = tmp_path / "src"
    dest_base = tmp_path / "dest"
    src.mkdir()
    dest_base.mkdir()

    f1 = src / "first.txt"
    f2 = src / "second.txt"
    f1.write_text("1", encoding="utf-8")
    f2.write_text("2", encoding="utf-8")

    fo = FileOperations(
        base_path=dest_base,
        folder_name="Organized",
        skip_confirmations=True,
        allowed_dirs=[src],
        config_manager=cm,
        history_manager=hm,
    )

    fo.move_file(f1, "documents/text", skip_confirmation=True)
    fo.move_file(f2, "documents/text", skip_confirmation=True)

    # Force identical 1-second timestamps to simulate rapid batch
    hm.db_manager.execute_query(
        "UPDATE history SET timestamp = '2026-01-01 12:00:00'",
        fetch_mode="none",
    )

    ok1, _ = hm.undo_last_operation()
    assert ok1 is True
    assert f2.exists()
    assert not f1.exists()

    ok2, _ = hm.undo_last_operation()
    assert ok2 is True
    assert f1.exists()


def test_undo_operation_by_id_works_when_os_rename_raises_exdev(isolated_history):
    tmp_path, hm, cm = isolated_history
    src = tmp_path / "src"
    dest_base = tmp_path / "dest"
    src.mkdir()
    dest_base.mkdir()

    f = src / "cross.txt"
    f.write_text("cross device", encoding="utf-8")

    fo = FileOperations(
        base_path=dest_base,
        folder_name="Organized",
        skip_confirmations=True,
        allowed_dirs=[src],
        config_manager=cm,
        history_manager=hm,
    )
    moved = fo.move_file(f, "documents/text", skip_confirmation=True)
    op_id = hm.get_operations_with_id(limit=1)[0]["id"]

    # Even if os.rename raises EXDEV, shutil.move inside undo_operation_by_id succeeds
    with patch("os.rename", side_effect=OSError(errno.EXDEV, "Invalid cross-device link")):
        ok, _ = hm.undo_operation_by_id(op_id)

    assert ok is True
    assert f.exists() and f.read_text(encoding="utf-8") == "cross device"
    assert not moved.exists()


def test_batch_rename_rollback_leaves_no_success_history(isolated_history):
    tmp_path, hm, cm = isolated_history
    work = tmp_path / "work"
    work.mkdir()
    f1 = work / "a.txt"
    f2 = work / "b.txt"
    f1.write_text("A", encoding="utf-8")
    f2.write_text("B", encoding="utf-8")

    fo = FileOperations(
        base_path=tmp_path / "dest",
        folder_name="Organized",
        skip_confirmations=True,
        allowed_dirs=[work],
        config_manager=cm,
        history_manager=hm,
    )

    real_rename = fo.rename_file
    calls = {"n": 0}

    def fail_second(file_path, new_name=None, options=None, log_history=True):
        calls["n"] += 1
        if calls["n"] == 2:
            raise PermissionError("Simulated lock on second file")
        return real_rename(file_path, new_name, options, log_history=log_history)

    with patch.object(fo, "rename_file", side_effect=fail_second):
        with pytest.raises(PermissionError):
            fo.batch_rename([f1, f2], pattern="renamed_{n}")

    assert f1.exists() and f2.exists()
    assert hm.get_operations_with_id(limit=10) == []
