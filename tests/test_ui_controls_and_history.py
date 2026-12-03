"""Regression tests for P2 UI controls (T-5.1) and History/Sessions tabs (T-5.2)."""

from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import QMimeData, Qt, QUrl
from PyQt6.QtGui import QDropEvent
from PyQt6.QtWidgets import QApplication
import pytest

from core.history import HistoryManager
from ui.main_window import MainWindow, SessionDetailsDialog
from ui.theme_manager import ThemeManager


def test_theme_qss_and_theme_manager_frozen_resolution():
    qss = ThemeManager().get_stylesheet()
    assert "top left;" in qss
    assert "top chat" not in qss
    assert "@primary" not in qss


def test_main_window_drop_folder_expansion_search_filter_combo_and_cancel_button(tmp_path):
    app = QApplication.instance() or QApplication([])
    folder = tmp_path / "drop_box"
    sub = folder / "nested"
    sub.mkdir(parents=True)
    pdf_file = folder / "invoice_jan.pdf"
    py_file = sub / "script.py"
    txt_file = sub / "readme.txt"
    pdf_file.write_bytes(b"%PDF-1.4\na")
    py_file.write_text("print(1)", encoding="utf-8")
    txt_file.write_text("hello", encoding="utf-8")

    history = HistoryManager()
    with patch.object(MainWindow, "init_advanced_features", lambda self: None):
        win = MainWindow(history)

    try:
        # Select Folder button exists
        assert hasattr(win, "select_folder_button")

        # Drop directory + ignore non-local URL
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(folder)), QUrl("https://example.com")])
        event = QDropEvent(
            win.rect().center().toPointF(),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        win.dropEvent(event)
        assert event.isAccepted()
        assert len(win.selected_files) == 3
        assert win.file_list.count() == 3

        # Live & explicit search filter
        win.search_input.setText("invoice")
        win.search_files()
        assert win.file_list.count() == 1
        assert win.file_list.item(0).text() == "invoice_jan.pdf"

        # Clear search restores full list
        win.search_input.setText("")
        assert win.file_list.count() == 3

        # Category combo filters organize batch
        idx = win.organize_combo.findText("Documents/pdf")
        assert idx >= 0
        win.organize_combo.setCurrentIndex(idx)
        filtered = win._get_files_for_organize()
        assert len(filtered) == 1 and Path(filtered[0]).name == "invoice_jan.pdf"

        # Reset filter and verify _execute_organization makes cancel_button visible
        win.organize_combo.setCurrentIndex(0)
        dest_dir = tmp_path / "dest"
        dest_dir.mkdir()
        started_flag = []
        with patch.object(win, "_ensure_file_ops", return_value=True), \
             patch("ui.main_window.ProcessingThread.start", lambda self: started_flag.append(True)):
            win._execute_organization(str(dest_dir), [str(folder)], [str(pdf_file)])
            assert win.cancel_button.isVisibleTo(win) or not win.cancel_button.isHidden()
            assert started_flag == [True]
    finally:
        win.close()


def test_history_and_sessions_placeholders_search_and_large_session_dialog(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    history = HistoryManager()
    with patch.object(MainWindow, "init_advanced_features", lambda self: None):
        win = MainWindow(history)

    warnings = []
    monkeypatch.setattr(win, "show_message", lambda title, msg, *a, **kw: warnings.append((title, msg)))

    try:
        # Clicking placeholders must not crash with IndexError
        win.history_list.setCurrentRow(0)
        win.undo_selected_action()
        win.sessions_list.setCurrentRow(0)
        win.view_session_details()
        win.undo_selected_session()
        assert len(warnings) == 3

        # Insert 25 operations (> old limit 10) inside a session and verify UserRole ID mapping
        sid = history.start_session()
        src_dir = tmp_path / "src"
        dst_dir = tmp_path / "dst"
        src_dir.mkdir()
        dst_dir.mkdir()
        for i in range(25):
            dst = dst_dir / f"item_{i:02d}.txt"
            dst.write_text(f"payload_{i}", encoding="utf-8")
            src = src_dir / f"item_{i:02d}.txt"
            history.log_operation(str(src), str(dst), operation_type="move", status="success", session_id=sid)
        history.end_session(sid)

        win.refresh_history()
        win.refresh_sessions()
        assert win.history_list.count() == 25

        # Filter history via history_search_input and undo the filtered entry using UserRole ID
        win.history_search_input.setText("item_05")
        assert win.history_list.count() == 1
        win.history_list.setCurrentRow(0)
        win.undo_selected_action()
        assert (src_dir / "item_05.txt").exists()
        assert not (dst_dir / "item_05.txt").exists()

        # Verify large 500-op session renders smoothly in SessionDetailsDialog
        ops_500 = [
            {
                "file_name": f"f_{i}.pdf",
                "original_path": f"/in/f_{i}.pdf",
                "new_path": f"/out/f_{i}.pdf",
                "status": "success",
                "timestamp": "2026-12-03 10:00:00",
            }
            for i in range(500)
        ]
        dlg = SessionDetailsDialog("big_session", ops_500, win)
        tables = dlg.findChildren(type(dlg.layout().itemAt(1).widget()))
        assert tables[0].rowCount() == 500
    finally:
        win.close()
