"""Pytest suite for async file reading optimization in FileOperations."""

import builtins
import concurrent.futures
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.file_operations import FileOperations, _read_file_sync


def test_categorize_file_text_detection(tmp_path):
    test_file = tmp_path / "app.log"
    test_file.write_text("def hello():\n    pass\n\nclass MyClass:\n    pass", encoding="utf-8")

    file_ops = FileOperations(base_path=tmp_path, folder_name="test", dry_run=True, allowed_dirs=[tmp_path])
    category = file_ops.categorize_file(test_file)
    assert category == "documents/text"


def test_categorize_file_timeout(tmp_path):
    test_file = tmp_path / "test.txt"
    test_file.write_text("hello world", encoding="utf-8")

    file_ops = FileOperations(base_path=tmp_path, folder_name="test", dry_run=True, allowed_dirs=[tmp_path])
    start = time.time()
    category = file_ops.categorize_file(test_file)
    elapsed = time.time() - start

    assert elapsed < 1.0
    assert category == "documents/text"


def test_categorize_file_thread_safety(tmp_path):
    test_files = []
    for i in range(10):
        f = tmp_path / f"test_{i}.py"
        f.write_text(f"def test_{i}(): pass", encoding="utf-8")
        test_files.append((f, "code/python"))
    for i in range(10):
        f = tmp_path / f"data_{i}.json"
        f.write_text(f'{{"key": "value_{i}"}}', encoding="utf-8")
        test_files.append((f, "code/data"))
    for i in range(10):
        f = tmp_path / f"note_{i}.txt"
        f.write_text("This is a text file with content", encoding="utf-8")
        test_files.append((f, "documents/text"))

    file_ops = FileOperations(base_path=tmp_path, folder_name="test", dry_run=True, allowed_dirs=[tmp_path])

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
        futures = [executor.submit(file_ops.categorize_file, f) for f, _ in test_files]
        results = [future.result() for future in futures]

    for (file_path, expected_cat), actual_cat in zip(test_files, results):
        assert actual_cat == expected_cat, f"Mismatch for {file_path.name}"


def test_read_file_sync_helper(tmp_path):
    test_file = tmp_path / "test.txt"
    test_file.write_text("Hello World! " * 100, encoding="utf-8")
    content = _read_file_sync(test_file)
    assert len(content) == 1000


def test_read_file_sync_timeout_enforcement(tmp_path, monkeypatch):
    test_file = tmp_path / "test.txt"
    test_file.write_text("test content", encoding="utf-8")

    real_open = builtins.open

    def slow_open(*args, **kwargs):
        time.sleep(2.0)
        return real_open(*args, **kwargs)

    monkeypatch.setattr(builtins, "open", slow_open)
    start = time.time()
    with pytest.raises(TimeoutError):
        _read_file_sync(test_file, timeout=0.3)
    elapsed = time.time() - start
    assert 0.2 <= elapsed <= 1.2
