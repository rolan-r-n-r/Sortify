"""Regression tests for T-3.3 timeout leaks, extraction safety, and async commands."""

import threading
import time
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication
import pytest

from core.ai_categorizer import AIFileClassifier, _run_with_timeout
from ui.main_window import CommandExecuteThread, CommandParseThread


def test_run_with_timeout_does_not_block_on_stuck_worker():
    release = threading.Event()

    def stuck_worker():
        release.wait(timeout=3.0)
        return "done"

    start = time.monotonic()
    with pytest.raises(TimeoutError):
        _run_with_timeout(stuck_worker, timeout_seconds=0.15)
    elapsed = time.monotonic() - start
    release.set()

    # Must return promptly rather than waiting 3s in ThreadPoolExecutor.__exit__
    assert elapsed < 0.75


def test_legacy_doc_not_routed_to_python_docx_and_corrupt_pdf_safe(tmp_path):
    doc_file = tmp_path / "legacy_contract.doc"
    doc_file.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1legacy binary")

    bad_pdf = tmp_path / "corrupt_invoice.pdf"
    bad_pdf.write_bytes(b"NOT A VALID PDF STREAM")

    clf = AIFileClassifier(classifier_type="naive_bayes")

    with patch.object(clf, "_extract_docx_text") as mock_docx:
        features = clf.extract_features(doc_file)
        mock_docx.assert_not_called()
        assert "legacy" in features

    pdf_features = clf.extract_features(bad_pdf)
    assert "corrupt" in pdf_features
    assert clf._extract_pdf_text(bad_pdf) is None


def test_encrypted_pdf_handled_cleanly(tmp_path):
    pdf_file = tmp_path / "secret.pdf"
    pdf_file.write_bytes(b"%PDF-1.4\n%fake")

    clf = AIFileClassifier(classifier_type="naive_bayes")

    class EncryptedReader:
        is_encrypted = True
        pages = []

        def __init__(self, fh):
            pass

        def decrypt(self, password):
            return 0  # Wrong/empty password

    with patch("core.ai_categorizer.PdfReader", EncryptedReader):
        assert clf._extract_pdf_text(pdf_file) is None


def test_async_command_threads_emit_results_on_worker_thread():
    app = QApplication.instance() or QApplication([])

    main_tid = threading.get_ident()
    worker_tids = []

    class FakeParser:
        def parse_command(self, text):
            worker_tids.append(threading.get_ident())
            return {"action": "find", "raw": text}

        def execute_command(self, parsed, file_ops):
            worker_tids.append(threading.get_ident())
            return True, f"Found for {parsed['action']}"

    parser = FakeParser()

    parse_thread = CommandParseThread(parser, "find my pdfs")
    parsed_results = []
    parse_thread.finished.connect(parsed_results.append)
    parse_thread.start()
    assert parse_thread.wait(5000)
    app.processEvents()
    assert parsed_results == [{"action": "find", "raw": "find my pdfs"}]

    exec_thread = CommandExecuteThread(parser, parsed_results[0], None)
    exec_results = []
    exec_thread.finished.connect(lambda ok, msg: exec_results.append((ok, msg)))
    exec_thread.start()
    assert exec_thread.wait(5000)
    app.processEvents()
    assert exec_results == [(True, "Found for find")]

    assert all(tid != main_tid for tid in worker_tids)
