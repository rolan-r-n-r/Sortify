from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler
from pathlib import Path
import time
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from .file_operations import FileOperations
from .categorization import FileCategorizationAI

# Create module-specific logger
logger = logging.getLogger('Sortify.Watcher')


class FileChangeHandler(FileSystemEventHandler):
    """Enhanced handler for file system events"""
    def __init__(self, file_ops, categorizer, executor: ThreadPoolExecutor = None,
                 debounce_delay: float = 0.8, delay_sort: bool = True, stats_ref: dict = None):
        self.file_ops = file_ops
        self.categorizer = categorizer
        self.processing_files = set()  # Track files being processed to avoid duplicates
        self.lock = threading.Lock()  # Thread safety for processing_files and _timers
        self._timers: dict[str, threading.Timer] = {}
        self._stopped = False
        self.debounce_delay = debounce_delay
        self.delay_sort = delay_sort
        self.min_file_age = 0.5 if delay_sort else 0.0
        self.ignored_patterns = ['.tmp', '.crdownload', '.part', '.partial', '.download', '~$']
        self._executor = executor
        self._stats_ref = stats_ref

    def stop_timers(self):
        """Cancel all pending debounce timers and prevent new event scheduling."""
        with self.lock:
            self._stopped = True
            for timer in self._timers.values():
                try:
                    timer.cancel()
                except Exception:
                    pass
            self._timers.clear()

    def reset(self):
        """Re-enable event scheduling on watcher restart."""
        with self.lock:
            self._stopped = False

    def _is_ignored_file(self, file_path: Path) -> bool:
        return any(pattern in file_path.name for pattern in self.ignored_patterns)

    def _is_in_destination(self, file_path: Path) -> bool:
        """Check cleanly via Path.is_relative_to whether *file_path* is inside base_dir."""
        if not self.file_ops or not getattr(self.file_ops, 'base_dir', None):
            return False
        try:
            return Path(file_path).resolve().is_relative_to(Path(self.file_ops.base_dir).resolve())
        except Exception:
            return False

    def _schedule_processing(self, file_path: Path, stability_attempts: int = 0, last_size: int = -1):
        """Debounce file events with a non-blocking timer before submitting to the pool."""
        file_path = Path(file_path)
        if self._is_ignored_file(file_path) or file_path.is_symlink() or self._is_in_destination(file_path):
            return

        key = str(file_path)
        delay = self.debounce_delay if self.delay_sort else 0.05

        with self.lock:
            if self._stopped or key in self.processing_files:
                return
            existing = self._timers.pop(key, None)
            if existing is not None:
                existing.cancel()
            timer = threading.Timer(
                delay,
                self._debounce_fire,
                args=(file_path, stability_attempts, last_size),
            )
            timer.daemon = True
            self._timers[key] = timer
            timer.start()

    def _debounce_fire(self, file_path: Path, stability_attempts: int, last_size: int):
        """Non-blocking stability check run on timer expiry."""
        key = str(file_path)
        with self.lock:
            self._timers.pop(key, None)
            if self._stopped:
                return

        if not file_path.exists() or file_path.is_symlink() or self._is_in_destination(file_path):
            return

        try:
            current_size = file_path.stat().st_size
        except OSError:
            return

        if current_size == 0 or current_size != last_size or not self._is_file_ready(file_path):
            if stability_attempts >= 30:
                logger.warning(f"File stability timeout reached for {file_path}")
                return
            # Re-schedule without tying up any worker pool thread
            self._schedule_processing(file_path, stability_attempts + 1, current_size)
            return

        if self._executor:
            try:
                self._executor.submit(self._process_file, file_path, True)
            except RuntimeError:
                pass  # Executor already shut down
        else:
            threading.Thread(target=self._process_file, args=(file_path, True), daemon=True).start()

    def on_created(self, event):
        """Handle file creation events."""
        if not event.is_directory:
            self._schedule_processing(Path(event.src_path))

    def on_modified(self, event):
        """Handle file modification events (e.g. completed downloads)."""
        if not event.is_directory:
            self._schedule_processing(Path(event.src_path))

    def on_moved(self, event):
        """Handle file move events."""
        if not event.is_directory and getattr(event, 'dest_path', None):
            dest_path = Path(event.dest_path)
            if self._is_in_destination(dest_path):
                logger.debug(f"Ignoring file moved to destination directory: {dest_path}")
                return
            self._schedule_processing(dest_path)

    def _process_file(self, file_path, pre_stabilized: bool = False):
        """Process a file for auto-sorting cleanly and safely."""
        file_path = Path(file_path)
        try:
            with self.lock:
                if str(file_path) in self.processing_files:
                    return
                self.processing_files.add(str(file_path))

            if file_path.is_symlink():
                logger.debug(f"Skipping symbolic link in watcher: {file_path}")
                return

            if not pre_stabilized and not self._wait_for_file_stability(file_path):
                logger.warning(f"File not ready for processing (locked or timeout): {file_path}")
                return

            if not file_path.exists():
                logger.warning(f"File no longer exists, skipping auto-sort: {file_path}")
                return

            if file_path.stat().st_size == 0:
                logger.warning(f"Skipping zero-byte file: {file_path}")
                return

            if self._is_in_destination(file_path):
                logger.info(f"Skipping file already in destination directory: {file_path}")
                return

            logger.info(f"Processing new file: {file_path}")

            category = self.categorizer.categorize_file(file_path)

            if file_path.exists():
                moved = self._move_with_retry(file_path, category)
                if moved and self._stats_ref is not None:
                    with self.lock:
                        self._stats_ref['files_processed'] += 1
                        self._stats_ref['last_file'] = str(file_path)
                elif not moved and self._stats_ref is not None:
                    with self.lock:
                        self._stats_ref['errors'] += 1
            else:
                logger.warning(f"File disappeared before it could be moved: {file_path}")

        except Exception as e:
            logger.error(f"Error auto-sorting file {file_path}: {e}")
            if self._stats_ref is not None:
                with self.lock:
                    self._stats_ref['errors'] += 1
        finally:
            with self.lock:
                self.processing_files.discard(str(file_path))

    def _is_file_ready(self, file_path):
        """Check if file is readable/unlocked without failing falsely on read-only files."""
        try:
            path = Path(file_path)
            if not path.is_file():
                return False
            # Read-only files should still be sortable when readable
            is_writable = os.access(path, os.W_OK)
            if os.name == 'nt' and is_writable:
                with open(path, 'r+b'):
                    return True
            with open(path, 'rb') as f:
                if os.name != 'nt':
                    try:
                        import fcntl
                        fcntl.flock(f.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
                        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
                    except ImportError:
                        pass
                return True
        except (IOError, PermissionError, OSError):
            return False

    def _wait_for_file_stability(self, file_path, timeout=10):
        """Bounded stability verification when _process_file is called directly."""
        file_path = Path(file_path)
        start_time = time.time()
        last_size = -1

        try:
            creation_time = os.path.getctime(file_path)
            if self.min_file_age > 0 and (time.time() - creation_time) < self.min_file_age:
                time.sleep(min(self.min_file_age, 0.25))
        except (FileNotFoundError, OSError):
            return False

        while time.time() - start_time < timeout:
            if not file_path.exists():
                return False
            try:
                current_size = file_path.stat().st_size
                if current_size == last_size and current_size > 0 and self._is_file_ready(file_path):
                    return True
                last_size = current_size
                time.sleep(0.1)
            except (FileNotFoundError, OSError) as e:
                logger.debug(f"File check failed for {file_path}: {e}")
                return False

        logger.warning(f"File stability timeout reached for {file_path}")
        return False

    def _move_with_retry(self, file_path, category):
        """Try to move a file with retry logic for locked files."""
        if self.file_ops is None:
            logger.error(f"Cannot auto-sort file {file_path}: FileOperations not initialized")
            return False

        max_retries = 3
        retry_delay = 1.0

        for attempt in range(max_retries):
            try:
                try:
                    self.file_ops.move_file(file_path, category, skip_confirmation=True)
                except TypeError:
                    self.file_ops.move_file(file_path, category)
                logger.info(f"Auto-sorted file to {category}: {file_path.name}")
                return True
            except PermissionError:
                if attempt < max_retries - 1:
                    logger.warning(f"File locked, retrying in {retry_delay}s: {file_path}")
                    time.sleep(retry_delay)
                    retry_delay *= 2
                else:
                    logger.error(f"File locked after {max_retries} attempts: {file_path}")
                    return False
            except Exception as e:
                logger.error(f"Error moving file {file_path}: {e}")
                return False


class FolderWatcher:
    """Enhanced folder watcher with improved reliability and features"""
    MAX_WORKERS = 4

    def __init__(self, watch_path, file_ops, categorizer, recursive: bool = True, delay_sort: bool = True):
        self.watch_path = Path(watch_path)
        self.recursive = recursive
        self.delay_sort = delay_sort
        self.observer = Observer()
        self._executor = ThreadPoolExecutor(
            max_workers=self.MAX_WORKERS,
            thread_name_prefix="sortify-worker",
        )
        self.stats = {
            'started_at': None,
            'files_processed': 0,
            'errors': 0,
            'last_file': None
        }
        # Ensure watch_path is allowed in file_ops path validation
        if file_ops is not None and hasattr(file_ops, 'allowed_dirs'):
            try:
                resolved_watch = self.watch_path.resolve()
                if resolved_watch not in file_ops.allowed_dirs:
                    file_ops.allowed_dirs.append(resolved_watch)
            except Exception:
                pass
        self.handler = FileChangeHandler(
            file_ops,
            categorizer,
            executor=self._executor,
            delay_sort=delay_sort,
            stats_ref=self.stats,
        )
        self.running = False
        self._observer_was_stopped = False

    def start(self):
        """Start watching the folder with improved handling"""
        if not self.running:
            if hasattr(self, '_observer_was_stopped') and self._observer_was_stopped:
                self.observer = Observer()
                self._executor = ThreadPoolExecutor(
                    max_workers=self.MAX_WORKERS,
                    thread_name_prefix="sortify-worker",
                )
                self.handler._executor = self._executor
                self.handler.reset()
                self._observer_was_stopped = False

            if not hasattr(self, '_initial_scan_done') or not self._initial_scan_done:
                threading.Thread(target=self._process_existing_files, daemon=True).start()
                self._initial_scan_done = True

            self.observer.schedule(self.handler, str(self.watch_path), recursive=self.recursive)
            self.observer.start()
            self.running = True
            self.stats['started_at'] = datetime.now()
            logger.info(f"Started watching folder: {self.watch_path}")

    def stop(self):
        """Stop watching the folder cleanly, cancelling debounce timers first."""
        if self.running:
            self.handler.stop_timers()
            self.observer.stop()
            self.observer.join(timeout=5)
            self._executor.shutdown(wait=True)
            self.running = False
            self._observer_was_stopped = True
            logger.info(f"Stopped watching folder: {self.watch_path}")

    def is_running(self):
        """Check if watcher is running"""
        return self.running

    def get_stats(self):
        """Get statistics about the watcher"""
        with self.handler.lock:
            return dict(self.stats)

    def _process_existing_files(self):
        """Process existing files in the watched directory"""
        try:
            logger.info(f"Scanning existing files in {self.watch_path}")
            candidates = self.watch_path.glob('**/*') if self.recursive else self.watch_path.iterdir()
            files = [f for f in candidates if f.is_file() and not f.is_symlink()]

            if files:
                logger.info(f"Found {len(files)} existing files to process")
                submitted = 0
                for file_path in files:
                    if self.handler._is_ignored_file(file_path):
                        continue
                    if self.handler._is_in_destination(file_path):
                        logger.info(f"Skipping file already in destination directory: {file_path}")
                        continue
                    try:
                        self._executor.submit(self.handler._process_file, file_path, True)
                        submitted += 1
                    except RuntimeError:
                        break
                logger.info(f"Submitted {submitted} existing files to background processing: {self.watch_path}")
            else:
                logger.info(f"No existing files found in {self.watch_path}")

        except Exception as e:
            logger.error(f"Error processing existing files: {e}")


class MultiFolderWatcher:
    """Coordinate real-time FolderWatcher instances across multiple enabled watch profiles."""

    def __init__(self, profiles, file_ops, categorizer):
        self.profiles = list(profiles or [])
        self.file_ops = file_ops
        self.categorizer = categorizer
        self.watchers = []

        seen_paths = set()
        for prof in self.profiles:
            if not isinstance(prof, dict):
                continue
            if not prof.get('enabled', True):
                continue
            raw_path = (prof.get('path') or '').strip()
            if not raw_path:
                continue
            p = Path(raw_path)
            if not p.is_dir():
                continue
            norm = os.path.normcase(str(p.resolve()))
            if norm in seen_paths:
                continue
            seen_paths.add(norm)
            self.watchers.append(
                FolderWatcher(
                    p,
                    file_ops,
                    categorizer,
                    recursive=bool(prof.get('recursive', True)),
                    delay_sort=bool(prof.get('delay_sort', True)),
                )
            )

    @property
    def watch_path(self):
        return self.watchers[0].watch_path if self.watchers else Path('.')

    def start(self):
        for w in self.watchers:
            w.start()

    def stop(self):
        for w in self.watchers:
            w.stop()

    def is_running(self):
        return any(w.is_running() for w in self.watchers)

    def get_stats(self):
        merged = {
            'profile_count': len(self.watchers),
            'files_processed': 0,
            'errors': 0,
            'last_file': None,
            'profiles': [],
        }
        for w in self.watchers:
            s = w.get_stats()
            merged['files_processed'] += int(s.get('files_processed', 0))
            merged['errors'] += int(s.get('errors', 0))
            if s.get('last_file'):
                merged['last_file'] = s['last_file']
            merged['profiles'].append({'path': str(w.watch_path), **s})
        return merged