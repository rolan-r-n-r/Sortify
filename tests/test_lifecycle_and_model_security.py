"""Regression tests for T-1.4 (MainWindow.closeEvent) and T-1.5 (safe model serialization)."""

import ast
import os
import pickle
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.ai_categorizer import AIFileClassifier


def test_main_window_has_single_close_event():
    """T-1.4: MainWindow must not have a shadowing duplicate closeEvent."""
    main_win_path = Path(__file__).parent.parent / "ui" / "main_window.py"
    tree = ast.parse(main_win_path.read_text(encoding="utf-8"), str(main_win_path))
    close_events = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "MainWindow":
            close_events = [
                item.lineno for item in node.body
                if isinstance(item, ast.FunctionDef) and item.name == "closeEvent"
            ]
    assert len(close_events) == 1, f"Expected 1 closeEvent, found at lines {close_events}"


def test_main_window_close_event_cleans_up_resources(tmp_path, monkeypatch):
    """T-1.4: closeEvent must close history_manager, finalize file_ops, and cancel processing_thread."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication
    from PyQt6.QtGui import QCloseEvent
    from core.config_manager import ConfigManager
    import ui.main_window as mw_mod

    app = QApplication.instance() or QApplication([])

    mock_hm = MagicMock()
    mock_hm.get_operations_with_id.return_value = []
    mock_hm.get_sessions.return_value = []

    monkeypatch.setattr(mw_mod.MainWindow, "init_advanced_features", lambda self: None)
    monkeypatch.setattr(
        mw_mod,
        "ConfigManager",
        lambda: ConfigManager(config_file=tmp_path / "config.json"),
    )

    win = mw_mod.MainWindow(mock_hm)
    mock_file_ops = MagicMock()
    mock_file_ops.session_active = True
    win.file_ops = mock_file_ops

    mock_thread = MagicMock()
    mock_thread.isRunning.return_value = True
    win.processing_thread = mock_thread

    event = QCloseEvent()
    win.closeEvent(event)

    assert event.isAccepted()
    mock_hm.close.assert_called_once()
    mock_file_ops.finalize_operations.assert_called_once()
    mock_thread.cancel.assert_called_once()
    win.deleteLater()
    app.processEvents()


def test_ai_classifier_safe_json_roundtrip(tmp_path):
    """T-1.5: AIFileClassifier saves and loads Naive Bayes model in safe JSON format."""
    clf = AIFileClassifier(classifier_type="naive_bayes")
    test_file = tmp_path / "invoice_january.txt"
    test_file.write_text("invoice payment tax due", encoding="utf-8")

    expected = clf.predict(test_file)
    model_file = tmp_path / "model.json"
    assert clf.save_model(model_file) is True
    assert model_file.exists()

    reloaded = AIFileClassifier(classifier_type="naive_bayes")
    assert reloaded.load_model(model_file) is True
    actual = reloaded.predict(test_file)

    assert actual["category"] == expected["category"]
    assert actual["confidence"] == expected["confidence"]


def test_ai_classifier_rejects_malicious_pickle(tmp_path):
    """T-1.5: load_model must refuse .pkl files and non-JSON payloads without executing pickle."""
    executed = {"pwned": False}

    class Exploit:
        def __reduce__(self):
            executed["pwned"] = True
            return (eval, ("1+1",))

    pkl_path = tmp_path / "evil.pkl"
    with open(pkl_path, "wb") as f:
        pickle.dump(Exploit(), f)
    # Reset flag after dumping
    executed["pwned"] = False

    clf = AIFileClassifier(classifier_type="naive_bayes")
    assert clf.load_model(pkl_path) is False
    assert executed["pwned"] is False

    # Even if renamed to .json, binary pickle bytes must fail json.load safely
    disguised_path = tmp_path / "evil.json"
    disguised_path.write_bytes(pkl_path.read_bytes())
    assert clf.load_model(disguised_path) is False
    assert executed["pwned"] is False
