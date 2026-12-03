"""Tests for T-6.5: Duplicate Finder, Storage Analytics, Near-Duplicates, and Quarantine Trash."""

from pathlib import Path
from PIL import Image

from core.duplicate_finder import DuplicateFinder
from core.safety_manager import SafetyManager


def test_quarantine_and_restore_cycle_with_duplicate_finder(tmp_path):
    scan_dir = tmp_path / "scan"
    scan_dir.mkdir()

    payload = b"Sortify duplicate test content\n" * 64
    f_a = scan_dir / "a_report.txt"
    f_b = scan_dir / "b_report_copy.txt"
    f_unique = scan_dir / "notes.md"
    f_a.write_bytes(payload)
    f_b.write_bytes(payload)
    f_unique.write_text("# Unique note", encoding="utf-8")

    finder = DuplicateFinder()
    duplicates = finder.find_duplicates(scan_dir, recursive=True)
    stats = finder.get_duplicate_statistics(duplicates)
    breakdown = finder.get_storage_breakdown(scan_dir, recursive=True)

    assert stats["duplicate_groups"] == 1
    assert stats["total_duplicate_files"] == 2
    assert stats["wasted_space_bytes"] == len(payload)
    assert breakdown[".txt"] == len(payload) * 2

    safety = SafetyManager(data_dir=tmp_path / "safety", config={"skip_confirmations": True})

    # Dry run must not touch files
    dry_count, dry_err = finder.quarantine_duplicates(duplicates, safety, keep_first=True, dry_run=True)
    assert (dry_count, dry_err) == (1, 0)
    assert f_a.exists() and f_b.exists()

    # Live quarantine moves b_report_copy.txt and keeps a_report.txt
    moved, errors = finder.quarantine_duplicates(duplicates, safety, keep_first=True, dry_run=False)
    assert (moved, errors) == (1, 0)
    assert f_a.exists()
    assert not f_b.exists()

    quarantined = safety.list_quarantined_files()
    assert len(quarantined) == 1
    assert quarantined[0]["original_path"] == str(f_b.resolve())

    restored = safety.restore_from_quarantine(quarantined[0]["quarantine_path"])
    assert restored == f_b.resolve()
    assert f_b.exists()
    assert safety.list_quarantined_files() == []


def test_near_duplicate_images_dhash(tmp_path):
    img_dir = tmp_path / "imgs"
    img_dir.mkdir()

    img1 = Image.new("RGB", (64, 64))
    for x in range(64):
        for y in range(64):
            img1.putpixel((x, y), ((x * 4) % 256, (y * 4) % 256, 128))
    p1 = img_dir / "photo_orig.png"
    p2 = img_dir / "photo_resized.png"
    img1.save(p1)
    img1.resize((32, 32)).save(p2)

    finder = DuplicateFinder()
    near = finder.find_near_duplicate_images(img_dir, recursive=False, max_distance=5)
    assert len(near) == 1
    group = next(iter(near.values()))
    assert set(group) == {p1, p2}


def test_main_window_duplicates_tab_scan_and_quarantine(tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QApplication
    from core.history import HistoryManager
    from ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(MainWindow, "init_advanced_features", lambda self: None)
    hm = HistoryManager()
    win = MainWindow(hm)

    tab_titles = [win.tabs.tabText(i) for i in range(win.tabs.count())]
    assert "Duplicates & Storage" in tab_titles

    scan_dir = tmp_path / "ui_dups"
    scan_dir.mkdir()
    dup_bytes = b"UI duplicate payload" * 10
    p1 = scan_dir / "1_orig.bin"
    p2 = scan_dir / "2_copy.bin"
    p1.write_bytes(dup_bytes)
    p2.write_bytes(dup_bytes)

    finder = DuplicateFinder()
    dups = finder.find_duplicates(scan_dir, recursive=True)
    stats = finder.get_duplicate_statistics(dups)
    breakdown = finder.get_storage_breakdown(scan_dir, recursive=True)

    win._on_duplicates_scan_finished({
        "directory": str(scan_dir),
        "duplicates": dups,
        "stats": stats,
        "breakdown": breakdown,
    })

    assert win.dup_table.rowCount() == 2
    assert win.quarantine_dups_btn.isEnabled()
    assert "Duplicate Groups: 1" in win.dup_stats_label.text()

    moved, errors = win.quarantine_selected_duplicates(confirm=False)
    assert (moved, errors) == (1, 0)
    assert p1.exists() and not p2.exists()

    restored = win.restore_last_quarantined()
    assert restored == p2.resolve()
    assert p2.exists()

    win.close()
    app.processEvents()
