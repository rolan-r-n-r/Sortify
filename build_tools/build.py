import platform
import os
from pathlib import Path


def get_platform_config():
    """Get platform-specific configuration"""
    system = platform.system().lower()
    
    configs = {
        'darwin': {  # macOS
            'extension': '.app',
            'icon': 'resources/icons/app_icon.icns' if os.path.exists('resources/icons/app_icon.icns') else 'resources/icons/app_icon.png',
            'separator': ':',
            'extra_args': ['--target-architecture', 'universal2']
        },
        'linux': {
            'extension': '',
            'icon': 'resources/icons/app_icon.png',
            'separator': ':',
            'extra_args': []
        },
        'windows': {
            'extension': '.exe',
            'icon': 'resources/icons/app_icon.ico' if os.path.exists('resources/icons/app_icon.ico') else 'resources/icons/app_icon.png',
            'separator': ';',
            'extra_args': []
        }
    }
    
    return configs.get(system, configs['windows'])


def get_pyinstaller_args():
    """Assemble cross-platform PyInstaller arguments without mutating user AppData."""
    config = get_platform_config()
    system = platform.system().lower()
    app_name = f"Sortify{config['extension']}"

    args = [
        'main.py',
        '--name', app_name,
        '--icon', config['icon'],
        '--windowed',
        '--clean',
        '--noconfirm',
        '--noupx',
        '--add-data', f"resources/icons/*.png{config['separator']}resources/icons",
        '--add-data', f"resources/theme.qss{config['separator']}resources",
        '--additional-hooks-dir', 'build_tools/hooks',
        '--hidden-import', 'sqlite3',
        '--hidden-import', 'sqlite3.dbapi2',
        '--hidden-import', 'pypdf',
        '--hidden-import', 'docx',
        '--hidden-import', 'sentence_transformers',
        '--hidden-import', 'apscheduler.triggers.cron',
        '--hidden-import', 'apscheduler.triggers.interval',
        '--hidden-import', 'watchdog.observers',
        '--hidden-import', 'sklearn.neighbors._partition_nodes',
        '--hidden-import', 'sklearn.utils._cython_blas',
        '--hidden-import', 'sklearn.neighbors._quad_tree',
        '--hidden-import', 'sklearn.tree._utils',
        '--hidden-import', 'spacy.kb',
        '--hidden-import', 'spacy.tokens',
        '--hidden-import', 'spacy.lang.en',
        '--hidden-import', 'en_core_web_sm',
        '--hidden-import', 'en_core_web_sm.load',
        '--hidden-import', 'spacy_legacy',
        '--hidden-import', 'spacy_legacy.architectures',
        '--hidden-import', 'PIL.Image',
        '--hidden-import', 'PIL._tkinter_finder',
        '--hidden-import', 'numpy.random.common',
        '--hidden-import', 'numpy.random.bounded_integers',
        '--hidden-import', 'numpy.random.entropy',
        '--hidden-import', 'cymem',
        '--hidden-import', 'cymem.cymem',
        '--hidden-import', 'preshed',
        '--hidden-import', 'preshed.maps',
        '--hidden-import', 'blis',
        '--hidden-import', 'blis.py',
        '--hidden-import', 'thinc',
        '--hidden-import', 'thinc.api',
        '--exclude-module', 'PyQt5',
        '--exclude-module', 'PyQt5.QtCore',
        '--exclude-module', 'PyQt5.QtGui',
        '--exclude-module', 'PyQt5.QtWidgets',
        '--exclude-module', 'PySide6',
        '--exclude-module', 'PySide6.QtCore',
        '--exclude-module', 'PySide6.QtGui',
        '--exclude-module', 'PySide6.QtWidgets',
        '--exclude-module', 'PySide2',
        '--exclude-module', 'PySide2.QtCore',
        '--exclude-module', 'PySide2.QtGui',
        '--exclude-module', 'PySide2.QtWidgets',
        '--collect-all', 'numpy',
        '--collect-all', 'thinc',
        '--collect-all', 'spacy',
        '--collect-all', 'blis',
        '--collect-all', 'cymem',
        '--collect-all', 'preshed',
    ]

    if system == 'windows':
        for win_mod in ('win32security', 'ntsecuritycon', 'win32api', 'win32event'):
            args.extend(['--hidden-import', win_mod])

    args.extend(config['extra_args'])
    return args


def build_application():
    """Build the application using PyInstaller (never touches host user AppData DB)."""
    try:
        import PyInstaller.__main__

        print("Building application...")
        args = get_pyinstaller_args()
        PyInstaller.__main__.run(args)
        config = get_platform_config()
        print(f"Application built successfully: Sortify{config['extension']}")
        return True
    except Exception as e:
        print(f"Error building application: {e}")
        return False


if __name__ == "__main__":
    raise SystemExit(0 if build_application() else 1)
