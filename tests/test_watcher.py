"""Regression tests for T-4.2 FolderWatcher hardening and DuplicateFinder cache."""

import concurrent.futures
import os
from pathlib import Path
import stat
import time
from types import SimpleNamespace

from core.categorization import FileCategorizationAI
from core.duplicate_finder import DuplicateFinder
from core.file_operations import FileOperations
from core.watcher import FileChangeHandler, FolderWatcher


def test_watcher_destination_prefix_check_and_readonly_file(tmp_path):
    watch_dir = tmp_path / "watch"
    watch_dir.mkdir()
    base_parent = tmp_path
    file_ops = FileOperations(
        base_path=base_parent,
        folder_name="Organized",
        skip_confirmations=True,
        allowed_dirs=[tmp_path],
    )
    cat = FileCategorizationAI(nlp=None)
    handler = FileChangeHandler(file_ops, cat, delay_sort=False)

    # Prefix sibling folder must NOT be confused with destination base_dir
    sibling_dir = tmp_path / "Organized_backup"
    sibling_dir.mkdir()
    sibling_file = sibling_dir / "note.txt"
    sibling_file.write_text("keep moving", encoding="utf-8")
    assert handler._is_in_destination(sibling_file) is False

    inside_file = file_ops.base_dir / "documents" / "pdf" / "sorted.pdf"
    inside_file.parent.mkdir(parents=True, exist_ok=True)
    inside_file.write_bytes(b"%PDF")
    assert handler._is_in_destination(inside_file) is True

    # Read-only file must pass _is_file_ready
    ro_file = watch_dir / "readonly_doc.txt"
    ro_file.write_text("read only text", encoding="utf-8")
    os.chmod(ro_file, stat.S_IREAD)
    try:
        assert handler._is_file_ready(ro_file) is True
        handler._process_file(ro_file, pre_stabilized=True)
    finally:
        # Ensure temp file cleanup on Windows is permitted
        moved_target = file_ops.base_dir / "documents" / "text" / "readonly_doc.txt"
        for p in (ro_file, moved_target):
            if p.exists():
                os.chmod(p, stat.S_IWRITE | stat.S_IREAD)

    assert not ro_file.exists()
    assert (file_ops.base_dir / "documents" / "text" / "readonly_doc.txt").exists()


def test_watcher_handles_on_modified_debounce_and_updates_stats(tmp_path):
    watch_dir = tmp_path / "inbox"
    watch_dir.mkdir()
    file_ops = FileOperations(
        base_path=tmp_path,
        folder_name="Organized",
        skip_confirmations=True,
        allowed_dirs=[tmp_path],
    )
    cat = FileCategorizationAI(nlp=None)
    watcher = FolderWatcher(watch_dir, file_ops, cat, recursive=False, delay_sort=True)
    watcher.handler.debounce_delay = 0.05

    watcher.start()
    try:
        time.sleep(0.15)  # Let initial scan settle
        target = watch_dir / "download.pdf"
        target.write_bytes(b"")  # 0-byte initially

        # Simulate write completion + modified events
        target.write_bytes(b"%PDF-1.4\nfinal downloaded payload")
        watcher.handler.on_modified(SimpleNamespace(is_directory=False, src_path=str(target)))
        watcher.handler.on_modified(SimpleNamespace(is_directory=False, src_path=str(target)))

        deadline = time.monotonic() + 5.0
        dest = file_ops.base_dir / "documents" / "pdf" / "download.pdf"
        while (not dest.exists() or watcher.get_stats()["files_processed"] < 1) and time.monotonic() < deadline:
            time.sleep(0.05)

        assert dest.exists()
        assert not target.exists()
        stats = watcher.get_stats()
        assert stats["files_processed"] >= 1
        assert stats["last_file"] == str(target)
    finally:
        watcher.stop()

    # Restartability after stop()
    watcher.start()
    assert watcher.is_running()
    watcher.stop()


def test_duplicate_finder_hash_cache_stat_invalidation_and_thread_safety(tmp_path):
    finder = DuplicateFinder(max_cache_size=3)
    target = tmp_path / "data.txt"
    target.write_text("alpha", encoding="utf-8")

    h1 = finder.calculate_file_hash(target, algorithm="md5")
    h1_sha = finder.calculate_file_hash(target, algorithm="sha256")
    assert h1 != h1_sha

    # Modify size & mtime -> cache must recompute instead of serving stale hash
    target.write_text("alpha_beta_gamma", encoding="utf-8")
    h2 = finder.calculate_file_hash(target, algorithm="md5")
    assert h2 != h1

    # Bounded LRU eviction + thread-safe concurrent hashing
    extras = []
    for i in range(6):
        p = tmp_path / f"extra_{i}.txt"
        p.write_text(f"payload_{i}", encoding="utf-8")
        extras.append(p)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        hashes = list(pool.map(finder.calculate_file_hash, extras))

    assert all(h is not None for h in hashes)
    assert len(finder.hash_cache) <= 3
