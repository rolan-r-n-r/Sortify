"""Tests for T-6.7: Multi-Folder Watch Profiles, Custom Destination Templates, and Optional OCR."""

import os
import sys
import time
import types
from datetime import datetime
from pathlib import Path
from PIL import Image

from core.ai_categorizer import AIFileClassifier
from core.categorization import FileCategorizationAI
from core.config_manager import ConfigManager
from core.file_operations import FileOperations
from core.history import HistoryManager
from core.watcher import MultiFolderWatcher


def test_destination_template_rendering_and_traversal_block(tmp_path):
    src_dir = tmp_path / "src"
    dest_base = tmp_path / "dest"
    src_dir.mkdir()
    dest_base.mkdir()

    cfg = ConfigManager()
    cfg.set("destination_template", "{Category}/{Year}/{Month}")

    f = src_dir / "notes.txt"
    f.write_text("Meeting agenda notes", encoding="utf-8")
    target_dt = datetime(2025, 4, 15, 10, 30, 0)
    ts = target_dt.timestamp()
    os.utime(f, (ts, ts))

    ops = FileOperations(
        base_path=dest_base,
        folder_name="Organized Files",
        skip_confirmations=True,
        allowed_dirs=[src_dir],
        config_manager=cfg,
    )
    moved = ops.move_file(f, "documents/text", skip_confirmation=True)
    expected_dir = (dest_base / "Organized Files" / "documents" / "text" / "2025" / "04").resolve()
    assert moved.resolve().parent == expected_dir
    assert moved.exists()

    # Path traversal in template must be rejected cleanly
    cfg.set("destination_template", "../escape/{Category}")
    f2 = src_dir / "bad.txt"
    f2.write_text("bad", encoding="utf-8")
    try:
        ops.move_file(f2, "documents/text", skip_confirmation=True)
        raised = False
    except ValueError:
        raised = True
    assert raised is True
    assert f2.exists()


def test_multi_folder_watcher_coordinates_multiple_profiles(tmp_path):
    dir_a = tmp_path / "watch_a"
    dir_b = tmp_path / "watch_b"
    dest_base = tmp_path / "organized"
    dir_a.mkdir()
    dir_b.mkdir()
    dest_base.mkdir()

    f_a = dir_a / "alpha.txt"
    f_b = dir_b / "beta.pdf"
    f_a.write_text("alpha doc", encoding="utf-8")
    f_b.write_bytes(b"%PDF-1.4 sample")

    ops = FileOperations(
        base_path=dest_base,
        folder_name="Organized Files",
        skip_confirmations=True,
        allowed_dirs=[dir_a, dir_b],
    )
    categorizer = FileCategorizationAI()

    profiles = [
        {"path": str(dir_a), "recursive": True, "delay_sort": False, "enabled": True},
        {"path": str(dir_a), "recursive": True, "delay_sort": False, "enabled": True},  # duplicate
        {"path": str(dir_b), "recursive": False, "delay_sort": False, "enabled": True},
        {"path": str(tmp_path / "missing"), "recursive": True, "delay_sort": False, "enabled": True},
        {"path": str(tmp_path / "disabled"), "enabled": False},
    ]

    mw = MultiFolderWatcher(profiles, ops, categorizer)
    assert len(mw.watchers) == 2

    mw.start()
    try:
        assert mw.is_running() is True
        deadline = time.time() + 6.0
        target_a = dest_base / "Organized Files" / "documents" / "text" / "alpha.txt"
        target_b = dest_base / "Organized Files" / "documents" / "pdf" / "beta.pdf"
        while time.time() < deadline and not (target_a.exists() and target_b.exists()):
            time.sleep(0.1)
        assert target_a.exists() and target_b.exists()
        stats = mw.get_stats()
        assert stats["profile_count"] == 2
        assert stats["files_processed"] >= 2
    finally:
        mw.stop()
        assert mw.is_running() is False


def test_optional_local_ocr_fallback_and_extraction(tmp_path, monkeypatch):
    img_path = tmp_path / "scanned_invoice.png"
    Image.new("RGB", (64, 32), color=(255, 255, 255)).save(img_path)

    # Fallback: no crash even if pytesseract missing
    clf = AIFileClassifier(enable_ocr=True)
    monkeypatch.setitem(sys.modules, "pytesseract", None)
    assert clf._extract_ocr_text(img_path) is None

    # Mock pytesseract available -> extract_features captures OCR text cleanly
    fake_mod = types.SimpleNamespace(image_to_string=lambda img: "INVOICE TOTAL $450 VENDOR ACME")
    monkeypatch.setitem(sys.modules, "pytesseract", fake_mod)
    clf.feature_cache.cache.clear()
    clf.content_cache.cache.clear()
    feats = clf.extract_features(img_path)
    assert "INVOICE TOTAL $450 VENDOR ACME" in feats


def test_settings_window_persists_profiles_template_and_ocr(tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QApplication, QMessageBox
    from ui.settings_window import SettingsWindow

    monkeypatch.setattr(QMessageBox, "information", lambda *a, **kw: QMessageBox.StandardButton.Ok)
    app = QApplication.instance() or QApplication([])
    cfg = ConfigManager()
    hm = HistoryManager()
    sw = SettingsWindow(file_ops=None, history_manager=hm, config_manager=cfg)

    prof_dir = tmp_path / "extra_watch"
    prof_dir.mkdir()
    sw.dest_template_input.setText("{Category}/{Year}")
    sw.add_watch_profile(str(prof_dir))
    sw.enable_ocr.setChecked(True)
    sw.auto_sort_enabled.setChecked(False)
    sw.save_settings()

    reloaded = ConfigManager()
    assert reloaded.get("destination_template") == "{Category}/{Year}"
    assert reloaded.get("enable_ocr") is True
    saved_profiles = reloaded.get("watch_profiles")
    assert len(saved_profiles) == 1
    assert saved_profiles[0]["path"] == str(prof_dir)

    sw.close()
    app.processEvents()
