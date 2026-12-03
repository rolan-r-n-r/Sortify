"""Cross-platform application paths and restrictive permission helpers."""

import logging
import os
import stat
import sys
from pathlib import Path

logger = logging.getLogger("Sortify.Paths")


def get_base_path() -> Path:
    """Return application root directory (_MEIPASS or executable dir if frozen, repo root otherwise)."""
    if getattr(sys, "frozen", False):
        if getattr(sys, "_MEIPASS", None):
            return Path(sys._MEIPASS)
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def get_app_data_root() -> Path:
    """Return OS-appropriate user application data root directory."""
    env_override = os.environ.get("SORTIFY_DATA_DIR")
    if env_override:
        root = Path(env_override)
    elif sys.platform == "win32":
        app_data = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        root = Path(app_data) / "Sortify"
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support" / "Sortify"
    else:
        xdg_data = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
        root = Path(xdg_data) / "sortify"

    root.mkdir(parents=True, exist_ok=True)
    enforce_private_permissions(root, is_dir=True)
    return root


def get_data_dir() -> Path:
    """Return the directory storing runtime database and model data."""
    env_override = os.environ.get("SORTIFY_DATA_DIR")
    if env_override:
        data_dir = Path(env_override)
    elif getattr(sys, "frozen", False):
        data_dir = get_app_data_root() / "data"
    else:
        data_dir = get_base_path() / "data"

    data_dir.mkdir(parents=True, exist_ok=True)
    enforce_private_permissions(data_dir, is_dir=True)
    return data_dir


def get_config_dir() -> Path:
    """Return directory storing config.json and categories.json."""
    env_override = os.environ.get("SORTIFY_CONFIG_DIR")
    if env_override:
        cfg_dir = Path(env_override)
    elif getattr(sys, "frozen", False):
        if sys.platform == "win32" or sys.platform == "darwin":
            cfg_dir = get_app_data_root()
        else:
            xdg_cfg = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
            cfg_dir = Path(xdg_cfg) / "sortify"
    else:
        cfg_dir = Path.home() / ".sortify"

    cfg_dir.mkdir(parents=True, exist_ok=True)
    enforce_private_permissions(cfg_dir, is_dir=True)
    return cfg_dir


def get_safety_dir() -> Path:
    """Return directory storing safety backups."""
    safety_dir = get_config_dir() / "safety"
    safety_dir.mkdir(parents=True, exist_ok=True)
    enforce_private_permissions(safety_dir, is_dir=True)
    return safety_dir


def get_log_file() -> Path:
    """Return the debug/application log file path."""
    return get_app_data_root() / "debug.log"


def enforce_private_permissions(path: Path, is_dir: bool = False) -> bool:
    """Set owner-only permissions on sensitive Sortify files/directories.

    Never grants Everyone/world read or write access.
    """
    try:
        p = Path(path)
        if not p.exists():
            return False

        if os.name == "nt":
            # Ensure file is not marked read-only for the current owner
            if not is_dir:
                current_mode = p.stat().st_mode
                if current_mode & stat.S_IREAD and not (current_mode & stat.S_IWRITE):
                    os.chmod(str(p), stat.S_IREAD | stat.S_IWRITE)
            return True
        else:
            os.chmod(str(p), 0o700 if is_dir else 0o600)
            return True
    except Exception as exc:
        logger.warning(f"Could not enforce private permissions on {path}: {exc}")
        return False
