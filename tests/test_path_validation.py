"""Isolated pytest suite for file path validation security features."""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.file_operations import FileOperations


@pytest.fixture
def isolated_home(tmp_path, monkeypatch):
    fake_home = tmp_path / "home"
    (fake_home / "Desktop").mkdir(parents=True)
    (fake_home / "Documents").mkdir(parents=True)
    (fake_home / "Downloads").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: fake_home))
    return fake_home


def test_path_traversal(isolated_home):
    fo = FileOperations(base_path=isolated_home / "Desktop", folder_name="TestOrg", dry_run=True)
    malicious_path = "../../../Windows/System32/config/sam"
    with pytest.raises((ValueError, FileNotFoundError)):
        fo.copy_file(malicious_path, "misc/other")


def test_system_file_protection(isolated_home):
    fo = FileOperations(base_path=isolated_home / "Desktop", folder_name="TestOrg", dry_run=True)
    system_path = "C:/Windows/System32/notepad.exe" if os.name == "nt" else "/etc/passwd"
    with pytest.raises((ValueError, FileNotFoundError, RuntimeError)):
        fo.copy_file(system_path, "misc/other")


def test_hidden_file_protection(isolated_home):
    fo = FileOperations(base_path=isolated_home / "Desktop", folder_name="TestOrg", dry_run=True)
    hidden_file = isolated_home / ".gitconfig"
    hidden_file.write_text("[user]\nname=test", encoding="utf-8")
    with pytest.raises((ValueError, RuntimeError)):
        fo.copy_file(hidden_file, "misc/other")


def test_normal_operations(isolated_home):
    test_file = isolated_home / "Desktop" / "test_file.txt"
    test_file.write_text("This is a test file for validation", encoding="utf-8")
    fo = FileOperations(base_path=isolated_home / "Desktop", folder_name="TestOrg", dry_run=True)
    result = fo.copy_file(str(test_file), "documents/text")
    assert result is not None
    assert result.name == "test_file.txt"


def test_allowed_directories(isolated_home, tmp_path):
    extra_dir = tmp_path / "external_allowed"
    extra_dir.mkdir()
    test_file = extra_dir / "test_allowed.txt"
    test_file.write_text("Test file for allowed directories", encoding="utf-8")
    fo = FileOperations(
        base_path=isolated_home / "Desktop",
        folder_name="TestOrg",
        dry_run=True,
        allowed_dirs=[str(extra_dir)],
    )
    result = fo.copy_file(str(test_file), "documents/text")
    assert result is not None


@pytest.mark.parametrize(
    "rel_parts",
    [
        (".ssh", "authorized_keys"),
        (".config", "app", "settings.ini"),
        (".gnupg", "private-keys-v1.d", "key.gpg"),
        (".aws", "credentials"),
        (".docker", "config.json"),
        (".kube", "config"),
    ],
)
def test_sensitive_dirs_blocked(isolated_home, rel_parts):
    fo = FileOperations(base_path=isolated_home / "Desktop", folder_name="TestOrg", dry_run=True)
    target = isolated_home.joinpath(*rel_parts)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("secret", encoding="utf-8")
    with pytest.raises(ValueError, match="sensitive"):
        fo._validate_path(str(target), must_exist=False, operation_type="test")
