"""Pytest suite for thread-safe DatabaseManager implementation."""

import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.database_manager import DatabaseManager


def test_concurrent_access(tmp_path):
    """Test concurrent database writes from multiple threads."""
    test_db_path = tmp_path / "test_concurrent.db"
    db_manager = DatabaseManager(test_db_path)

    db_manager.execute_query(
        """
        CREATE TABLE IF NOT EXISTS test_operations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            thread_id INTEGER,
            operation_num INTEGER,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """,
        fetch_mode="none",
    )

    errors = []
    success_count = []
    lock = threading.Lock()

    def worker(thread_num, operations=50):
        thread_id = threading.get_ident()
        local_success = 0
        for i in range(operations):
            try:
                ok = db_manager.execute_transaction([
                    (
                        "INSERT INTO test_operations (thread_id, operation_num) VALUES (?, ?)",
                        (thread_id, i),
                    )
                ])
                if ok:
                    local_success += 1
                else:
                    with lock:
                        errors.append(f"Thread {thread_num}, op {i}: transaction returned False")
            except Exception as exc:
                with lock:
                    errors.append(f"Thread {thread_num}, op {i}: {exc}")
        with lock:
            success_count.append(local_success)

    num_threads = 5
    operations_per_thread = 50
    threads = [threading.Thread(target=worker, args=(i, operations_per_thread)) for i in range(num_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    result = db_manager.execute_query("SELECT COUNT(*) FROM test_operations", fetch_mode="one")
    actual_count = result[0] if result else 0
    db_manager.close_all_connections()

    total_expected = num_threads * operations_per_thread
    assert not errors
    assert sum(success_count) == total_expected
    assert actual_count == total_expected


def test_thread_local_connections(tmp_path):
    """Test that each thread gets its own SQLite connection."""
    test_db_path = tmp_path / "test_thread_local.db"
    db_manager = DatabaseManager(test_db_path)

    db_manager.execute_query(
        "CREATE TABLE IF NOT EXISTS test_table (id INTEGER PRIMARY KEY, thread_id INTEGER)",
        fetch_mode="none",
    )

    connection_ids = set()
    lock = threading.Lock()

    def get_connection_id():
        thread_id = threading.get_ident()
        db_manager.execute_query(
            "INSERT INTO test_table (id, thread_id) VALUES (?, ?)",
            params=(thread_id, thread_id),
            fetch_mode="none",
        )
        conn_id = id(db_manager._get_thread_connection())
        with lock:
            connection_ids.add(conn_id)

    threads = [threading.Thread(target=get_connection_id) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    db_manager.close_all_connections()
    assert len(connection_ids) == 3
