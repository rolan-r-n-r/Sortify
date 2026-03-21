"""
core/file_utils.py
~~~~~~~~~~~~~~~~~~
Shared file-utility helpers used across the Sortify core modules.

Keep this module import-light (stdlib only) so it can be imported at the
top of any module without triggering heavy optional dependencies.
"""

from pathlib import Path

# ---------------------------------------------------------------------------
# Text-file extension set — single source of truth across the codebase.
# ---------------------------------------------------------------------------
# Canonical list taken from AIFileClassifier._is_text_file (ai_categorizer.py)
# and FileOperations._is_text_file (file_operations.py), which were identical.
# categorization.py previously relied on mimetypes.guess_type(); the explicit
# list is preferred for categorisation because it is deterministic and works
# regardless of the host OS mime-type database.
_TEXT_EXTENSIONS: frozenset[str] = frozenset([
    # Documentation / markup
    '.txt', '.md', '.rst', '.rtf', '.tex', '.adoc', '.wiki',
    # Structured data
    '.csv', '.tsv', '.json', '.xml', '.yaml', '.yml', '.toml',
    '.ini', '.cfg', '.conf',
    # Web
    '.html', '.htm', '.css', '.scss', '.sass', '.less',
    '.js', '.jsx', '.ts', '.tsx',
    # Programming languages
    '.py', '.java', '.c', '.cpp', '.h', '.hpp', '.cs', '.php',
    '.rb', '.pl', '.swift', '.go', '.rs', '.kt', '.scala',
    '.sh', '.bash', '.ps1', '.bat', '.sql',
    # Logs / environment / properties
    '.log', '.properties', '.env',
])


def is_text_file(file_path: Path) -> bool:
    """Return *True* if *file_path* has a well-known plain-text extension.

    This is a fast, deterministic check based solely on the file suffix —
    it does **not** open the file.  Use :func:`FileOperations._is_binary_file`
    for a content-based heuristic when you need higher confidence.

    Args:
        file_path: A :class:`~pathlib.Path` (or anything with a ``.suffix``
                   attribute).

    Returns:
        ``True`` if the suffix is in ``_TEXT_EXTENSIONS``, ``False`` otherwise.
    """
    return Path(file_path).suffix.lower() in _TEXT_EXTENSIONS
