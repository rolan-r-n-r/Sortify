"""Regression tests for T-6.2 dead-code removal and rotating log handler."""

from logging.handlers import RotatingFileHandler
from pathlib import Path

from PyQt6.QtWidgets import QApplication

import core.history as history_mod
import core.image_analyzer as image_analyzer_mod
import main as app_main
from core.history import HistoryManager
from ui.main_window import MainWindow
from ui.settings_window import SettingsWindow


def test_rotating_log_handler_and_debug_flag():
    handler = app_main._rotating_handler
    assert isinstance(handler, RotatingFileHandler)
    assert handler.maxBytes == 5 * 1024 * 1024
    assert handler.backupCount == 3

    args = app_main.parse_arguments(["--debug"])
    assert args.debug is True


def test_dead_methods_and_redundant_commands_tab_removed():
    assert not hasattr(HistoryManager, "add_history_entry")
    assert not hasattr(HistoryManager, "get_operation_count")
    assert not hasattr(HistoryManager, "clear_operations")
    assert not hasattr(image_analyzer_mod, "cv2")
    assert not hasattr(MainWindow, "setup_categories")

    app = QApplication.instance() or QApplication([])
    settings = SettingsWindow(None, HistoryManager())
    tab_titles = [settings.tabs.tabText(i) for i in range(settings.tabs.count())]
    assert "Commands" not in tab_titles
    settings.close()
