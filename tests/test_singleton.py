"""Pytest suite for HistoryManager singleton pattern."""

import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.history import HistoryManager


def test_singleton():
    """HistoryManager returns the same instance per process and is thread-safe."""
    h1 = HistoryManager()
    h2 = HistoryManager()
    assert h1 is h2

    instances = []

    def create_instance():
        instances.append(HistoryManager())

    threads = [threading.Thread(target=create_instance) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(instances) == 10
    assert all(inst is h1 for inst in instances)

    original_db_path = h1.db_path
    h1.__init__()
    assert h1.db_path == original_db_path
