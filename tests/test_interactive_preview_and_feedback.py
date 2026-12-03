"""Regression tests for T-6.3 interactive preview table and progressive user feedback."""

from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from core.ai_categorizer import AIFileClassifier
from core.categorization import FileCategorizationAI
from core.dry_run import DryRunManager
from core.file_operations import FileOperations
from core.paths import get_data_dir
from ui.main_window import PreviewDialog, ProcessingThread


def test_interactive_preview_dialog_checkbox_override_and_execution(tmp_path):
    app = QApplication.instance() or QApplication([])

    src_dir = tmp_path / "src"
    dst_dir = tmp_path / "dst"
    src_dir.mkdir()
    dst_dir.mkdir()

    f1 = src_dir / "note1.txt"
    f2 = src_dir / "note2.txt"
    f1.write_text("alpha invoice total amount", encoding="utf-8")
    f2.write_text("beta note", encoding="utf-8")

    dry = DryRunManager()
    dry.add_operation("move", f1, dst_dir / "Organized" / "documents" / "text" / "note1.txt", "documents/text")
    dry.add_operation("move", f2, dst_dir / "Organized" / "documents" / "text" / "note2.txt", "documents/text")

    dlg = PreviewDialog(dry, categories=["documents/text", "Finance/Invoices"])
    assert dlg.table.rowCount() == 2

    # Uncheck second row and override category of first row
    dlg.table.item(1, 0).setCheckState(Qt.CheckState.Unchecked)
    cat_combo = dlg.table.cellWidget(0, 3)
    cat_combo.setCurrentText("Finance/Invoices")
    assert "Finance" in dlg.table.item(0, 4).text()

    selected, overrides, corrections = dlg.get_selected_plan()
    assert selected == [str(f1)]
    assert overrides == {str(f1): "Finance/Invoices"}
    assert corrections == [(str(f1), "Finance/Invoices")]

    # ProcessingThread executes only checked files using the overridden category
    file_ops = FileOperations(
        base_path=dst_dir,
        folder_name="Organized",
        skip_confirmations=True,
        allowed_dirs=[tmp_path],
    )
    thread = ProcessingThread(selected, file_ops, category_overrides=overrides)
    thread.run()

    assert not f1.exists()
    assert f2.exists()
    assert (dst_dir / "Organized" / "Finance" / "Invoices" / "note1.txt").exists()


def test_record_user_feedback_persists_and_retrains(tmp_path):
    doc = tmp_path / "mystery_vendor_bill.zzz"
    doc.write_text("vendor invoice payment due total balance", encoding="utf-8")

    cat = FileCategorizationAI(nlp=None)
    added = cat.record_user_feedback([(doc, "Finance/VendorBills")])
    assert added == 1

    feedback_file = get_data_dir() / "user_feedback.json"
    model_file = get_data_dir() / "ai_model.json"
    assert feedback_file.exists()
    assert model_file.exists()

    reloaded = AIFileClassifier(model_path=str(model_file))
    pred = reloaded.predict(doc)
    assert pred["category"] == "Finance/VendorBills"
