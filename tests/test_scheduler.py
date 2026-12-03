"""Regression tests for T-4.1 SortScheduler safety, restartability, and sessions."""

from pathlib import Path

from core.categorization import FileCategorizationAI
from core.file_operations import FileOperations
from core.history import HistoryManager
from core.scheduler import SortScheduler


def test_scheduler_allows_none_file_ops_and_restart_after_stop(tmp_path):
    watch_dir = tmp_path / "inbox"
    watch_dir.mkdir()
    dest_root = tmp_path / "dest"
    cat = FileCategorizationAI(nlp=None)

    sched = SortScheduler(file_ops=None, categorizer=cat)
    assert sched.file_ops is None

    sched.start()
    added = sched.add_job(
        watch_dir,
        name="weekly_inbox",
        trigger_type="weekly",
        day_of_week=2,
        hour=14,
        minute=30,
    )
    assert added is True
    assert sched.jobs["weekly_inbox"]["trigger_type"] == "weekly"

    # Stopping and restarting must work cleanly and retain jobs
    sched.stop()
    file_ops = FileOperations(
        base_path=dest_root,
        folder_name="Organized",
        skip_confirmations=True,
        allowed_dirs=[tmp_path],
    )
    sched.file_ops = file_ops
    sched.start()
    try:
        assert sched.scheduler.running
        assert "weekly_inbox" in sched.jobs
        assert sched.scheduler.get_job("weekly_inbox") is not None
    finally:
        sched.stop()


def test_scheduler_sort_folder_wraps_session_and_skips_base_dir_and_empty_files(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    dest_root = inbox / "Organized"

    cat = FileCategorizationAI(nlp=None)
    file_ops = FileOperations(
        base_path=inbox,
        folder_name="Organized",
        skip_confirmations=True,
        allowed_dirs=[tmp_path],
        categorizer=cat,
    )

    # File in inbox to sort
    doc = inbox / "report.pdf"
    doc.write_bytes(b"%PDF-1.4\nreport content")

    # Zero-byte file should be skipped cleanly
    empty_file = inbox / "empty.txt"
    empty_file.write_bytes(b"")

    # Already-organized file inside file_ops.base_dir must NOT be re-processed when recursive=True
    existing_sorted = dest_root / "documents" / "pdf" / "already_sorted.pdf"
    existing_sorted.parent.mkdir(parents=True, exist_ok=True)
    existing_sorted.write_bytes(b"%PDF-1.4\nalready there")

    sched = SortScheduler(file_ops, cat)
    sched.add_job(inbox, name="inbox_recursive", trigger_type="daily", hour=1, minute=0, recursive=True)
    sched._sort_folder(inbox, recursive=True, job_name="inbox_recursive")

    assert not doc.exists()
    assert (dest_root / "documents" / "pdf" / "report.pdf").exists()
    assert empty_file.exists()
    assert existing_sorted.exists()
    assert sched.jobs["inbox_recursive"]["run_count"] == 1
    assert sched.job_history["inbox_recursive"][0]["files_moved"] == 1

    # Verify HistoryManager recorded a session with 1 successful op for the scheduled run
    history = HistoryManager()
    sessions = history.get_sessions(limit=5)
    assert len(sessions) == 1
    assert sessions[0]["successful_ops"] == 1
    assert file_ops.session_active is False
