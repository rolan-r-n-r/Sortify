"""Regression tests for T-1.6: destination path validation, case-insensitive sensitive dirs, symlinks, and CommandParser routing."""

import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.command_parser import CommandParser
from core.config_manager import ConfigManager
from core.file_operations import FileOperations
from core.history import HistoryManager


@pytest.fixture
def sec_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "app_data"
    data_dir.mkdir()
    db_path = data_dir / "history.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            file_name TEXT NOT NULL,
            original_path TEXT NOT NULL,
            new_path TEXT NOT NULL,
            file_size INTEGER,
            operation_type TEXT,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
            status TEXT DEFAULT 'success',
            session_id TEXT
        )
        """
    )
    conn.commit()
    conn.close()

    old_instance = HistoryManager._instance
    old_pid = HistoryManager._owner_pid
    HistoryManager._instance = None
    HistoryManager._owner_pid = None
    monkeypatch.setattr("core.history.get_data_dir", lambda: data_dir)

    hm = HistoryManager()
    cm = ConfigManager(config_file=tmp_path / "config" / "config.json")
    src = tmp_path / "src"
    src.mkdir()
    dest_base = tmp_path / "dest"
    dest_base.mkdir()

    fo = FileOperations(
        base_path=dest_base,
        folder_name="Organized",
        skip_confirmations=True,
        allowed_dirs=[src],
        config_manager=cm,
        history_manager=hm,
    )
    yield tmp_path, src, dest_base, fo, hm

    hm.close()
    HistoryManager._instance = old_instance
    HistoryManager._owner_pid = old_pid


@pytest.mark.parametrize(
    "bad_dest",
    [
        "../../.ssh",
        "../outside",
        "documents/../../escape",
        "/etc/passwd",
        "C:/Windows/System32",
        "D:drive_relative",
        "bad\x00dest",
        "",
    ],
)
def test_move_and_copy_reject_unsafe_destination_paths(sec_env, bad_dest):
    tmp_path, src, _, fo, _ = sec_env
    f = src / "note.txt"
    f.write_text("hello", encoding="utf-8")

    with pytest.raises(ValueError):
        fo.move_file(f, bad_dest, skip_confirmation=True)
    assert f.exists()

    with pytest.raises(ValueError):
        fo.copy_file(f, bad_dest)


def test_case_insensitive_sensitive_dirs_blocked(sec_env, monkeypatch):
    tmp_path, src, _, fo, _ = sec_env
    fake_home = tmp_path / "fake_home"
    sensitive_file = fake_home / "appdata" / "secret.txt"
    sensitive_file.parent.mkdir(parents=True)
    sensitive_file.write_text("token", encoding="utf-8")

    # Add fake_home to allowed_dirs and simulate home
    fo.allowed_dirs.append(fake_home.resolve())
    monkeypatch.setattr(Path, "home", staticmethod(lambda: fake_home))

    with pytest.raises(ValueError, match="sensitive"):
        fo._validate_path(sensitive_file, must_exist=True, operation_type="move")


def test_hidden_dot_directory_blocked(sec_env):
    _, src, _, fo, _ = sec_env
    git_cfg = src / ".git" / "config"
    git_cfg.parent.mkdir()
    git_cfg.write_text("[core]", encoding="utf-8")

    with pytest.raises(ValueError, match="hidden directory"):
        fo._validate_path(git_cfg, must_exist=True, operation_type="move")


def test_symlink_source_rejected(sec_env):
    _, src, _, fo, _ = sec_env
    target = src / "real.txt"
    target.write_text("real", encoding="utf-8")
    link = src / "link.txt"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("Symlink creation requires elevated privileges on this Windows host")

    with pytest.raises(ValueError, match="symbolic link"):
        fo._validate_path(link, must_exist=True, operation_type="move")


def test_command_parser_blocks_organize_traversal_and_logs_rename(sec_env):
    _, _, _, fo, hm = sec_env
    parser = CommandParser()

    # Traversal in organize source must fail safely
    ok, msg = parser._execute_organize_command({"action": "organize", "source": "../../etc"}, fo)
    assert ok is False

    # Rename inside base_dir must go through file_ops.rename_file and log to history
    doc = fo.base_dir / "sample.txt"
    doc.write_text("content", encoding="utf-8")
    ok_ren, _ = parser._execute_rename_command({"action": "rename", "pattern": "lowercase"}, fo)
    # Wait: sample.txt is already lowercase, use uppercase!
    ok_ren, _ = parser._execute_rename_command({"action": "rename", "pattern": "uppercase"}, fo)
    assert ok_ren is True
    assert len(hm.get_operations_with_id(limit=10)) >= 1
