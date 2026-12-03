"""Performance and WAL mode tests for T-5.3."""

import time
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication

from core.command_parser import CommandParser
from core.duplicate_finder import DuplicateFinder
from core.file_utils import iter_files_scandir
from core.history import HistoryManager
from ui.main_window import MainWindow


def test_wal_mode_zero_startup_vacuum_and_10k_batch_insert(tmp_path):
    executed_sql = []
    hm = HistoryManager()

    # Check journal_mode=wal is active
    mode_row = hm.db_manager.execute_query("PRAGMA journal_mode", fetch_mode="one")
    assert mode_row is not None and str(mode_row[0]).lower() == "wal"

    # Seed old row and spy on execute_query to verify cleanup_history emits NO VACUUM
    hm.db_manager.execute_query(
        "INSERT INTO history (file_name, original_path, new_path, file_size, operation_type, timestamp, status) "
        "VALUES ('old.txt', '/in/old.txt', '/out/old.txt', 10, 'move', datetime('now', '-200 days'), 'success')",
        fetch_mode="none",
    )

    orig_execute = hm.db_manager.execute_query

    def tracked_execute(query, params=None, fetch_mode="all"):
        executed_sql.append(query.strip().upper())
        return orig_execute(query, params=params, fetch_mode=fetch_mode)

    with patch.object(hm.db_manager, "execute_query", side_effect=tracked_execute):
        stats = hm.cleanup_history(days_old=90, max_records=10000)

    assert stats["time_based_deleted"] == 1
    assert not any(sql == "VACUUM" for sql in executed_sql)

    # Batch-insert 10,000 history records quickly
    rows = [
        {
            "file_name": f"doc_{i}.pdf",
            "original_path": f"/in/doc_{i}.pdf",
            "new_path": f"/out/doc_{i}.pdf",
            "file_size": 128,
            "operation_type": "move",
            "status": "success",
        }
        for i in range(10000)
    ]
    start = time.monotonic()
    ok = hm.log_operations_batch(rows, session_id="perf_sess")
    elapsed = time.monotonic() - start

    assert ok is True
    assert elapsed < 5.0
    assert hm.get_database_stats()["total_records"] == 10000
    assert len(hm.get_session_operations("perf_sess")) == 10000


def test_streaming_scandir_duplicate_finder_and_command_parser_scan(tmp_path):
    root = tmp_path / "tree"
    for d in range(20):
        sub = root / f"dir_{d}"
        sub.mkdir(parents=True)
        for f in range(50):
            (sub / f"file_{f}.txt").write_bytes(b"same" if f == 0 and d < 2 else f"{d}_{f}".encode())

    start = time.monotonic()
    streamed = list(iter_files_scandir(root, recursive=True))
    dups = DuplicateFinder().find_duplicates(root, recursive=True)
    cmd_matches = CommandParser()._get_files_matching_criteria({"file_types": ["txt"]}, root)
    elapsed = time.monotonic() - start

    assert len(streamed) == 1000
    assert len(cmd_matches) == 1000
    assert len(dups) == 1
    assert elapsed < 5.0


def test_main_window_caps_large_file_list_rendering():
    app = QApplication.instance() or QApplication([])
    hm = HistoryManager()
    with patch.object(MainWindow, "init_advanced_features", lambda self: None):
        win = MainWindow(hm)

    try:
        win.selected_files = [f"/tmp/dir/file_{i}.pdf" for i in range(5000)]
        win.update_file_list()
        # 2000 displayed + 1 summary footer item
        assert win.file_list.count() == 2001
        assert "3000 more" in win.file_list.item(2000).text()
        assert len(win.selected_files) == 5000
    finally:
        win.close()
