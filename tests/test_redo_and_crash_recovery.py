"""Tests for T-6.6: Redo Stack, Crash-Recovery Intent Journal, UI Redo, and CLI --undo-last/--redo."""

import shutil
from pathlib import Path

from core.file_operations import FileOperations
from core.history import HistoryManager


def test_undo_then_redo_round_trip(tmp_path):
    src_dir = tmp_path / "source"
    dest_base = tmp_path / "dest"
    src_dir.mkdir()
    dest_base.mkdir()

    src_file = src_dir / "invoice.txt"
    src_file.write_text("Invoice total $100", encoding="utf-8")

    ops = FileOperations(
        base_path=dest_base,
        folder_name="Organized Files",
        skip_confirmations=True,
        allowed_dirs=[src_dir],
    )
    moved_path = ops.move_file(src_file, "documents/txt", skip_confirmation=True)
    assert moved_path is not None and moved_path.exists()
    assert not src_file.exists()

    hm = HistoryManager()
    assert len(hm.get_redoable_operations()) == 0

    ok_undo, _ = hm.undo_last_operation()
    assert ok_undo
    assert src_file.exists()
    assert not moved_path.exists()

    redoable = hm.get_redoable_operations()
    assert len(redoable) == 1
    assert redoable[0]["file_name"] == "invoice.txt"

    ok_redo, _ = hm.redo_last_operation()
    assert ok_redo
    assert moved_path.exists()
    assert not src_file.exists()
    assert len(hm.get_redoable_operations()) == 0


def test_crash_recovery_intent_journal_and_failed_move(tmp_path, monkeypatch):
    hm = HistoryManager()

    # Case 1: Crash happened AFTER file moved to new_path, BEFORE DB commit
    orig_done = tmp_path / "src_done.txt"
    dest_done = tmp_path / "dest_done.txt"
    dest_done.write_text("moved before crash", encoding="utf-8")
    intent_committed = hm.log_pending_intent(str(orig_done), str(dest_done), operation_type="move")
    assert intent_committed is not None

    # Case 2: Crash happened BEFORE file moved from orig_abort
    orig_abort = tmp_path / "src_abort.txt"
    dest_abort = tmp_path / "dest_abort.txt"
    orig_abort.write_text("never moved", encoding="utf-8")
    intent_aborted = hm.log_pending_intent(str(orig_abort), str(dest_abort), operation_type="move")
    assert intent_aborted is not None

    pending = hm.get_pending_intents()
    assert len(pending) == 2

    summary = hm.recover_pending_intents()
    assert len(summary["committed"]) == 1
    assert len(summary["aborted"]) == 1
    assert hm.get_pending_intents() == []

    # Verify failed _safe_move_file commits intent as 'failed' cleanly (no lingering pending)
    src_dir = tmp_path / "src_fail"
    dest_base = tmp_path / "dest_fail"
    src_dir.mkdir()
    dest_base.mkdir()
    failing = src_dir / "locked.txt"
    failing.write_text("x", encoding="utf-8")

    ops = FileOperations(
        base_path=dest_base,
        folder_name="Organized Files",
        skip_confirmations=True,
        allowed_dirs=[src_dir],
    )
    monkeypatch.setattr(ops, "_safe_move_file", lambda s, d: (_ for _ in ()).throw(OSError("simulated I/O error")))
    try:
        ops.move_file(failing, "documents/txt", skip_confirmation=True)
    except OSError:
        pass
    assert hm.get_pending_intents() == []


def test_cli_undo_last_and_redo_and_main_window_recovery(tmp_path, monkeypatch):
    import main as sortify_main
    from PyQt6.QtWidgets import QApplication
    from ui.main_window import MainWindow

    src_dir = tmp_path / "cli_src"
    dest_base = tmp_path / "cli_dest"
    src_dir.mkdir()
    dest_base.mkdir()
    f = src_dir / "note.txt"
    f.write_text("hello", encoding="utf-8")

    ops = FileOperations(
        base_path=dest_base,
        folder_name="Organized Files",
        skip_confirmations=True,
        allowed_dirs=[src_dir],
    )
    moved = ops.move_file(f, "documents/txt", skip_confirmation=True)
    assert moved.exists() and not f.exists()

    # CLI --undo-last
    args_undo = sortify_main.parse_arguments(["--undo-last"])
    assert args_undo.undo_last is True
    assert sortify_main.run_cli_mode(args_undo) == 0
    assert f.exists() and not moved.exists()

    # CLI --redo
    args_redo = sortify_main.parse_arguments(["--redo"])
    assert args_redo.redo is True
    assert sortify_main.run_cli_mode(args_redo) == 0
    assert moved.exists() and not f.exists()

    # MainWindow startup pending intent detection + non-blocking recovery
    hm = HistoryManager()
    orig_p = tmp_path / "pending_orig.txt"
    new_p = tmp_path / "pending_new.txt"
    new_p.write_text("moved", encoding="utf-8")
    hm.log_pending_intent(str(orig_p), str(new_p), operation_type="move")

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(MainWindow, "init_advanced_features", lambda self: None)
    win = MainWindow(hm)
    assert hasattr(win, "redo_last_button")
    assert win.recover_pending_button.isHidden() is False

    summary = win.recover_interrupted_operations(silent=True)
    assert len(summary["committed"]) == 1
    assert win.recover_pending_button.isVisible() is False

    # UI redo_last_action after undo
    hm.undo_last_operation()
    ok, _ = win.redo_last_action(silent=True)
    assert ok is True

    win.close()
    app.processEvents()
