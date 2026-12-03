"""Regression tests for T-2.3 (thread-scoped sessions & GUI ProcessingThread sessions)."""

import os
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.config_manager import ConfigManager
from core.file_operations import FileOperations
from core.history import HistoryManager


def test_concurrent_sessions_do_not_collide_or_leak(tmp_path):
    """Two threads running operation_session() concurrently get distinct session IDs."""
    hm = HistoryManager()
    cm = ConfigManager(config_file=tmp_path / "cfg" / "config.json")
    src1 = tmp_path / "s1"
    src2 = tmp_path / "s2"
    src1.mkdir()
    src2.mkdir()
    f1 = src1 / "one.txt"
    f2 = src2 / "two.txt"
    f1.write_text("1", encoding="utf-8")
    f2.write_text("2", encoding="utf-8")

    fo = FileOperations(
        base_path=tmp_path / "dest",
        folder_name="Org",
        skip_confirmations=True,
        allowed_dirs=[src1, src2],
        config_manager=cm,
        history_manager=hm,
    )

    session_ids = []
    errors = []
    barrier = threading.Barrier(2)

    def run_worker(file_path):
        try:
            with fo.operation_session() as sid:
                session_ids.append(sid)
                barrier.wait(timeout=5)
                fo.move_file(file_path, "documents/text", skip_confirmation=True)
        except Exception as exc:
            errors.append(exc)

    t1 = threading.Thread(target=run_worker, args=(f1,))
    t2 = threading.Thread(target=run_worker, args=(f2,))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert not errors
    assert len(session_ids) == 2
    assert session_ids[0] != session_ids[1]

    ops_s1 = hm.get_session_operations(session_ids[0])
    ops_s2 = hm.get_session_operations(session_ids[1])
    assert len(ops_s1) == 1
    assert len(ops_s2) == 1

    # Undo session 1 only; file 2 must stay in Organized
    ok, _ = hm.undo_session(session_ids[0])
    assert ok is True
    assert f1.exists()
    assert not f2.exists()


def test_processing_thread_creates_undoable_session(tmp_path):
    """ProcessingThread must wrap moves in operation_session()."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication
    from ui.main_window import ProcessingThread

    app = QApplication.instance() or QApplication([])
    hm = HistoryManager()
    cm = ConfigManager(config_file=tmp_path / "cfg" / "config.json")
    src = tmp_path / "src"
    src.mkdir()
    f1 = src / "alpha.txt"
    f2 = src / "beta.txt"
    f1.write_text("a", encoding="utf-8")
    f2.write_text("b", encoding="utf-8")

    fo = FileOperations(
        base_path=tmp_path / "dest",
        folder_name="Org",
        skip_confirmations=True,
        allowed_dirs=[src],
        config_manager=cm,
        history_manager=hm,
    )

    thread = ProcessingThread([str(f1), str(f2)], fo)
    results_holder = {}
    thread.finished.connect(lambda res: results_holder.update(res))
    thread.run()  # Run synchronously in test
    app.processEvents()

    assert len(results_holder.get("success", [])) == 2
    sessions = hm.get_sessions(limit=5)
    assert len(sessions) == 1
    assert sessions[0]["operation_count"] == 2

    ok, _ = hm.undo_session(sessions[0]["session_id"])
    assert ok is True
    assert f1.exists() and f2.exists()
