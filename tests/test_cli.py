"""Regression tests for T-4.3 headless CLI mode in main.py."""

import os
from pathlib import Path
from unittest.mock import patch

import main as app_main


def test_parse_arguments_supports_new_flags():
    args = app_main.parse_arguments([
        "--yes",
        "--recursive",
        "--source", "/tmp/in",
        "--dest", "/tmp/out",
        "--folder", "Sorted",
        "--organize",
        "--command", "find all pdfs",
    ])
    assert args.yes is True
    assert args.recursive is True
    assert args.organize is True
    assert args.command == "find all pdfs"
    assert args.folder == "Sorted"


def test_cli_organize_without_source_returns_error_not_gui():
    with patch("sys.argv", ["main.py", "--organize"]):
        exit_code = app_main.main()
    assert exit_code == 1


def test_cli_dry_run_and_recursive_execution_no_empty_category_folders(tmp_path):
    src = tmp_path / "source_box"
    sub = src / "nested"
    sub.mkdir(parents=True)
    (src / "a.pdf").write_bytes(b"%PDF-1.4\na")
    (sub / "b.py").write_text("print('hi')", encoding="utf-8")

    dest = tmp_path / "dest_box"
    dest.mkdir()

    # Dry-run should preview without modifying filesystem
    dry_args = app_main.parse_arguments([
        "--dry-run", "--source", str(src), "--dest", str(dest), "--folder", "Out", "--recursive"
    ])
    assert app_main.run_cli_mode(dry_args) == 0
    assert (src / "a.pdf").exists()
    assert (sub / "b.py").exists()
    assert not (dest / "Out").exists()

    # Real run with --yes and --recursive
    real_args = app_main.parse_arguments([
        "--yes", "--source", str(src), "--dest", str(dest), "--folder", "Out", "--organize", "--recursive"
    ])
    assert app_main.run_cli_mode(real_args) == 0
    assert (dest / "Out" / "documents" / "pdf" / "a.pdf").exists()
    assert (dest / "Out" / "code" / "python" / "b.py").exists()
    # Unneeded category folders like audio/archives must NOT be created upfront
    assert not (dest / "Out" / "audio").exists()
    assert not (dest / "Out" / "archives").exists()


def test_cli_tilde_expansion_and_command_mode(tmp_path, monkeypatch):
    fake_home = tmp_path / "fake_home"
    src = fake_home / "inbox"
    dest = fake_home / "out"
    src.mkdir(parents=True)
    dest.mkdir(parents=True)
    (src / "invoice.pdf").write_bytes(b"%PDF-1.4\ninv")

    monkeypatch.setenv("USERPROFILE", str(fake_home))
    monkeypatch.setenv("HOME", str(fake_home))

    args = app_main.parse_arguments([
        "--yes", "--source", "~/inbox", "--dest", "~/out", "--folder", "Sorted", "--organize"
    ])
    assert app_main.run_cli_mode(args) == 0
    assert (dest / "Sorted" / "documents" / "pdf" / "invoice.pdf").exists()

    # Natural-language CLI command mode
    cmd_args = app_main.parse_arguments([
        "--command", "find all documents", "--source", str(dest / "Sorted")
    ])
    assert app_main.run_cli_mode(cmd_args) == 0
