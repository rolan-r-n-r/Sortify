"""Regression tests for T-3.2 AI calibration, shared models, and offline loading."""

from collections import Counter
import warnings
from unittest.mock import patch

import numpy as np
import pytest

from core import ai_categorizer
from core.ai_categorizer import (
    _BOOTSTRAP_CORPUS,
    AIFileClassifier,
    SentenceTransformerClassifier,
    SENTENCE_TRANSFORMERS_AVAILABLE,
    get_shared_sentence_transformer,
)
from core.categorization import FileCategorizationAI
from core.command_parser import CommandParser


def test_bootstrap_corpus_has_multiple_samples_per_category_and_zero_rf_warnings():
    counts = Counter(cat for _, cat in _BOOTSTRAP_CORPUS)
    assert min(counts.values()) >= 3

    with warnings.catch_warnings(record=True) as recorded:
        warnings.simplefilter("always")
        clf = AIFileClassifier(classifier_type="random_forest")
    sklearn_warnings = [w for w in recorded if "unique classes" in str(w.message)]
    assert sklearn_warnings == []
    assert clf.trained is True


def test_sentence_transformer_shared_between_classifier_and_command_parser():
    if not SENTENCE_TRANSFORMERS_AVAILABLE:
        pytest.skip("sentence-transformers not installed")

    m1 = get_shared_sentence_transformer("all-MiniLM-L6-v2")
    st_clf = SentenceTransformerClassifier("all-MiniLM-L6-v2")
    parser = CommandParser()
    parser._intent_clf._load()

    assert st_clf.model is m1
    assert parser._intent_clf._model is m1


def test_calibrated_sentence_transformer_confidence_and_oob_rejection(tmp_path):
    if not SENTENCE_TRANSFORMERS_AVAILABLE:
        pytest.skip("sentence-transformers not installed")

    clf = AIFileClassifier(classifier_type="sentence_transformer")
    docs = [
        ("inv1.txt", "quarterly tax invoice payment statement due", "Finance/Invoices"),
        ("inv2.txt", "vendor receipt billing amount paid", "Finance/Invoices"),
        ("code1.py", "def compute_sum(items): import math", "Code/Python"),
        ("code2.py", "class DataLoader: def load(self): pass", "Code/Python"),
    ]
    files, labels = [], []
    for name, body, label in docs:
        p = tmp_path / name
        p.write_text(body, encoding="utf-8")
        files.append(p)
        labels.append(label)
    clf.train(files, labels)

    # Clear match should succeed with well-calibrated confidence and normalized probabilities
    invoice_probe = tmp_path / "april_bill.txt"
    invoice_probe.write_text("monthly invoice payment receipt tax bill", encoding="utf-8")
    res = clf.predict(invoice_probe)
    assert res["category"] == "Finance/Invoices"
    assert res["confidence"] > 0.5

    # Completely out-of-distribution garbage should not pass high confidence gate
    unknown_probe = tmp_path / "qqqz_998877.bin_note"
    unknown_probe.write_bytes(b"\x00\x01\x02\xff")
    pred_unknown = clf.safe_predict(unknown_probe, confidence_threshold=0.75)
    assert pred_unknown is None


def test_offline_local_files_only_propagation():
    with patch.dict(ai_categorizer._SHARED_ST_MODELS, {}, clear=True):
        with patch.object(ai_categorizer, "SentenceTransformer", side_effect=OSError("not cached")) as mock_st:
            with pytest.raises(OSError):
                get_shared_sentence_transformer("uncached-test-model", local_files_only=True)
            mock_st.assert_called_once_with("uncached-test-model", local_files_only=True)


def test_categorizer_uses_injected_models(tmp_path):
    class FakeAI:
        def safe_predict(self, path, confidence_threshold=0.6):
            return {"category": "Custom/Predicted", "confidence": 0.91}

    cat = FileCategorizationAI(nlp=None)
    cat.set_ai_classifier(FakeAI())
    unknown = tmp_path / "mystery.zzz"
    unknown.write_bytes(b"\x89DATA")
    assert cat.categorize_file(unknown) == "Custom/Predicted"
