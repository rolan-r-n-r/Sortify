"""Regression tests for T-6.4 priority custom rules and content-aware doc sub-sorting."""

from pathlib import Path
from docx import Document

from PyQt6.QtWidgets import QApplication

from core.categorization import FileCategorizationAI
from core.config_manager import ConfigManager
from core.history import HistoryManager
from ui.settings_window import SettingsWindow


def test_content_aware_document_subsorting_across_txt_and_docx(tmp_path):
    cfg = ConfigManager()
    cat = FileCategorizationAI(nlp=None, config_manager=cfg)

    inv = tmp_path / "billing_q1.txt"
    inv.write_text("INVOICE #1042\nBill To: Acme\nAmount Due: $450.00\nPayment Terms: Net 30", encoding="utf-8")

    rcp = tmp_path / "store_slip.txt"
    rcp.write_text("Store Receipt\nSubtotal: $18.00\nTotal Paid: $19.50\nThank you for shopping", encoding="utf-8")

    ctr = tmp_path / "msa_draft.docx"
    doc_ctr = Document()
    doc_ctr.add_paragraph("Master Services Agreement")
    doc_ctr.add_paragraph("Effective Date: Jan 1, 2026. Governing Law: New York. Party hereby agrees to indemnify.")
    doc_ctr.save(ctr)

    res = tmp_path / "candidate_profile.txt"
    res.write_text("Professional Experience\nEducation: B.S. CS\nTechnical Skills: Python\nlinkedin.com/in/dev", encoding="utf-8")

    rec = tmp_path / "pasta_dinner.txt"
    rec.write_text("Ingredients:\n2 tbsp olive oil\n1 tsp salt\nInstructions:\nPreheat oven to 400F. Servings: 4", encoding="utf-8")

    neutral = tmp_path / "meeting_notes.txt"
    neutral.write_text("Discussed roadmap action items for Q3 engineering sprint.", encoding="utf-8")

    assert cat.categorize_file(inv) == "documents/invoices"
    assert cat.categorize_file(rcp) == "documents/receipts"
    assert cat.categorize_file(ctr) == "documents/contracts"
    assert cat.categorize_file(res) == "documents/resumes"
    assert cat.categorize_file(rec) == "documents/recipes"
    assert cat.categorize_file(neutral) == "documents/text"


def test_custom_priority_rule_overrides_builtin_and_persists_via_settings_ui(tmp_path):
    app = QApplication.instance() or QApplication([])
    cfg = ConfigManager()
    cat = FileCategorizationAI(nlp=None, config_manager=cfg)
    settings = SettingsWindow(None, HistoryManager(), config_manager=cfg)
    settings.set_categorizer(cat)

    try:
        # Lower priority broad rule vs higher priority specific regex+keyword rule
        settings.rule_name_input.setText("General Docs")
        settings.rule_priority_spin.setValue(10)
        settings.rule_ext_input.setText(".txt")
        settings.rule_pattern_input.setText("")
        settings.rule_keywords_input.setText("")
        settings.rule_category_input.setText("General/Text")
        settings.add_custom_rule()

        settings.rule_name_input.setText("Urgent Tax Invoice")
        settings.rule_priority_spin.setValue(200)
        settings.rule_ext_input.setText(".txt")
        settings.rule_pattern_input.setText(r"^tax_\d{4}")
        settings.rule_regex_checkbox.setChecked(True)
        settings.rule_keywords_input.setText("w2, deductible")
        settings.rule_category_input.setText("Finance/TaxArchive")
        settings.add_custom_rule()

        target = tmp_path / "tax_2025_filing.txt"
        target.write_text("Annual W2 summary and deductible expense statement", encoding="utf-8")
        other_txt = tmp_path / "random_note.txt"
        other_txt.write_text("just a quick note", encoding="utf-8")

        assert cat.categorize_file(target) == "Finance/TaxArchive"
        assert cat.categorize_file(other_txt) == "General/Text"
    finally:
        settings.close()
