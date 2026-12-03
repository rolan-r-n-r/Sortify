"""Packaging, cross-platform dependency manifest, and build tests for T-5.4."""

from pathlib import Path
import platform
import subprocess
import sys
from unittest.mock import patch

from PIL import Image

from core import paths as paths_mod
from ui.theme_manager import ThemeManager


ROOT = Path(__file__).parent.parent


def test_requirements_and_pyproject_cross_platform_markers():
    req_text = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert "pypdf>=" in req_text
    assert "PyPDF2" not in req_text
    assert "pywin32>=306; sys_platform == 'win32'" in req_text
    assert "pywin32-ctypes>=0.2.3; sys_platform == 'win32'" in req_text
    assert "pyinstaller" not in req_text.lower()

    build_req = (ROOT / "requirements-build.txt").read_text(encoding="utf-8")
    assert "pyinstaller" in build_req.lower()

    dev_req = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
    assert "pytest" in dev_req.lower()

    pyproject_text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'name = "Sortify"' in pyproject_text
    assert 'sortify = "main:main"' in pyproject_text


def test_build_script_imports_without_win32_and_never_touches_user_db(tmp_path):
    # Verify build_tools/build.py imports cleanly even when win32security & PyInstaller are absent
    code = (
        "import sys; "
        "sys.modules['win32security'] = None; "
        "sys.modules['ntsecuritycon'] = None; "
        "sys.modules['PyInstaller'] = None; "
        "import build_tools.build as b; "
        "assert hasattr(b, 'get_pyinstaller_args')"
    )
    res = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr

    build_src = (ROOT / "build_tools" / "build.py").read_text(encoding="utf-8")
    assert "create_database_in_user_dir" not in build_src

    import build_tools.build as build_mod

    with patch.object(platform, "system", return_value="Linux"):
        args_linux = build_mod.get_pyinstaller_args()
        assert "win32security" not in args_linux
        assert "pypdf" in args_linux
        assert "sentence_transformers" in args_linux

    with patch.object(platform, "system", return_value="Windows"):
        args_win = build_mod.get_pyinstaller_args()
        assert "win32security" in args_win


def test_theme_manager_frozen_meipass_resolution(tmp_path, monkeypatch):
    fake_res = tmp_path / "resources"
    fake_res.mkdir()
    (fake_res / "theme.qss").write_text("QWidget { color: @text_primary; }", encoding="utf-8")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)

    qss = ThemeManager().get_stylesheet()
    assert "color: #ffffff;" in qss


def test_app_icon_png_resized_and_spec_contains_runtime_hiddenimports():
    icon_path = ROOT / "resources" / "icons" / "app_icon.png"
    assert icon_path.stat().st_size < 500_000
    with Image.open(icon_path) as im:
        assert im.size[0] <= 512

    spec_text = (ROOT / "Sortify.exe.spec").read_text(encoding="utf-8")
    for mod in ("pypdf", "docx", "sentence_transformers", "sys.platform == 'win32'"):
        assert mod in spec_text
