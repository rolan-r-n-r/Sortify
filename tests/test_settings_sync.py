"""Regression tests for T-4.4 SettingsWindow <-> MainWindow sync and startup settings."""

from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import QTime
from PyQt6.QtWidgets import QApplication, QMessageBox
import pytest

from core.config_manager import ConfigManager
from core.history import HistoryManager
from ui.main_window import MainWindow
from ui.settings_window import SettingsWindow


def test_settings_window_initializes_watcher_scheduler_and_syncs_to_main_window(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    watch_dir = tmp_path / "watch"
    sched_dir = tmp_path / "sched"
    dest_dir = tmp_path / "dest"
    for d in (watch_dir, sched_dir, dest_dir):
        d.mkdir()

    cfg = ConfigManager()
    cfg.set("default_destination_dir", str(dest_dir))
    history = HistoryManager()

    with patch.object(MainWindow, "init_advanced_features", lambda self: None):
        main_win = MainWindow(history)

    monkeypatch.setattr(QMessageBox, "information", lambda *a, **kw: QMessageBox.StandardButton.Ok)

    try:
        settings = SettingsWindow(None, history, main_win, config_manager=cfg)
        settings.set_categorizer(main_win.categorizer)
        settings.settings_applied.connect(main_win._on_settings_applied)

        settings.auto_sort_enabled.setChecked(True)
        settings.watch_folder_path.setText(str(watch_dir))
        settings.recursive_watch.setChecked(False)
        settings.delay_sort.setChecked(False)

        settings.schedule_enabled.setChecked(True)
        settings.schedule_folder_path.setText(str(sched_dir))
        settings.schedule_type.setCurrentText("Weekly")
        settings.schedule_day.setCurrentText("Wednesday")
        settings.schedule_time.setTime(QTime(15, 45))
        settings.add_scheduled_job()
        assert settings.jobs_list.count() == 1

        settings.save_settings()
        app.processEvents()

        # MainWindow must immediately receive watcher, file_ops, and scheduler
        assert main_win.file_ops is not None
        assert main_win.watcher is not None and main_win.watcher.is_running()
        assert main_win.watcher.recursive is False
        assert main_win.auto_sort_action.isChecked() is True
        assert "watch" in main_win.auto_sort_action.text()
        assert main_win.scheduler is not None and main_win.scheduler.scheduler.running
        assert len(main_win.scheduler.get_jobs()) == 1
        job_info = next(iter(main_win.scheduler.get_jobs().values()))
        assert job_info["trigger_type"] == "weekly"

        # Removing scheduled job updates UI, scheduler, and config
        settings.jobs_list.item(0).setSelected(True)
        settings.remove_scheduled_job()
        assert settings.jobs_list.count() == 0
        assert len(main_win.scheduler.get_jobs()) == 0
        assert cfg.get("scheduled_jobs") == []
    finally:
        main_win.close()


def test_main_window_apply_saved_settings_initializes_file_ops_watcher_and_scheduler_on_startup(tmp_path):
    app = QApplication.instance() or QApplication([])
    watch_dir = tmp_path / "watch"
    sched_dir = tmp_path / "sched"
    dest_dir = tmp_path / "dest"
    for d in (watch_dir, sched_dir, dest_dir):
        d.mkdir()

    cfg = ConfigManager()
    cfg.set("default_destination_dir", str(dest_dir))
    cfg.set("auto_sort_enabled", True)
    cfg.set("watch_folder", str(watch_dir))
    cfg.set("recursive_watch", False)
    cfg.set("delay_sort", True)
    cfg.set("schedule_enabled", True)
    cfg.set("schedule_folder", str(sched_dir))
    cfg.set("schedule_type", "weekly")
    cfg.set("schedule_day", 4)
    cfg.set("schedule_hour", 9)
    cfg.set("schedule_minute", 15)

    history = HistoryManager()
    with patch.object(MainWindow, "init_advanced_features", lambda self: None):
        main_win = MainWindow(history)

    try:
        assert main_win.file_ops is None
        main_win.apply_saved_settings()
        app.processEvents()

        assert main_win.file_ops is not None
        assert main_win.watcher is not None and main_win.watcher.is_running()
        assert main_win.watcher.recursive is False
        assert main_win.auto_sort_action.isChecked() is True
        assert main_win.scheduler is not None and main_win.scheduler.scheduler.running
        jobs = main_win.scheduler.get_jobs()
        assert len(jobs) == 1
        assert next(iter(jobs.values()))["trigger_type"] == "weekly"
    finally:
        main_win.close()
