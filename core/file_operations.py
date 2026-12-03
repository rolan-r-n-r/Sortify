import os
import errno
import ntpath
import shutil
import tempfile
from pathlib import Path
from datetime import datetime
from contextlib import contextmanager
# NOTE: HistoryManager is intentionally NOT imported at module level.
# It is injected via the `history_manager` parameter of __init__, or lazily
# imported inside __init__ as a fallback.  This breaks the potential circular
# import chain: main_window → file_operations → history → (anything back).
from .safety_manager import SafetyManager
from .file_utils import is_text_file as _is_text_file_util, is_binary_file as _is_binary_file_util
from .duplicate_finder import DuplicateFinder
import logging
import concurrent.futures
import threading

# Create module-specific logger
logger = logging.getLogger('Sortify.FileOperations')

# Shared thread pool for I/O operations (initialized lazily)
_io_executor = None
_executor_lock = threading.Lock()

def _timeout_wrapper(func, args=(), kwargs=None, timeout=5.0, default=None):
    """
    Execute a function with a timeout using threading.
    
    This is a Windows-compatible timeout wrapper since signal.alarm() is not available.
    If the function doesn't complete within the timeout, raises TimeoutError.
    
    Args:
        func: Function to execute
        args: Tuple of positional arguments
        kwargs: Dict of keyword arguments
        timeout: Maximum time to wait in seconds (default: 5.0)
        default: Default value to return on timeout (if None, raises TimeoutError)
    
    Returns:
        Result of the function call
        
    Raises:
        TimeoutError: If function execution exceeds timeout
    """
    if kwargs is None:
        kwargs = {}
    
    result = [default]  # Mutable container to store result
    exception = [None]  # Store any exception that occurs
    
    def target():
        try:
            result[0] = func(*args, **kwargs)
        except Exception as e:
            exception[0] = e
    
    thread = threading.Thread(target=target)
    thread.daemon = True
    thread.start()
    thread.join(timeout)
    
    if thread.is_alive():
        # Thread is still running, timeout occurred
        # Note: We can't forcefully kill the thread in Python, but we can return/raise
        # The thread will eventually complete, but we don't wait for it
        raise TimeoutError(f"Operation timed out after {timeout} seconds")
    
    if exception[0] is not None:
        raise exception[0]
    
    return result[0]

def get_io_executor():
    """Get or create the shared I/O executor for non-blocking file operations"""
    global _io_executor
    if _io_executor is None:
        with _executor_lock:
            if _io_executor is None:
                # Use up to 4 threads for I/O operations
                _io_executor = concurrent.futures.ThreadPoolExecutor(
                    max_workers=4,
                    thread_name_prefix='FileIO'
                )
    return _io_executor

def _read_file_sync(file_path, max_chars=1000, timeout=5.0):
    """
    Synchronous file reading helper with timeout enforcement - runs in thread pool
    
    This function prevents indefinite blocking when reading from:
    - Disconnected network mounts
    - Slow network drives  
    - Hung file handles
    - Unresponsive disks
    
    Args:
        file_path: Path object to read
        max_chars: Maximum characters to read (default: 1000)
        timeout: Maximum time to wait for file read in seconds (default: 5.0)
        
    Returns:
        str: File content (up to max_chars)
        
    Raises:
        TimeoutError: If file read exceeds timeout duration
        OSError: If file cannot be opened or read
        UnicodeDecodeError: If file content cannot be decoded as UTF-8
    """
    def _do_read():
        with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
            return f.read(max_chars)
    
    try:
        return _timeout_wrapper(_do_read, timeout=timeout)
    except TimeoutError:
        # Re-raise with more context about the specific file
        raise TimeoutError(
            f"Timeout reading file '{file_path.name}' after {timeout} seconds. "
            f"The file may be on a slow network drive or the disk may be unresponsive."
        )


class FileOperations:
    # Security: Blacklist of sensitive directories that should never be accessed
    # These directories typically contain credentials, keys, or security-critical configuration
    SENSITIVE_DIRS = {
        '.ssh',         # SSH keys and configuration
        '.gnupg',       # GPG keys
        '.config',      # Application configurations (may contain credentials)
        '.aws',         # AWS credentials
        '.azure',       # Azure credentials
        '.gcp',         # Google Cloud credentials
        '.kube',        # Kubernetes configuration and credentials
        '.docker',      # Docker credentials
        'AppData',      # Windows application data (may contain credentials)
        '.password',    # Password stores
        '.cert',        # Certificate stores
        '.key',         # Private key stores
        '.gpg',         # GPG alternative location
        '.local',       # Local application data (may contain sensitive info)
        '.mozilla',     # Firefox profiles (may contain saved passwords)
        '.thunderbird', # Thunderbird profiles
    }
    
    def setup_organization(self, parent=None, max_attempts=3):
        """
        Prompt user for organization folder details and validate the path using GUI dialogs
        
        Args:
            parent: Parent widget for the dialogs
            max_attempts: Maximum number of attempts to set up organization (default: 3)
            
        Returns:
            tuple: (base_path, folder_name) containing validated path and folder name, or (None, None) if failed
        """
        from PyQt6.QtWidgets import QMessageBox, QInputDialog, QFileDialog
        for attempt in range(max_attempts):
            try:
                # Step 1: Choose Location
                location_options = [
                    "Desktop (~/Desktop)",
                    "Documents (~/Documents)",
                    "Custom Path",
                    "Root Drive (C:/)"
                ]
                
                location, ok = QInputDialog.getItem(
                    parent,
                    "Organization Folder Location",
                    "Where would you like to create your organization folder?",
                    location_options,
                    0,  # Default to first option
                    False  # Not editable
                )
                
                if not ok:
                    return None, None
                    
                if "Desktop" in location:
                    base_path = os.path.expanduser("~/Desktop")
                elif "Documents" in location:
                    base_path = os.path.expanduser("~/Documents")
                elif "Custom Path" in location:
                    base_path = QFileDialog.getExistingDirectory(
                        parent,
                        "Select Custom Location",
                        os.path.expanduser("~")
                    )
                    if not base_path:  # User cancelled
                        return None, None
                else:  # Root Drive
                    base_path = "C:/"
                
                # Step 2: Name Your Organization Folder
                name_options = [
                    "Organized Files",
                    "My Files",
                    "File System",
                    "Custom Name"
                ]
                
                name_choice, ok = QInputDialog.getItem(
                    parent,
                    "Organization Folder Name",
                    "Choose a name for your organization folder:",
                    name_options,
                    0,  # Default to first option
                    False  # Not editable
                )
                
                if not ok:
                    return None, None
                    
                if name_choice == "Custom Name":
                    folder_name, ok = QInputDialog.getText(
                        parent,
                        "Custom Folder Name",
                        "Enter your custom folder name:"
                    )
                    if not ok or not folder_name:
                        return None, None
                else:
                    folder_name = name_choice
                
                # Validate the path
                full_path = Path(base_path) / folder_name
                
                if full_path.exists():
                    response = QMessageBox.question(
                        parent,
                        "Folder Already Exists",
                        f"Folder '{folder_name}' already exists at {base_path}. Use existing folder?",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.No
                    )
                    
                    if response != QMessageBox.StandardButton.Yes:
                        continue  # Try again
                else:
                    # Test if we can create the folder
                    try:
                        full_path.mkdir(parents=True)
                        full_path.rmdir()  # Remove the test directory
                    except PermissionError:
                        if attempt == max_attempts - 1:
                            QMessageBox.critical(
                                parent,
                                "Error",
                                "Unable to create folder after multiple attempts.\nPlease check your permissions."
                            )
                            return None, None
                        QMessageBox.critical(
                            parent,
                            "Permission Error",
                            f"No permission to create folder at {base_path}\nPlease choose a different location."
                        )
                        continue  # Try again
                    except Exception as e:
                        if attempt == max_attempts - 1:
                            QMessageBox.critical(
                                parent,
                                "Error",
                                f"Unable to create folder after multiple attempts.\nLast error: {str(e)}"
                            )
                            return None, None
                        QMessageBox.critical(
                            parent,
                            "Error",
                            f"Error creating folder: {str(e)}\nPlease choose a different location."
                        )
                        continue  # Try again
                
                QMessageBox.information(
                    parent,
                    "Success",
                    f"Organization folder will be created at: {full_path}"
                )
                
                return base_path, folder_name
                
            except Exception as e:
                if attempt == max_attempts - 1:
                    QMessageBox.critical(
                        parent,
                        "Error",
                        f"Setup failed after {max_attempts} attempts.\nError: {str(e)}"
                    )
                    return None, None
                logger.error(f"Error: {str(e)}")
                logger.info("Please try again.")
                continue
        
        # If we've exhausted all attempts without returning
        return None, None

    def __init__(self, base_path=None, folder_name=None, safety_config=None, dry_run=False, skip_confirmations=False, allowed_dirs=None, config_manager=None, history_manager=None, confirm_callback=None, duplicate_confirm_callback=None, categorizer=None):
        """
        Initialize FileOperations with customizable base path and folder name
        
        Args:
            base_path (str or Path, optional): Base directory path. Required for non-dry-run mode.
            folder_name (str, optional): Name of the organization folder. Required for non-dry-run mode.
            safety_config (dict, optional): Configuration for safety features
            dry_run (bool): If True, only preview operations without executing them
            skip_confirmations (bool): If True, skip all confirmation dialogs
            allowed_dirs (list, optional): List of additional allowed directories for file operations
            config_manager (ConfigManager, optional): Configuration manager for loading categories
            history_manager (HistoryManager, optional): Pre-constructed HistoryManager to use.
                If None, a HistoryManager is constructed here via a lazy import (avoids
                module-level circular import risk).
            
        Raises:
            ValueError: If base_path or folder_name are None in non-dry-run mode
        """
        
        # Store dry-run mode state
        self.dry_run = dry_run
        
        # Import dry-run manager only if needed
        if self.dry_run:
            from .dry_run import DryRunManager
            self.dry_run_manager = DryRunManager()
        else:
            self.dry_run_manager = None
        
        # Handle None values based on mode
        if base_path is None or folder_name is None:
            if dry_run:
                # Dry-run mode: Use safe defaults
                base_path = str(Path.home() / "Documents")
                folder_name = "Organized Files"
            else:
                # Non-dry-run mode: FAIL FAST
                raise ValueError(
                    "base_path and folder_name are required for non-dry-run mode. "
                    "Please provide valid paths or use setup_organization() to configure."
                )
        
        self.base_dir = Path(base_path) / folder_name

        # COUPLING-003 FIX: Use injected HistoryManager if provided;
        # otherwise do a lazy import here so that importing file_operations.py
        # at module level never forces history.py to be resolved first.
        if history_manager is not None:
            self.history = history_manager
        else:
            from .history import HistoryManager  # lazy – safe from circular imports
            self.history = HistoryManager()

        # COUPLING-006 FIX: Reuse a single DuplicateFinder so its hash_cache
        # persists across all move_file/copy_file calls within this instance,
        # avoiding redundant re-hashing of the same files.
        self._duplicate_finder = DuplicateFinder()
        
        # Pass skip_confirmations to SafetyManager
        if safety_config is None:
            safety_config = {}
        safety_config['skip_confirmations'] = skip_confirmations
        self.safety = SafetyManager(config=safety_config, confirm_callback=confirm_callback)
        self._duplicate_confirm_callback = duplicate_confirm_callback
        self.config_manager = config_manager
        self._categorizer = categorizer
        self._categorizer_lock = threading.Lock()
        self._session_tls = threading.local()
        
        # Initialize allowed directories for security validation
        self._initialize_allowed_directories(allowed_dirs)
        
        # Only create directory in non-dry-run mode
        if not dry_run:
            try:
                self.base_dir.mkdir(parents=True, exist_ok=True)
            except PermissionError:
                raise PermissionError(
                    f"Unable to create folder at {self.base_dir}. Please ensure you have "
                    "appropriate permissions or choose a different location."
                )


        # Load categories from config_manager or use simple defaults for backward compatibility
        if config_manager:
            self.config_manager = config_manager
            self.categories = config_manager.get_categories()
        else:
            # Backward compatibility: simple default structure
            from .config_manager import ConfigManager
            self.config_manager = ConfigManager()
            self.categories = self.config_manager.get_categories()

    def _initialize_allowed_directories(self, additional_dirs=None):
        """
        Initialize the list of allowed directories for file operations
        
        Args:
            additional_dirs (list, optional): Additional directories to allow
        """
        # Default allowed directories
        self.allowed_dirs = [
            self.base_dir.resolve(),  # Organization folder
            Path.home().resolve(),    # User home directory
        ]
        
        # Add any additional directories
        if additional_dirs:
            for dir_path in additional_dirs:
                try:
                    resolved_path = Path(dir_path).resolve()
                    if resolved_path.exists() and resolved_path.is_dir():
                        self.allowed_dirs.append(resolved_path)
                except Exception:
                    # Skip invalid paths
                    pass
    
    def _validate_path(self, path, must_exist=True, operation_type="operation"):
        """
        Validate file path for security
        
        Args:
            path (str or Path): Path to validate
            must_exist (bool): Whether the path must exist
            operation_type (str): Type of operation for error messages
            
        Returns:
            Path: Validated absolute path
            
        Raises:
            ValueError: If path is invalid or outside allowed directories
            FileNotFoundError: If path doesn't exist and must_exist is True
            SecurityError: If path appears to be malicious
        """
        try:
            raw_path = Path(path)
            if raw_path.is_symlink():
                raise ValueError(
                    f"Cannot perform {operation_type} on symbolic link: {raw_path}"
                )

            # Convert to Path object and resolve (handles .. and parent OS links)
            path = raw_path.resolve()
            
            # Check for system/protected files (starting with .)
            # Note: We no longer make exceptions for .txt or .pdf as those were security holes
            if path.name.startswith('.'):
                raise ValueError(
                    f"Cannot perform {operation_type} on hidden/system files: {path.name}"
                )
            
            # Check if path is within allowed directories (prefer deepest/most-specific match)
            matching_dirs = [d for d in self.allowed_dirs if path.is_relative_to(d)]
            if not matching_dirs:
                raise ValueError(
                    f"Path outside allowed directories: {path}\n"
                    f"Allowed directories: {', '.join(str(d) for d in self.allowed_dirs[:2])}"
                )
            matched_allowed_dir = max(matching_dirs, key=lambda d: len(d.parts))
            
            # FL-008 FIX: Check against sensitive directory blacklist (case-insensitive)
            # Even if path is within allowed directories, block access to sensitive subdirectories
            # and hidden dot-directories inside the allowed root.
            temp_root = Path(tempfile.gettempdir()).resolve()
            home_dir = Path.home().resolve()
            rel_parts = path.relative_to(matched_allowed_dir).parts
            if path.is_relative_to(temp_root) and (
                matched_allowed_dir != home_dir or home_dir.is_relative_to(temp_root)
            ):
                parts_to_check = rel_parts
            else:
                parts_to_check = path.parts

            sensitive_lower = {s.lower() for s in self.SENSITIVE_DIRS}
            sensitive_found = [p for p in parts_to_check if p.lower() in sensitive_lower]
            if sensitive_found:
                raise ValueError(
                    f"Access to sensitive directories is prohibited: {', '.join(sorted(set(sensitive_found)))}\n"
                    f"Cannot perform {operation_type} on path: {path}\n"
                    f"This is a security restriction to protect credentials and configuration files."
                )

            # Block hidden dot-directories beneath the matched allowed directory
            hidden_dir_parts = [p for p in rel_parts[:-1] if p.startswith('.') and p not in ('.', '..')]
            if hidden_dir_parts:
                raise ValueError(
                    f"Cannot perform {operation_type} inside hidden directory: {hidden_dir_parts[0]}"
                )
            
            # Check for Windows system directories
            if os.name == 'nt':
                system_dirs = ['windows', 'program files', 'program files (x86)', 'programdata']
                path_lower = str(path).lower()
                for sys_dir in system_dirs:
                    if f'\\{sys_dir}\\' in path_lower or path_lower.startswith(f'c:\\{sys_dir}'):
                        raise ValueError(
                            f"Cannot perform {operation_type} on system directory: {path}"
                        )
            
            # Check existence if required
            if must_exist and not path.exists():
                raise FileNotFoundError(f"File not found: {path}")
            
            return path
            
        except FileNotFoundError:
            raise
        except (OSError, RuntimeError) as e:
            # Handle path resolution errors
            raise ValueError(f"Invalid path for {operation_type}: {path} - {str(e)}")

    def _is_circular_move(self, source_path, dest_path):
        """
        FL-010 FIX: Check if moving source to dest would create a circular move
        
        A circular move occurs when trying to move a directory into its own subdirectory.
        For example: moving "Downloads/A" into "Downloads/A/B" would create a circular reference.
        
        Args:
            source_path (Path): Source path (must be resolved)
            dest_path (Path): Destination path (must be resolved)
            
        Returns:
            bool: True if this would be a circular move, False otherwise
        """
        try:
            # Resolve both paths to handle symlinks and relative paths
            source_resolved = source_path.resolve()
            dest_resolved = dest_path.resolve()
            
            # If source is not a directory, it can't cause a circular move
            if not source_resolved.is_dir():
                return False
            
            # Check if destination is a subdirectory of source
            # This works by checking if dest_path is relative to source_path
            try:
                # If dest is inside source, relative_to will succeed
                dest_resolved.relative_to(source_resolved)
                # If we get here, dest is a subdirectory of source - CIRCULAR!
                return True
            except ValueError:
                # dest is not a subdirectory of source - safe
                return False
                
        except (OSError, RuntimeError):
            # If we can't resolve paths, be conservative and block the operation
            return True

    def create_category_folders(self):
        """Create all category folders"""
        try:
            for category, subcategories in self.categories.items():
                category_path = self.base_dir / category
                category_path.mkdir(exist_ok=True)
                
                for subcategory in subcategories:
                    subcategory_path = category_path / subcategory
                    subcategory_path.mkdir(exist_ok=True)
            return True
        except Exception as e:
            logger.error(f"Error creating category folders: {e}")
            return False
    
    
    @property
    def session_active(self) -> bool:
        return bool(getattr(self._session_tls, 'active', False))

    @session_active.setter
    def session_active(self, value: bool) -> None:
        self._session_tls.active = bool(value)

    @property
    def _session_depth(self) -> int:
        return int(getattr(self._session_tls, 'depth', 0))

    @_session_depth.setter
    def _session_depth(self, value: int) -> None:
        self._session_tls.depth = int(value)

    @contextmanager
    def operation_session(self):
        """
        FL-012 FIX: Context manager for atomic file operation sessions
        
        This ensures that database sessions are always properly opened and closed,
        even if an exception occurs during operations. This prevents session leaks
        that would otherwise occur if finalize_operations() is never called.
        
        Usage:
            with file_ops.operation_session():
                file_ops.move_file(source, dest)
                file_ops.copy_file(source2, dest2)
        
        Raises:
            RuntimeError: If a session is already active (prevents nested sessions)
        """
        if self.session_active:
            raise RuntimeError(
                "Cannot start new operation session: A session is already active. "
                "Ensure the previous session is properly closed before starting a new one. "
                "This indicates either nested session attempts or a missing finalize_operations() call."
            )
        
        logger.debug("Starting operation session (context manager)")
        sid = self.history.start_session()
        self._session_tls.session_id = sid
        self.session_active = True
        self._session_depth = 1
        
        try:
            yield sid
        finally:
            # Always finalize, even on exception
            if self.session_active:
                logger.debug("Finalizing operation session (context manager)")
                self.history.end_session(getattr(self._session_tls, 'session_id', None))
                self._session_tls.session_id = None
                self.session_active = False
                self._session_depth = 0
                self.safety.cleanup_old_backups()
    
    def start_operations(self):
        """
        Start a new batch of file operations with session tracking
        
        WARNING: This method is deprecated in favor of the operation_session() context manager.
        The context manager ensures sessions are always properly closed, even on exceptions.
        
        Recommended usage:
            with file_ops.operation_session():
                # your operations here
        
        Legacy usage (still supported):
            file_ops.start_operations()
            try:
                # operations
            finally:
                file_ops.finalize_operations()
        """
        if self.session_active:
            # FL-012 FIX: Detect and warn about double-start without finalize
            logger.warning(
                "start_operations() called while session already active. "
                "This may indicate a session leak or missing finalize_operations() call. "
                "Current session depth: %d. Consider using operation_session() context manager.",
                self._session_depth
            )
            self._session_depth += 1
            return  # Don't start a new session, just track the depth
        
        logger.debug("Starting operation session (manual)")
        sid = self.history.start_session()
        self._session_tls.session_id = sid
        self.session_active = True
        self._session_depth = 1
    
    def finalize_operations(self):
        """
        Finalize the current batch of operations and end session
        
        WARNING: This method is deprecated in favor of the operation_session() context manager.
        The context manager ensures sessions are always properly closed, even on exceptions.
        
        This method should always be called after start_operations(), preferably in a
        try/finally block to ensure it runs even if an exception occurs.
        """
        if not self.session_active:
            # FL-012 FIX: Detect and warn about finalize without start
            logger.warning(
                "finalize_operations() called without an active session. "
                "This indicates a mismatch in start_operations()/finalize_operations() calls."
            )
            return
        
        if self._session_depth > 1:
            # FL-012 FIX: Handle nested starts - just decrement depth
            self._session_depth -= 1
            logger.warning(
                "Nested session detected during finalize (depth: %d). "
                "This indicates multiple start_operations() calls without matching finalize calls. "
                "Session will remain active until all nested starts are finalized.",
                self._session_depth
            )
            return
        
        logger.debug("Finalizing operation session (manual)")
        self.history.end_session(getattr(self._session_tls, 'session_id', None))
        self._session_tls.session_id = None
        self.session_active = False
        self._session_depth = 0
        # Clean up old backups if enabled
        self.safety.cleanup_old_backups()


    def _preview_unique_dest(self, dest_dir: Path, source_path: Path) -> Path:
        """Compute a non-colliding destination path without writing to disk (for dry-run)."""
        dest_path = dest_dir / source_path.name
        planned = set()
        if self.dry_run_manager:
            planned = {op['destination'] for op in self.dry_run_manager.get_operations()}
        counter = 0
        while dest_path.exists() or str(dest_path) in planned:
            counter += 1
            dest_path = dest_dir / f"{source_path.stem}_{counter}{source_path.suffix}"
        return dest_path

    def _reserve_unique_dest_file(self, dest_dir: Path, source_path: Path, max_retries: int = 1000) -> Path:
        """Atomically reserve a unique non-existent destination file path using O_EXCL.

        Prevents TOCTOU races and prevents shutil.move/copy2 from overwriting
        existing files that have different content.
        """
        dest_path = dest_dir / source_path.name
        for counter in range(max_retries):
            candidate = (
                dest_path if counter == 0
                else dest_dir / f"{source_path.stem}_{counter}{source_path.suffix}"
            )
            try:
                fd = os.open(str(candidate), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(fd)
                return candidate
            except FileExistsError:
                continue
        raise RuntimeError(
            f"Failed to reserve unique destination for '{source_path.name}' after {max_retries} attempts."
        )

    @staticmethod
    def _check_disk_space(dest_dir: Path, required_bytes: int) -> None:
        """Verify destination drive has enough free space for a copy/cross-device move."""
        usage = shutil.disk_usage(str(dest_dir))
        if usage.free < required_bytes:
            raise OSError(
                errno.ENOSPC,
                f"Not enough disk space (need {required_bytes} bytes, {usage.free} available)"
            )

    def _safe_copy_file(self, source_path: Path, dest_dir: Path) -> Path:
        """Copy source_path into dest_dir without ever overwriting an existing file."""
        source_size = source_path.stat().st_size
        self._check_disk_space(dest_dir, source_size)
        if source_path.is_dir():
            dest_path = dest_dir / source_path.name
            counter = 0
            while dest_path.exists():
                counter += 1
                dest_path = dest_dir / f"{source_path.stem}_{counter}{source_path.suffix}"
            shutil.copytree(str(source_path), str(dest_path))
            return dest_path

        dest_path = self._reserve_unique_dest_file(dest_dir, source_path)
        try:
            shutil.copy2(str(source_path), str(dest_path))
            return dest_path
        except Exception:
            try:
                dest_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def _safe_move_file(self, source_path: Path, dest_dir: Path) -> Path:
        """Move source_path into dest_dir without ever overwriting an existing file."""
        if source_path.is_dir():
            dest_path = dest_dir / source_path.name
            counter = 0
            while dest_path.exists():
                counter += 1
                dest_path = dest_dir / f"{source_path.stem}_{counter}{source_path.suffix}"
            shutil.move(str(source_path), str(dest_path))
            return dest_path

        source_stat = source_path.stat()
        dest_stat = dest_dir.stat()
        dest_path = self._reserve_unique_dest_file(dest_dir, source_path)
        try:
            if source_stat.st_dev == dest_stat.st_dev:
                try:
                    os.replace(str(source_path), str(dest_path))
                    return dest_path
                except OSError as exc:
                    if exc.errno != errno.EXDEV:
                        raise
            # Cross-device move: verify space, copy into reserved target, verify size, then unlink source
            self._check_disk_space(dest_dir, source_stat.st_size)
            shutil.copy2(str(source_path), str(dest_path))
            if not dest_path.exists() or dest_path.stat().st_size != source_stat.st_size:
                raise OSError("Cross-device move verification failed: destination size mismatch")
            source_path.unlink()
            return dest_path
        except Exception:
            try:
                dest_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def _render_destination_category(self, category_path: str, source_path: Path = None) -> str:
        """Apply optional destination_template (e.g. '{Category}/{Year}/{Month}') safely."""
        if not category_path or not self.config_manager:
            return category_path

        cat_str = str(category_path).strip()
        if Path(cat_str).is_absolute() or cat_str.startswith(('/', '\\')) or ntpath.splitdrive(cat_str)[0]:
            return cat_str

        template = str(self.config_manager.get('destination_template', '{Category}') or '{Category}').strip()
        if not template or template == '{Category}':
            return cat_str

        try:
            ts = source_path.stat().st_mtime if source_path and Path(source_path).exists() else None
            dt = datetime.fromtimestamp(ts) if ts else datetime.now()
        except OSError:
            dt = datetime.now()

        ext = Path(source_path).suffix.lstrip('.').lower() if source_path else ''
        replacements = {
            '{Category}': cat_str,
            '{Year}': dt.strftime('%Y'),
            '{Month}': dt.strftime('%m'),
            '{Day}': dt.strftime('%d'),
            '{Extension}': ext or 'other',
        }
        rendered = template
        for token, val in replacements.items():
            rendered = rendered.replace(token, val)

        rendered = rendered.replace('\\', '/').strip('/')
        if not rendered or '\x00' in rendered:
            return cat_str
        parts = [part.strip() for part in rendered.split('/') if part.strip()]
        if any(part in {'.', '..'} for part in parts):
            raise ValueError(f"Unsafe path component in rendered destination template: {rendered}")
        return '/'.join(parts)

    def _resolve_category_dest_dir(self, category_path: str, operation_type: str = "operation", allow_absolute: bool = False) -> Path:
        """Resolve and security-validate a destination directory from category_path."""
        if not category_path or not str(category_path).strip():
            raise ValueError("Destination category path cannot be empty")

        cat_str = str(category_path).strip()
        if '\x00' in cat_str:
            raise ValueError("Invalid null byte in destination path")

        cat_path = Path(cat_str)
        base_resolved = self.base_dir.resolve()
        has_drive = bool(ntpath.splitdrive(cat_str)[0])

        if cat_path.is_absolute() or cat_str.startswith(('/', '\\')) or has_drive:
            if not allow_absolute:
                raise ValueError(
                    f"Destination path must be relative to organization folder: {category_path}"
                )
            if has_drive and not cat_path.is_absolute():
                raise ValueError(
                    f"Destination path cannot use drive-relative or foreign drive prefix: {category_path}"
                )
            dest_dir = self._validate_path(cat_path, must_exist=False, operation_type=operation_type)
            return dest_dir

        if '..' in cat_path.parts:
            raise ValueError(f"Path traversal ('..') is not allowed in destination: {category_path}")

        dest_dir = (base_resolved / cat_path).resolve()
        if not dest_dir.is_relative_to(base_resolved):
            raise ValueError(
                f"Destination path escapes organization folder: {category_path}"
            )
        return self._validate_path(dest_dir, must_exist=False, operation_type=operation_type)

    def copy_file(self, source_path, category_path, allow_absolute_dest=False):
        """Copy file to appropriate category folder
        
        Args:
            source_path (str or Path): Path to the source file
            category_path (str): Category path in format 'category/subcategory'
            allow_absolute_dest (bool): Allow validated absolute destination path (for NL commands)
            
        Returns:
            Path: Destination path where the file was copied (or would be copied in dry-run mode)
        """
        source_path = Path(source_path)
        dest_dir = self.base_dir
        try:
            # SECURITY: Validate source path
            source_path = self._validate_path(source_path, must_exist=True, operation_type="copy")

            # SECURITY: Validate destination directory
            rendered_category = (
                category_path
                if allow_absolute_dest
                else self._render_destination_category(category_path, source_path)
            )
            dest_dir = self._resolve_category_dest_dir(
                rendered_category,
                operation_type="copy",
                allow_absolute=allow_absolute_dest,
            )
                
            dest_path = dest_dir / source_path.name
            
            # FL-010 FIX: Check for circular move (directory into its own subdirectory)
            if self._is_circular_move(source_path, dest_path):
                raise ValueError(
                    f"Circular copy detected: Cannot copy '{source_path}' into its own subdirectory '{dest_path}'.\\n\\n"
                    f"This would create an infinite loop and is not allowed."
                )


            # Handle filename conflicts with content-based duplicate detection
            if dest_path.exists():
                # Check if it's actually a duplicate by comparing file hashes
                source_hash = self._duplicate_finder.calculate_file_hash(source_path)
                dest_hash = self._duplicate_finder.calculate_file_hash(dest_path)
                
                if source_hash and dest_hash and source_hash == dest_hash:
                    # True duplicate - skip copy operation silently
                    if not self.dry_run:
                        self.history.log_operation(
                            str(source_path), 
                            str(dest_path), 
                            operation_type="skip_duplicate_copy",
                            metadata={'reason': 'identical_content'},
                            status="skipped"
                        )
                    return dest_path  # Return existing path
            
            # DRY-RUN MODE: Only record the operation, don't execute
            if self.dry_run:
                dest_path = self._preview_unique_dest(dest_dir, source_path)
                self.dry_run_manager.add_operation('copy', source_path, dest_path, category_path)
                return dest_path
            
            # NORMAL MODE: Execute the operation with atomic non-overwriting destination reservation
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest_path = self._safe_copy_file(source_path, dest_dir)
            self.history.log_operation(str(source_path), str(dest_path), operation_type="copy")
            return dest_path
        except FileNotFoundError as e:
            error_msg = (
                f"Source file not found: '{source_path}'.\n\n"
                f"The file may have been moved or deleted."
            )
            if not self.dry_run:
                self.history.log_operation(str(source_path), "failed", operation_type="copy", metadata={'error': error_msg}, status="failed")
            raise FileNotFoundError(error_msg) from e
        except PermissionError as e:
            error_msg = (
                f"Permission denied when copying '{source_path.name}' to '{dest_dir}'.\n\n"
                f"Try running the application as administrator or choose a different destination."
            )
            if not self.dry_run:
                self.history.log_operation(str(source_path), "failed", operation_type="copy", metadata={'error': error_msg}, status="failed")
            raise PermissionError(error_msg) from e
        except OSError as e:
            # Handle specific OS errors with helpful messages
            if "disk full" in str(e).lower() or "no space" in str(e).lower():
                error_msg = (
                    f"Not enough disk space to copy '{source_path.name}'.\n\n"
                    f"Free up some space or choose a different destination."
                )
            elif "file name too long" in str(e).lower():
                error_msg = (
                    f"File name too long when copying '{source_path.name}'.\n\n"
                    f"Try shortening the file name or choosing a different destination path."
                )
            elif "read-only" in str(e).lower():
                error_msg = (
                    f"Cannot copy to read-only location '{dest_dir}'.\n\n"
                    f"Choose a different destination or remove write protection."
                )
            else:
                error_msg = f"OS error copying '{source_path.name}' to '{dest_dir}': {e}"
            if not self.dry_run:
                self.history.log_operation(str(source_path), "failed", operation_type="copy", metadata={'error': error_msg}, status="failed")
            raise OSError(error_msg) from e
        except ValueError:
            raise
        except Exception as e:
            # Catch-all for unexpected errors
            error_msg = (
                f"Unexpected error copying '{source_path.name}': {type(e).__name__}: {e}\n\n"
                f"Please check file permissions and try again."
            )
            if not self.dry_run:
                self.history.log_operation(str(source_path), "failed", operation_type="copy", metadata={'error': error_msg}, status="failed")
            raise RuntimeError(error_msg) from e

    def move_file(self, source_path, category_path, parent=None, skip_confirmation=False, allow_absolute_dest=False):
        """Move file to appropriate category folder with optional safety confirmation
        
        Args:
            source_path (str or Path): Path to the source file
            category_path (str): Category path in format 'category/subcategory'
            parent (QWidget, optional): Parent widget for confirmation dialog
            skip_confirmation (bool): Skip safety confirmation if True
            allow_absolute_dest (bool): Allow validated absolute destination path (for NL commands)
            
        Returns:
            Path: Destination path where the file was moved (or would be moved in dry-run mode)
        """
        source_path = Path(source_path)
        dest_dir = self.base_dir
        intent_id = None

        def _record_move_failure(err_msg: str):
            if self.dry_run:
                return
            if intent_id is not None:
                self.history.commit_intent(intent_id, actual_new_path="failed", status="failed")
            else:
                self.history.log_operation(
                    str(source_path),
                    "failed",
                    operation_type="move",
                    metadata={'error': err_msg},
                    status="failed",
                )

        try:
            # SECURITY: Validate source path
            source_path = self._validate_path(source_path, must_exist=True, operation_type="move")
            
            # SECURITY: Validate destination directory
            rendered_category = (
                category_path
                if allow_absolute_dest
                else self._render_destination_category(category_path, source_path)
            )
            dest_dir = self._resolve_category_dest_dir(
                rendered_category,
                operation_type="move",
                allow_absolute=allow_absolute_dest,
            )
                
            dest_path = dest_dir / source_path.name
            
            # FL-010 FIX: Check for circular move (directory into its own subdirectory)
            if self._is_circular_move(source_path, dest_path):
                raise ValueError(
                    f"Circular move detected: Cannot move '{source_path}' into its own subdirectory '{dest_path}'.\\n\\n"
                    f"This would create an infinite loop and is not allowed."
                )


            # Handle filename conflicts with content-based duplicate detection
            if dest_path.exists():
                # Check if it's actually a duplicate by comparing file hashes
                source_hash = self._duplicate_finder.calculate_file_hash(source_path)
                dest_hash = self._duplicate_finder.calculate_file_hash(dest_path)
                
                if source_hash and dest_hash and source_hash == dest_hash:
                    # True duplicate - ask callback/UI or skip cleanly
                    should_skip = True
                    if self._duplicate_confirm_callback is not None:
                        should_skip = bool(self._duplicate_confirm_callback(source_path, dest_path, parent))
                    elif parent is not None:
                        try:
                            from PyQt6.QtWidgets import QMessageBox
                            response = QMessageBox.question(
                                parent,
                                "Duplicate File",
                                f"File '{dest_path.name}' already exists and is identical.\n\nSkip this file?",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.Yes
                            )
                            should_skip = (response == QMessageBox.StandardButton.Yes)
                        except ImportError:
                            should_skip = True

                    if should_skip:
                        if not self.dry_run:
                            self.history.log_operation(
                                str(source_path),
                                str(dest_path),
                                operation_type="skip_duplicate",
                                metadata={'reason': 'identical_content'},
                                status="skipped"
                            )
                        return None  # Skip the file
            
            # DRY-RUN MODE: Only record the operation, don't execute
            if self.dry_run:
                dest_path = self._preview_unique_dest(dest_dir, source_path)
                self.dry_run_manager.add_operation('move', source_path, dest_path, category_path)
                return dest_path
            
            # NORMAL MODE: Execute the operation
            # Safety confirmation (if enabled)
            if not skip_confirmation:
                if not self.safety.confirm_operation('move', source_path, parent):
                    return None  # User cancelled
            
            # Optional backup before move (if enabled)
            self.safety.create_backup(source_path)

            # Create destination directory
            dest_dir.mkdir(parents=True, exist_ok=True)

            # Log crash-recovery pending intent before mutating filesystem
            intent_id = self.history.log_pending_intent(
                str(source_path),
                str(dest_dir / source_path.name),
                operation_type="move",
            )

            # Execute non-overwriting move
            dest_path = self._safe_move_file(source_path, dest_dir)
            if intent_id is not None:
                self.history.commit_intent(intent_id, actual_new_path=str(dest_path), status="success")
            else:
                self.history.log_operation(str(source_path), str(dest_path), operation_type="move")
            return dest_path
        except FileNotFoundError as e:
            error_msg = (
                f"Source file not found: '{source_path}'.\n\n"
                f"The file may have been moved or deleted by another program."
            )
            _record_move_failure(error_msg)
            raise FileNotFoundError(error_msg) from e
        except PermissionError as e:
            error_msg = (
                f"Permission denied when moving '{source_path.name}' to '{dest_dir}'.\n\n"
                f"Possible causes:\n"
                f"• The file is in use by another program\n"
                f"• You don't have permission to modify the source or destination\n\n"
                f"Try closing programs using this file or running as administrator."
            )
            _record_move_failure(error_msg)
            raise PermissionError(error_msg) from e
        except OSError as e:
            # Handle specific OS errors with helpful messages
            if "disk full" in str(e).lower() or "no space" in str(e).lower() or e.errno == errno.ENOSPC:
                error_msg = (
                    f"Not enough disk space to move '{source_path.name}'.\n\n"
                    f"Free up some space on the destination drive."
                )
            elif "file name too long" in str(e).lower() or e.errno == errno.ENAMETOOLONG:
                error_msg = (
                    f"File name too long when moving '{source_path.name}'.\n\n"
                    f"Try shortening the file name or choosing a different destination path."
                )
            else:
                error_msg = f"OS error moving '{source_path.name}' to '{dest_dir}': {e}"
            _record_move_failure(error_msg)
            raise OSError(error_msg) from e
        except ValueError:
            _record_move_failure("Validation error")
            raise
        except Exception as e:
            # Catch-all for unexpected errors
            error_msg = (
                f"Unexpected error moving '{source_path.name}': {type(e).__name__}: {e}\n\n"
                f"The file may be locked or in use by another program."
            )
            _record_move_failure(error_msg)
            raise RuntimeError(error_msg) from e

    def rename_file(self, file_path, new_name=None, options=None, log_history=True):
        """
        Enhanced file renaming with multiple options
        
        Args:
            file_path (str): Path to the file
            new_name (str, optional): New name for the file
            options (dict, optional): Dictionary of renaming options:
                - add_date (bool): Add date prefix (default: False)
                - add_time (bool): Add time prefix (default: False)
                - date_format (str): Custom date format (default: "%Y%m%d")
                - case (str): 'lower', 'upper', 'title', or None
                - remove_spaces (bool): Replace spaces with underscores
                - add_sequence (bool): Add sequence number for similar files
                - custom_prefix (str): Add custom prefix
                - custom_suffix (str): Add custom suffix
                - remove_special_chars (bool): Remove special characters
            log_history (bool): Whether to record the rename in history
        
        Returns:
            Path: New file path
        """
        file_path = Path(file_path)
        new_path = file_path
        try:
            # SECURITY: Validate file path
            file_path = self._validate_path(file_path, must_exist=True, operation_type="rename")

            
            default_options = {
                'add_date': False,
                'add_time': False,
                'date_format': "%Y%m%d",
                'case': None,
                'remove_spaces': False,
                'add_sequence': True,
                'custom_prefix': '',
                'custom_suffix': '',
                'remove_special_chars': False
            }

            
            options = {**default_options, **(options or {})}

            
            original_name = file_path.stem
            extension = file_path.suffix
            final_name = new_name if new_name else original_name

            
            if options['remove_special_chars']:
                final_name = ''.join(c for c in final_name if c.isalnum() or c in '- _')

            if options['remove_spaces']:
                final_name = final_name.replace(' ', '_')

            if options['case']:
                if options['case'] == 'lower':
                    final_name = final_name.lower()
                elif options['case'] == 'upper':
                    final_name = final_name.upper()
                elif options['case'] == 'title':
                    final_name = final_name.title()

            
            prefix_parts = []
            
            if options['add_date'] or options['add_time']:
                if options['add_date'] and options['add_time']:
                    date_str = datetime.now().strftime(f"{options['date_format']}_%H%M%S")
                elif options['add_date']:
                    date_str = datetime.now().strftime(options['date_format'])
                else:
                    date_str = datetime.now().strftime("%H%M%S")
                prefix_parts.append(date_str)

            
            if options['custom_prefix']:
                prefix_parts.append(options['custom_prefix'])

            
            if prefix_parts:
                final_name = f"{('_'.join(prefix_parts))}_{final_name}"

            
            if options['custom_suffix']:
                final_name = f"{final_name}_{options['custom_suffix']}"

            
            new_path = file_path.parent / f"{final_name}{extension}"

            if new_path.exists():
                is_same_file = False
                try:
                    is_same_file = os.path.samefile(file_path, new_path)
                except OSError:
                    is_same_file = False

                if not is_same_file:
                    if options['add_sequence']:
                        counter = 1
                        while new_path.exists():
                            sequence_name = f"{final_name}_{counter}{extension}"
                            new_path = file_path.parent / sequence_name
                            counter += 1
                    else:
                        raise FileExistsError(f"Destination file already exists: {new_path}")

            file_path.rename(new_path)

            
            if log_history:
                metadata = {
                    'original_name': str(file_path),
                    'new_name': str(new_path),
                    'options_used': options
                }
                self.history.log_operation(
                    str(file_path),
                    str(new_path),
                    operation_type="rename",
                    metadata=metadata
                )

            return new_path

        except PermissionError as e:
            error_msg = (
                f"Permission denied when renaming '{file_path.name}'.\n\n"
                f"The file may be:\n"
                f"• Open in another program\n"
                f"• Located in a protected directory\n\n"
                f"Close any programs using this file and try again."
            )
            if log_history:
                self.history.log_operation(
                    str(file_path),
                    "failed",
                    operation_type="rename",
                    metadata={'error': error_msg},
                    status="failed"
                )
            raise PermissionError(error_msg) from e
        except FileExistsError as e:
            error_msg = (
                f"Cannot rename '{file_path.name}' to '{new_path.name}' - target file already exists.\n\n"
                f"Choose a different name or enable sequence numbering."
            )
            if log_history:
                self.history.log_operation(
                    str(file_path),
                    "failed",
                    operation_type="rename",
                    metadata={'error': error_msg},
                    status="failed"
                )
            raise FileExistsError(error_msg) from e
        except OSError as e:
            if "file name too long" in str(e).lower():
                error_msg = (
                    f"New file name is too long: '{new_path.name}'.\n\n"
                    f"Try using a shorter name or fewer prefixes/suffixes."
                )
            elif "invalid" in str(e).lower():
                error_msg = (
                    f"Invalid characters in new file name: '{new_path.name}'.\n\n"
                    f"Windows does not allow these characters in filenames:\n"
                    f"  \\ (backslash)  / (forward slash)  : (colon)\n"
                    f"  * (asterisk)   ? (question mark)  \" (quote)\n"
                    f"  < (less than)  > (greater than)  | (pipe)\n\n"
                    f"Please remove these characters and try again."
                )
            else:
                error_msg = f"OS error renaming '{file_path.name}': {e}"
            if log_history:
                self.history.log_operation(
                    str(file_path),
                    "failed",
                    operation_type="rename",
                    metadata={'error': error_msg},
                    status="failed"
                )
            raise OSError(error_msg) from e
        except Exception as e:
            error_msg = (
                f"Unexpected error renaming '{file_path.name}': {type(e).__name__}: {e}\n\n"
                f"Check that the file exists and is not in use."
            )
            if log_history:
                self.history.log_operation(
                    str(file_path),
                    "failed",
                    operation_type="rename",
                    metadata={'error': error_msg},
                    status="failed"
                )
            raise RuntimeError(error_msg) from e

    def batch_rename(self, file_paths, pattern=None, options=None):
        """
        FL-011 FIX: Rename multiple files atomically with automatic rollback on failure
        
        This function uses a two-phase commit approach:
        1. VALIDATION PHASE: Pre-validate all operations and calculate new names
        2. EXECUTION PHASE: Execute all renames, tracking completed operations
        
        If ANY rename fails, all completed renames are automatically rolled back
        to ensure atomicity - either all files are renamed or none are.
        
        Args:
            file_paths (list): List of file paths to rename
            pattern (str, optional): Naming pattern with placeholders:
                {n} - sequential number
                {date} - current date
                {time} - current time
                {orig} - original filename
            options (dict, optional): Same options as rename_file
        
        Returns:
            dict: Mapping of original paths to new paths
            
        Raises:
            ValueError: If validation fails (no changes made)
            PermissionError/OSError/etc: If execution fails (all changes rolled back)
        """
        if not file_paths:
            return {}
        
        # PHASE 1: VALIDATION - Calculate all new names and validate operations
        # This ensures we detect issues BEFORE making any changes
        planned_operations = []  # List of (source_path, dest_path, new_name) tuples
        
        logger.info(f"FL-011: Starting batch rename validation for {len(file_paths)} files")
        
        try:
            for index, file_path in enumerate(file_paths, 1):
                # Validate and resolve the source path
                source_path = self._validate_path(file_path, must_exist=True, operation_type="batch_rename")
                
                # Calculate the new name based on pattern
                if pattern:
                    new_name = pattern.format(
                        n=index,
                        date=datetime.now().strftime("%Y%m%d"),
                        time=datetime.now().strftime("%H%M%S"),
                        orig=source_path.stem
                    )
                else:
                    new_name = None  # Will use rename_file's default logic
                
                # Pre-calculate the destination path using the same logic as rename_file
                # This allows us to detect conflicts before executing ANY renames
                if new_name:
                    dest_path = source_path.parent / f"{new_name}{source_path.suffix}"
                else:
                    # Will be calculated during execution based on options
                    dest_path = None
                
                planned_operations.append((source_path, dest_path, new_name))
            
            logger.info(f"FL-011: Validation complete - all {len(planned_operations)} operations are valid")
            
        except Exception as e:
            # Validation failed - no files have been modified
            error_msg = (
                f"Batch rename validation failed: {type(e).__name__}: {e}\n\n"
                f"No files were modified.\n"
                f"Fix the issue and try again."
            )
            self.history.log_operation(
                "batch_rename",
                "failed_validation",
                operation_type="batch_rename",
                metadata={'error': error_msg, 'files': file_paths},
                status="failed"
            )
            logger.error(f"FL-011: Validation failed - {error_msg}")
            raise ValueError(error_msg) from e
        
        # PHASE 2: EXECUTION - Execute renames with rollback capability
        completed_operations = []  # Track successful renames: [(old_path, new_path), ...]
        results = {}
        
        try:
            logger.info(f"FL-011: Starting execution phase for {len(planned_operations)} operations")
            
            for index, (source_path, dest_path, new_name) in enumerate(planned_operations):
                logger.debug(f"FL-011: Renaming [{index+1}/{len(planned_operations)}]: {source_path.name} -> {new_name or 'auto'}")
                
                # Execute the rename without logging until the entire batch commits
                new_path = self.rename_file(source_path, new_name, options, log_history=False)
                
                # Track this operation for potential rollback
                completed_operations.append((new_path, source_path))
                results[str(source_path)] = str(new_path)

            for new_path, orig_path in completed_operations:
                self.history.log_operation(
                    str(orig_path),
                    str(new_path),
                    operation_type="rename",
                    metadata={'options_used': options}
                )
            
            logger.info(f"FL-011: Batch rename completed successfully - {len(results)} files renamed")
            return results
            
        except Exception as e:
            # ROLLBACK: A rename failed - undo all completed renames
            logger.error(f"FL-011: Rename failed at operation {len(completed_operations)+1}/{len(planned_operations)}: {e}")
            logger.warning(f"FL-011: Initiating rollback of {len(completed_operations)} completed operations")
            
            rollback_failures = []
            
            # Rollback in REVERSE order to handle sequence numbering correctly
            for current_path, original_path in reversed(completed_operations):
                try:
                    # Rename back to original name
                    if current_path.exists():
                        current_path.rename(original_path)
                        logger.debug(f"FL-011: Rolled back: {current_path.name} -> {original_path.name}")
                    else:
                        logger.warning(f"FL-011: Rollback skipped - file missing: {current_path}")
                except Exception as rollback_error:
                    # Log rollback failure but continue rolling back other files
                    rollback_failures.append((current_path, original_path, rollback_error))
                    logger.error(
                        f"FL-011: Rollback failed for {current_path.name}: {rollback_error}\n"
                        f"Manual intervention may be required to restore: {current_path} -> {original_path}"
                    )
            
            # Log the rollback result
            if rollback_failures:
                rollback_status = (
                    f"⚠️ PARTIAL ROLLBACK: {len(completed_operations) - len(rollback_failures)}/{len(completed_operations)} files restored.\n"
                    f"❌ {len(rollback_failures)} rollback failures - manual intervention required:\n" +
                    "\n".join([f"  • {curr} -> {orig}: {err}" for curr, orig, err in rollback_failures])
                )
                logger.critical(f"FL-011: {rollback_status}")
            else:
                rollback_status = f"✓ COMPLETE ROLLBACK: All {len(completed_operations)} operations reversed successfully."
                logger.info(f"FL-011: {rollback_status}")
            
            # Construct detailed error message
            error_msg = (
                f"Batch rename failed during execution: {type(e).__name__}: {e}\n\n"
                f"Operation failed at file {len(completed_operations)+1} of {len(planned_operations)}.\n\n"
                f"ROLLBACK STATUS:\n{rollback_status}\n\n"
                f"Original error: {e}"
            )
            
            self.history.log_operation(
                "batch_rename",
                "failed_with_rollback",
                operation_type="batch_rename",
                metadata={
                    'error': str(e),
                    'files_attempted': len(planned_operations),
                    'files_completed': len(completed_operations),
                    'rollback_status': rollback_status,
                    'rollback_failures': len(rollback_failures)
                },
                status="failed"
            )
            
            # Re-raise the original error with rollback context
            if rollback_failures:
                raise RuntimeError(error_msg) from e
            else:
                # Clean rollback - re-raise original exception type
                raise type(e)(error_msg) from e

    def get_categorizer(self):
        """Return the active FileCategorizationAI instance, creating it lazily."""
        with self._categorizer_lock:
            if self._categorizer is None:
                from .categorization import FileCategorizationAI
                self._categorizer = FileCategorizationAI(
                    nlp=None,
                    config_manager=self.config_manager,
                )
            elif self.config_manager is not None and getattr(self._categorizer, 'config_manager', None) is None:
                self._categorizer.set_config_manager(self.config_manager)
            return self._categorizer

    def categorize_file(self, file_path):
        """
        Categorize a file based on custom rules, filename tokens, metadata,
        extension, and content using the unified FileCategorizationAI engine.

        Args:
            file_path (str or Path): Path to the file

        Returns:
            str: category/subcategory path
        """
        file_path = self._validate_path(file_path, must_exist=True, operation_type="categorize")
        categorizer = self.get_categorizer()
        return categorizer.categorize_file(file_path)
        
    def _is_text_file(self, file_path):
        """Check if file is likely a text file based on extension.

        Delegates to :func:`core.file_utils.is_text_file` — the single
        source of truth for the canonical text-extension list.
        """
        return _is_text_file_util(file_path)
    
    def _is_binary_file(self, file_path, sample_size=8192):
        """Detect if a file is binary.

        Delegates to :func:`core.file_utils.is_binary_file` — the single
        source of truth that combines null-byte detection, magic-byte
        signatures, and a non-printable character ratio check.

        Args:
            file_path: Path to the file to check.
            sample_size: Number of bytes to sample (default: 8 192).

        Returns:
            bool: True if file appears to be binary, False otherwise.
        """
        return _is_binary_file_util(file_path, sample_size=sample_size)

# FileOrganizationApp class and related code removed as it's redundant with the PyQt6 implementation
