"""Pytest suite for SentenceTransformerClassifier integration."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.ai_categorizer import AIFileClassifier, SENTENCE_TRANSFORMERS_AVAILABLE


def test_sentence_transformer_training_and_prediction(tmp_path):
    if not SENTENCE_TRANSFORMERS_AVAILABLE:
        pytest.skip("sentence-transformers not installed")

    classifier = AIFileClassifier(classifier_type="sentence_transformer")
    sample_files = []
    sample_categories = []

    specs = [
        ("invoice_2024.txt", "invoice total due tax payment", "Documents/Invoices"),
        ("report_financial.txt", "quarterly financial balance sheet revenue", "Documents/Invoices"),
        ("vacation_photo.txt", "summer beach holiday sunset travel", "Photos/Vacation"),
        ("summer_trip.txt", "hotel flight beach ocean trip", "Photos/Vacation"),
        ("python_script.py", "def main(): import os", "Code/Python"),
        ("data_analysis.py", "import pandas as pd; df.head()", "Code/Python"),
    ]
    for name, content, cat in specs:
        p = tmp_path / name
        p.write_text(content, encoding="utf-8")
        sample_files.append(p)
        sample_categories.append(cat)

    classifier.train(sample_files, sample_categories)
    assert classifier.trained is True
    assert set(classifier.categories) == {"Documents/Invoices", "Photos/Vacation", "Code/Python"}

    probe = tmp_path / "receipt_grocery.txt"
    probe.write_text("store receipt total payment tax", encoding="utf-8")
    pred = classifier.predict(probe)
    assert pred["category"] == "Documents/Invoices"
    assert pred["confidence"] > 0.0
