"""
core/file_utils.py
~~~~~~~~~~~~~~~~~~
Shared file-utility helpers used across the Sortify core modules.

Keep this module import-light (stdlib only) so it can be imported at the
top of any module without triggering heavy optional dependencies.
"""

import functools
import logging
import os
import re
from pathlib import Path
from typing import Iterator, Optional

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
    it does **not** open the file.  Use :func:`is_binary_file` for a
    content-based heuristic when you need higher confidence.

    Args:
        file_path: A :class:`~pathlib.Path` (or anything with a ``.suffix``
                   attribute).

    Returns:
        ``True`` if the suffix is in ``_TEXT_EXTENSIONS``, ``False`` otherwise.
    """
    return Path(file_path).suffix.lower() in _TEXT_EXTENSIONS


# ---------------------------------------------------------------------------
# Binary-file detection — single source of truth across the codebase.
# ---------------------------------------------------------------------------
# Merges the two previous private implementations:
#   • ai_categorizer.py  _is_binary_file  – null bytes + non-printable ratio
#   • file_operations.py _is_binary_file  – null bytes + magic bytes + ratio
# The richer file_operations.py approach is used as the canonical version.

#: Characters that are acceptable in plain-text files.  Includes the full
#: Latin-1 range (0x80–0xFF) so extended-ASCII / ISO-8859 files are not
#: mis-classified as binary.
_TEXT_CHARS: frozenset[int] = frozenset(
    {7, 8, 9, 10, 12, 13, 27}          # common control chars (bell, bs, ht, lf, ff, cr, esc)
    | set(range(0x20, 0x7F))            # printable ASCII
    | set(range(0x80, 0x100))           # Latin-1 / high-byte text
)

#: Leading byte sequences that unambiguously identify binary formats.
_BINARY_SIGNATURES: tuple[bytes, ...] = (
    b'\x89PNG',         # PNG image
    b'\xFF\xD8\xFF',    # JPEG image
    b'GIF87a',          # GIF (legacy)
    b'GIF89a',          # GIF (modern)
    b'BM',              # BMP image
    b'RIFF',            # RIFF container (WAV, AVI …)
    b'\x1F\x8B',        # GZIP archive
    b'PK\x03\x04',      # ZIP archive (also DOCX, XLSX, JAR …)
    b'\x7FELF',         # ELF executable / shared library
    b'MZ',              # Windows PE executable / DLL
    b'%PDF',            # PDF (may contain binary streams)
)


def is_binary_file(file_path: Path, sample_size: int = 8192) -> bool:
    """Return *True* if *file_path* appears to be a binary file.

    Detection runs three checks in order, returning as soon as one matches:

    1. **Null bytes** — the fastest, most reliable indicator.
    2. **Magic-byte signatures** — ten common binary format headers.
    3. **Non-printable ratio** — if >30 % of sampled bytes are outside the
       accepted text-character set the file is considered binary.

    Only the first *sample_size* bytes (default 8 KiB) are read, so the
    function is efficient even for large files.

    Args:
        file_path: Path to the file to inspect.
        sample_size: Number of bytes to sample (default: 8 192).

    Returns:
        ``True`` if the file appears to be binary, ``False`` if it looks like
        plain text.  Returns ``True`` on I/O errors (safe default).
    """
    try:
        with open(file_path, 'rb') as fh:
            chunk = fh.read(sample_size)
    except Exception as exc:
        logging.debug("is_binary_file: could not read %s — %s", file_path, exc)
        return True  # Treat unreadable files as binary (safe default)

    # Empty file → treat as text (no binary content)
    if not chunk:
        return False

    # 1. Null bytes are essentially never found in plain-text files.
    if b'\x00' in chunk:
        return True

    # 2. Known binary-format magic bytes.
    for sig in _BINARY_SIGNATURES:
        if chunk.startswith(sig):
            return True

    # 3. Non-printable character ratio.
    non_text = sum(1 for byte in chunk if byte not in _TEXT_CHARS)
    return (non_text / len(chunk)) > 0.30


@functools.lru_cache(maxsize=512)
def _compile_filename_token_pattern(pattern: str) -> re.Pattern:
    """Compile a boundary-aware regex for filename keyword/code matching."""
    cleaned = pattern.strip().lower()
    if not cleaned:
        return re.compile(r'(?!x)x')
    tokens = cleaned.split()
    body = r'[_\-\s]+'.join(re.escape(tok) for tok in tokens)
    left = r'(?:^|[^a-z])' if cleaned[0].isalpha() else ''
    right = r'(?:$|[^a-z])' if cleaned[-1].isalpha() else ''
    return re.compile(left + body + right)


def matches_filename_patterns(file_name: str, patterns) -> bool:
    """Return True if *file_name* stem matches any boundary-safe pattern."""
    if not patterns:
        return False
    stem = Path(file_name).stem.lower()
    return any(_compile_filename_token_pattern(p).search(stem) for p in patterns if p)


def iter_files_scandir(
    directory: Path,
    recursive: bool = True,
    max_files: Optional[int] = None,
) -> Iterator[Path]:
    """Stream non-symlink files inside *directory* via ``os.scandir``."""
    count = 0
    stack = [Path(directory)]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                subdirs = []
                for entry in it:
                    if max_files is not None and count >= max_files:
                        return
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_file(follow_symlinks=False):
                            count += 1
                            yield Path(entry.path)
                        elif recursive and entry.is_dir(follow_symlinks=False):
                            subdirs.append(Path(entry.path))
                    except OSError:
                        continue
                # Preserve natural traversal order cleanly
                if subdirs:
                    stack.extend(reversed(subdirs))
        except OSError:
            continue
