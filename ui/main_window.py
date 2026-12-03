from PyQt6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
                           QPushButton, QLineEdit, QLabel, QFileDialog, QListWidget, QListWidgetItem,
                           QProgressBar, QMessageBox, QComboBox, QTabWidget, QMenu,
                           QStatusBar, QToolBar, QCheckBox, QDialog, QTextEdit, QDialogButtonBox,
                           QTableWidget, QTableWidgetItem, QHeaderView)
from PyQt6.QtCore import Qt, QThread, pyqtSignal, QSize, QMimeData
from PyQt6.QtGui import QDragEnterEvent, QDropEvent, QIcon, QPixmap, QAction, QFont
from core.file_operations import FileOperations
from core.watcher import FolderWatcher, MultiFolderWatcher
from core.scheduler import SortScheduler
from core.config_manager import ConfigManager
# NOTE: AIFileClassifier, ImageAnalyzer, and CommandParser are intentionally
# NOT imported here. They pull in sklearn/numpy/heavy deps at import time.
# They are imported lazily inside ModelLoaderThread.run() so the UI appears
# instantly and all heavy loading happens in a background thread.
from .settings_window import SettingsWindow
from pathlib import Path
from datetime import datetime
import logging
import shutil
import os

# Create module-specific logger
logger = logging.getLogger('Sortify.MainWindow')

class ProcessingThread(QThread):
    progress = pyqtSignal(int)
    finished = pyqtSignal(dict)  # Now emits results dictionary
    error = pyqtSignal(str)
    cancelled = pyqtSignal()  # Signal emitted when operation is cancelled

    def __init__(self, files, file_ops, category_overrides=None):
        super().__init__()
        self.files = files
        self.file_ops = file_ops
        self.category_overrides = category_overrides or {}
        self._cancelled = False  # Cancellation flag

    def run(self):
        from contextlib import nullcontext
        results = {'success': [], 'failed': []}
        total = len(self.files)

        session_ctx = (
            nullcontext()
            if getattr(self.file_ops, 'dry_run', False)
            else self.file_ops.operation_session()
        )

        with session_ctx:
            for i, file in enumerate(self.files, 1):
                try:
                    # Check for cancellation
                    if self._cancelled:
                        logger.info("Operation cancelled by user")
                        self.cancelled.emit()  # Emit cancelled signal
                        return  # Exit early
                    
                    # Process each file (respect user overrides from interactive preview)
                    category = self.category_overrides.get(str(file)) or self.file_ops.categorize_file(file)
                    result = self.file_ops.move_file(file, category)
                    
                    if result:  # move_file returns None if user cancels confirmation
                        results['success'].append((file, str(result)))
                        logger.info(f"Successfully processed: {file}")
                    else:
                        results['failed'].append((file, "User cancelled operation"))
                        logger.warning(f"Operation cancelled for: {file}")
                        
                except Exception as e:
                    # Log the error but continue processing other files
                    error_msg = str(e)
                    logger.error(f"Failed to process {file}: {error_msg}")
                    results['failed'].append((file, error_msg))
                
                # Update progress regardless of success/failure
                self.progress.emit(int((i / total) * 100))
        
        # Emit results with success and failure details
        self.finished.emit(results)
    
    def cancel(self):
        """Cancel the ongoing operation"""
        self._cancelled = True
        logger.info("Cancellation requested for processing thread")

class ModelLoaderThread(QThread):
    """
    Background thread to load heavy AI models without freezing the UI.
    """
    finished = pyqtSignal(object, object, object, object)  # ai_classifier, image_analyzer, command_parser, spacy_nlp
    progress = pyqtSignal(str)  # Status messages for loading progress

    def __init__(self, config_manager=None):
        super().__init__()
        self.config_manager = config_manager
    
    def run(self):
        try:
            import sys
            import os
            from pathlib import Path

            logger.info("Starting background model loading...")
            
            # === Load spaCy model first ===
            spacy_nlp = None
            try:
                self.progress.emit("Loading spaCy model...")
                logger.info("Loading spaCy model in background thread")

                import spacy

                # In a PyInstaller frozen bundle the entry-point registry is not
                # available, so spacy.load('en_core_web_sm') fails.  We must load
                # the model by its absolute path instead.
                if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
                    model_path = os.path.join(sys._MEIPASS, 'en_core_web_sm')
                    if not os.path.isdir(model_path):
                        # Fallback: look next to the executable
                        model_path = os.path.join(
                            os.path.dirname(sys.executable), 'en_core_web_sm'
                        )
                    # The package is bundled as en_core_web_sm/en_core_web_sm-X.Y.Z/
                    # (a versioned subfolder that contains config.cfg). Probe for it.
                    if os.path.isdir(model_path) and not os.path.isfile(os.path.join(model_path, 'config.cfg')):
                        for sub in os.listdir(model_path):
                            candidate = os.path.join(model_path, sub)
                            if os.path.isdir(candidate) and os.path.isfile(os.path.join(candidate, 'config.cfg')):
                                model_path = candidate
                                break
                    logger.info(f"Frozen bundle: loading spaCy model from path: {model_path}")
                    spacy_nlp = spacy.load(model_path)
                else:
                    spacy_nlp = spacy.load('en_core_web_sm')

                logger.info("✓ spaCy model loaded successfully")
                self.progress.emit("spaCy model loaded")

            except ImportError as e:
                logger.warning(f"spaCy not installed: {e}")
                logger.info("Application will use basic pattern-based categorization")
                self.progress.emit("spaCy not available - using basic mode")
            except OSError as e:
                # Catches both "model not found" and DLL loading errors
                logger.warning(f"spaCy model/DLL failed to load: {e}")
                logger.info("Application will use basic pattern-based categorization")
                self.progress.emit("spaCy unavailable - using basic mode")
            except Exception as e:
                logger.warning(f"Unexpected error loading spaCy: {e}")
                logger.info("Application will use basic pattern-based categorization")
                self.progress.emit("spaCy loading failed - using basic mode")
            
            # === Load other AI models ===
            # NOTE: These imports come AFTER spaCy to prevent PyTorch's c10.dll
            # from initialising in a broken state inside the QThread before spaCy loads.
            from core.ai_categorizer import AIFileClassifier
            from core.image_analyzer import ImageAnalyzer
            from core.command_parser import CommandParser
            from core.paths import get_data_dir

            self.progress.emit("Loading AI classifier...")
            
            # Initialize AI classifier using configured path or canonical app data dir
            ai_classifier = None
            configured_path = ''
            classifier_type = 'naive_bayes'
            enable_ocr = False
            if self.config_manager is not None:
                configured_path = self.config_manager.get('model_path', '') or ''
                classifier_type = self.config_manager.get('classifier_type', 'naive_bayes') or 'naive_bayes'
                enable_ocr = bool(self.config_manager.get('enable_ocr', False))
            model_path = Path(configured_path).expanduser() if configured_path else (get_data_dir() / 'ai_model.json')
            if model_path.exists() and model_path.suffix.lower() != '.pkl':
                ai_classifier = AIFileClassifier(str(model_path), classifier_type=classifier_type, enable_ocr=enable_ocr)
                logger.info(f"Loaded AI classifier model from {model_path}")
            else:
                ai_classifier = AIFileClassifier(classifier_type=classifier_type, enable_ocr=enable_ocr)
                logger.info("Created new AI classifier")
                
            # Initialize image analyzer
            self.progress.emit("Loading image analyzer...")
            image_analyzer = ImageAnalyzer()
            logger.info("Initialized image analyzer")
            
            # Initialize command parser (shares spaCy and SentenceTransformer models)
            self.progress.emit("Loading command parser...")
            command_parser = CommandParser(spacy_nlp=spacy_nlp)
            logger.info("Initialized command parser")
            
            self.progress.emit("All models loaded")
            self.finished.emit(ai_classifier, image_analyzer, command_parser, spacy_nlp)
            
        except Exception as e:
            logger.error(f"Error in model loader thread: {e}")
            # Emit None to signal failure/partial loading
            self.finished.emit(None, None, None, None)

class CommandParseThread(QThread):
    """Background worker to parse natural language commands without blocking the GUI."""
    finished = pyqtSignal(dict)
    error = pyqtSignal(str)

    def __init__(self, command_parser, command_text):
        super().__init__()
        self.command_parser = command_parser
        self.command_text = command_text

    def run(self):
        try:
            parsed = self.command_parser.parse_command(self.command_text)
            self.finished.emit(parsed)
        except Exception as e:
            self.error.emit(str(e))


class CommandExecuteThread(QThread):
    """Background worker to execute parsed commands without blocking the GUI."""
    finished = pyqtSignal(bool, str)
    error = pyqtSignal(str)

    def __init__(self, command_parser, parsed_command, file_ops):
        super().__init__()
        self.command_parser = command_parser
        self.parsed_command = parsed_command
        self.file_ops = file_ops

    def run(self):
        try:
            success, message = self.command_parser.execute_command(self.parsed_command, self.file_ops)
            self.finished.emit(bool(success), str(message))
        except Exception as e:
            self.error.emit(str(e))


class DuplicateScanThread(QThread):
    """Background worker to scan for duplicate files and storage breakdown."""
    finished = pyqtSignal(dict)
    error = pyqtSignal(str)

    def __init__(self, directory, recursive=True, near_images=False):
        super().__init__()
        self.directory = Path(directory)
        self.recursive = recursive
        self.near_images = near_images

    def run(self):
        try:
            from core.duplicate_finder import DuplicateFinder
            finder = DuplicateFinder()
            duplicates = finder.find_duplicates(self.directory, recursive=self.recursive)
            if self.near_images:
                near = finder.find_near_duplicate_images(self.directory, recursive=self.recursive)
                duplicates.update(near)
            stats = finder.get_duplicate_statistics(duplicates)
            breakdown = finder.get_storage_breakdown(self.directory, recursive=self.recursive)
            self.finished.emit({
                'directory': str(self.directory),
                'duplicates': duplicates,
                'stats': stats,
                'breakdown': breakdown,
            })
        except Exception as e:
            self.error.emit(str(e))


class SessionDetailsDialog(QDialog):
    """Scrollable tabular viewer for large operation sessions."""

    def __init__(self, session_id, operations, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Session Details: {session_id}")
        self.setMinimumSize(780, 480)
        layout = QVBoxLayout(self)

        header = QLabel(f"Session ID: {session_id}  ({len(operations)} operations)")
        header.setStyleSheet("font-weight: bold; font-size: 12pt;")
        layout.addWidget(header)

        table = QTableWidget(len(operations), 5, self)
        table.setHorizontalHeaderLabels(["File", "Original Path", "Destination", "Status", "Timestamp"])
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)

        for row_idx, op in enumerate(operations):
            table.setItem(row_idx, 0, QTableWidgetItem(str(op.get('file_name', ''))))
            table.setItem(row_idx, 1, QTableWidgetItem(str(op.get('original_path', ''))))
            table.setItem(row_idx, 2, QTableWidgetItem(str(op.get('new_path', ''))))
            table.setItem(row_idx, 3, QTableWidgetItem(str(op.get('status', ''))))
            table.setItem(row_idx, 4, QTableWidgetItem(str(op.get('timestamp', ''))))

        layout.addWidget(table)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)


class PreviewDialog(QDialog):
    """Interactive dialog to preview, toggle, and override file operations before execution."""

    def __init__(self, dry_run_manager, parent=None, categories=None):
        super().__init__(parent)
        self.dry_run_manager = dry_run_manager
        self.operations = list(self.dry_run_manager.get_operations())
        op_cats = [op.get('category', '') for op in self.operations if op.get('category')]
        merged = sorted(set((categories or []) + op_cats + ['misc/other']))
        self.available_categories = merged
        self._row_controls = []
        self.setup_ui()

    def setup_ui(self):
        """Set up the interactive preview table dialog UI."""
        self.setWindowTitle("Preview File Operations")
        self.setMinimumSize(780, 520)

        layout = QVBoxLayout(self)

        header_label = QLabel(f"📋 {len(self.operations)} file operations planned:")
        header_label.setStyleSheet("font-size: 14pt; font-weight: bold; padding: 10px;")
        layout.addWidget(header_label)

        # Bulk selection controls
        select_bar = QHBoxLayout()
        select_all_btn = QPushButton("Select All")
        deselect_all_btn = QPushButton("Deselect All")
        select_all_btn.clicked.connect(lambda: self._set_all_checked(True))
        deselect_all_btn.clicked.connect(lambda: self._set_all_checked(False))
        select_bar.addWidget(select_all_btn)
        select_bar.addWidget(deselect_all_btn)
        select_bar.addStretch()
        layout.addLayout(select_bar)

        # Interactive QTableWidget
        self.table = QTableWidget(len(self.operations), 5, self)
        self.table.setHorizontalHeaderLabels(["Include", "Operation", "File", "Category", "Destination"])
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)

        self._row_controls = []
        for row_idx, op in enumerate(self.operations):
            chk_item = QTableWidgetItem()
            chk_item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            chk_item.setCheckState(Qt.CheckState.Checked)
            self.table.setItem(row_idx, 0, chk_item)

            op_item = QTableWidgetItem(str(op.get('operation', 'move')).upper())
            op_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            self.table.setItem(row_idx, 1, op_item)

            file_item = QTableWidgetItem(str(op.get('filename', '')))
            file_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            self.table.setItem(row_idx, 2, file_item)

            cat_combo = QComboBox(self.table)
            cat_combo.setEditable(True)
            cat_combo.addItems(self.available_categories)
            orig_cat = str(op.get('category', '') or 'misc/other')
            if cat_combo.findText(orig_cat) < 0:
                cat_combo.addItem(orig_cat)
            cat_combo.setCurrentText(orig_cat)
            self.table.setCellWidget(row_idx, 3, cat_combo)

            dest_item = QTableWidgetItem(str(op.get('destination', '')))
            dest_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            self.table.setItem(row_idx, 4, dest_item)

            def _on_cat_changed(new_cat, _row=row_idx, _orig_dest=str(op.get('destination', '')), _fname=str(op.get('filename', ''))):
                base_root = Path(_orig_dest).parent
                # Recompute preview destination if possible
                try:
                    orig_cat_parts = len(Path(op.get('category', '')).parts)
                    root = Path(_orig_dest).parent
                    for _ in range(orig_cat_parts):
                        root = root.parent
                    updated = str(root / new_cat / _fname) if new_cat else _orig_dest
                except Exception:
                    updated = _orig_dest
                self.table.item(_row, 4).setText(updated)

            cat_combo.currentTextChanged.connect(_on_cat_changed)
            self._row_controls.append((chk_item, cat_combo, op, orig_cat))

        layout.addWidget(self.table)

        summary_text = self._get_summary()
        summary_label = QLabel(summary_text)
        summary_label.setStyleSheet(
            "padding: 10px; background-color: #252526; "
            "border: 1px solid #3e3e42; border-radius: 5px; color: #ffffff;"
        )
        layout.addWidget(summary_label)

        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        button_box.accepted.connect(self.accept)
        button_box.rejected.connect(self.reject)
        button_box.button(QDialogButtonBox.StandardButton.Ok).setText("Continue")
        button_box.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancel")
        layout.addWidget(button_box)

    def _set_all_checked(self, checked: bool):
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for chk_item, _, _, _ in self._row_controls:
            chk_item.setCheckState(state)

    def get_selected_plan(self):
        """Return (selected_sources, category_overrides, user_corrections) from user edits."""
        selected_files = []
        category_overrides = {}
        user_corrections = []
        for chk_item, cat_combo, op, orig_cat in self._row_controls:
            if chk_item.checkState() != Qt.CheckState.Checked:
                continue
            src = op.get('source', '')
            if not src:
                continue
            selected_files.append(src)
            chosen_cat = cat_combo.currentText().strip() or orig_cat
            if chosen_cat != orig_cat:
                category_overrides[src] = chosen_cat
                user_corrections.append((src, chosen_cat))
        return selected_files, category_overrides, user_corrections
    
    def _format_operations_table(self, operations):
        """Format operations as a text table"""
        lines = []
        lines.append("=" * 80)
        lines.append(f"{'Operation':<12} {'File':<30} {'→':<3} {'Destination'}")
        lines.append("=" * 80)
        
        for op in operations:
            operation_icon = {
                'move': '📦 MOVE',
                'copy': '📄 COPY',
                'rename': '✏️ RENAME',
                'delete': '🗑️ DELETE'
            }.get(op['operation'], '📌 ' + op['operation'].upper())
            
            filename = op['filename'][:28] + '..' if len(op['filename']) > 30 else op['filename']
            dest = op['destination']
            
            lines.append(f"{operation_icon:<12} {filename:<30} {'→':<3} {dest}")
        
        lines.append("=" * 80)
        lines.append("")
        lines.append(f"✨ Total: {len(operations)} files will be processed")
        lines.append("💡 Click 'Continue' to execute these operations")
        lines.append("   Click 'Cancel' to abort")
        
        return "\n".join(lines)
    
    def _get_summary(self):
        """Get summary of operations"""
        operations = self.dry_run_manager.get_operations()
        
        # Count by operation type
        ops_by_type = {}
        for op in operations:
            op_type = op['operation']
            ops_by_type[op_type] = ops_by_type.get(op_type, 0) + 1
        
        # Count by category
        ops_by_category = {}
        for op in operations:
            if op['category']:
                ops_by_category[op['category']] = ops_by_category.get(op['category'], 0) + 1
        
        summary_lines = []
        summary_lines.append("📊 Summary:")
        
        for op_type, count in ops_by_type.items():
            summary_lines.append(f"  • {op_type.capitalize()}: {count} files")
        
        return "\n".join(summary_lines)

class MainWindow(QMainWindow):
    def __init__(self, history_manager):
        super().__init__()
        self.history_manager = history_manager
        self.selected_files = []
        
        # Initialize config manager for persistent settings
        self.config_manager = ConfigManager()
        
        # Initialize components - set file_ops to None initially
        # It will be initialized only when needed
        self.file_ops = None
        self.watcher = None
        
        # Initialize categorizer (lightweight) - spaCy/AI/image models will be injected later
        from core.categorization import FileCategorizationAI
        self.categorizer = FileCategorizationAI(nlp=None, config_manager=self.config_manager)
        
        # Delay scheduler initialization until file_ops is ready
        # This prevents crashes when scheduled jobs trigger before file_ops exists
        self.scheduler = None
        
        # Advanced features will be loaded in background
        self.ai_classifier = None
        self.image_analyzer = None
        self.command_parser = None
        
        # Load categories from config_manager
        categories_dict = self.config_manager.get_categories()
        
        # Build flat categories for UI dropdowns
        # Convert new format {main: {sub: {extensions: [...], patterns: [...]}}} to flat format
        self.categories = {}
        self.flat_categories = {}
        
        for main_cat, subcats in categories_dict.items():
            self.categories[main_cat] = {}
            for subcat, details in subcats.items():
                cat_name = f"{main_cat}/{subcat}"
                # Extract extensions from the new format
                if isinstance(details, dict) and 'extensions' in details:
                    extensions = details['extensions']
                elif isinstance(details, list):
                    # Backward compatibility with old format
                    extensions = details
                else:
                    extensions = []
                
                self.categories[main_cat][subcat] = extensions
                self.flat_categories[cat_name] = extensions
        
        # UI
        self.setup_ui()
        
        # Enable drag and drop
        self.setAcceptDrops(True)
        
        # Preview mode state
        self.preview_mode = False
        self.dup_scan_thread = None
        self.last_duplicates = {}
        self.last_dup_stats = {}
        
        # Initialize advanced features
        self.init_advanced_features()
        self._refresh_pending_recovery_notice()

    def init_advanced_features(self):
        """Start background loading of advanced features"""
        self.status_bar.showMessage("Loading AI models...")

        # Pre-warm PyTorch on the MAIN thread before spawning the QThread.
        # On Windows, c10.dll (and other PyTorch DLLs) can only be fully
        # initialised from the process's primary thread; if a QThread loads
        # them first it raises WinError 1114 and breaks spaCy loading too.
        try:
            import torch  # noqa: F401 – side-effect import only
        except Exception:
            pass  # torch not installed – that's fine, spaCy doesn't need it

        self.loader_thread = ModelLoaderThread(config_manager=self.config_manager)
        self.loader_thread.finished.connect(self.on_models_loaded)
        self.loader_thread.progress.connect(self.on_loading_progress)
        self.loader_thread.start()
    
    def on_loading_progress(self, message):
        """Update status bar with loading progress"""
        self.status_bar.showMessage(message)
        logger.debug(f"Loading progress: {message}")
        
    def on_models_loaded(self, ai_classifier, image_analyzer, command_parser, spacy_nlp):
        """Handle completion of background model loading"""
        self.ai_classifier = ai_classifier
        self.image_analyzer = image_analyzer
        self.command_parser = command_parser
        
        # Inject loaded models into categorizer
        if spacy_nlp is not None:
            self.categorizer.set_nlp_model(spacy_nlp)
            logger.info("spaCy model injected into categorizer")
        if image_analyzer is not None:
            self.categorizer.set_image_analyzer(image_analyzer)
        if ai_classifier is not None:
            self.categorizer.set_ai_classifier(ai_classifier)
        if self.file_ops is not None:
            self.file_ops._categorizer = self.categorizer
        
        # Update status based on what loaded successfully
        if self.ai_classifier and spacy_nlp:
            self.status_bar.showMessage("Ready (AI Enabled)")
            logger.info("All models loaded successfully - full AI features enabled")
        elif spacy_nlp:
            self.status_bar.showMessage("Ready (AI Partially Enabled)")
            logger.info("spaCy loaded but some AI features unavailable")
        elif self.ai_classifier:
            self.status_bar.showMessage("Ready (Basic AI - spaCy Unavailable)")
            logger.warning("spaCy model not available - using basic categorization")
        else:
            self.status_bar.showMessage("Ready (Basic Mode - AI Unavailable)")
            logger.warning("Advanced features failed to load")
            
            # Show warning dialog to inform user about AI unavailability
            QMessageBox.warning(
                self, 
                "AI Features Unavailable",
                "Advanced AI features could not be loaded. "
                "The app will use basic file categorization.\n\n"
                "You can still organize files, but categorization may be less accurate."
            )
        
        # Clean up loader thread
        if hasattr(self, 'loader_thread') and self.loader_thread:
            self.loader_thread.quit()
            self.loader_thread.wait()
            self.loader_thread.deleteLater()
            self.loader_thread = None
        
        # Apply saved settings after models are loaded
        self.apply_saved_settings()
    
    def apply_saved_settings(self):
        """Apply saved settings from config on application startup"""
        if not self.config_manager:
            return
        
        try:
            logger.info("Applying saved settings from config")

            watch_folder = self.config_manager.get('watch_folder', '')
            schedule_folder = self.config_manager.get('schedule_folder', '')
            dest_base = (
                self.config_manager.get('default_destination_dir', '')
                or self.config_manager.get_last_directory('destination')
            )

            # Initialize file_ops automatically when a destination folder is known
            if self.file_ops is None and dest_base and Path(dest_base).exists():
                startup_allowed = [
                    p for p in (watch_folder, schedule_folder)
                    if p and Path(p).exists()
                ]
                self._ensure_file_ops(dest_base, "Organized Files", allowed_dirs=startup_allowed)
            
            # Auto-sort settings
            if self.config_manager.get('auto_sort_enabled', False):
                raw_profiles = list(self.config_manager.get('watch_profiles', []) or [])
                recursive = self.config_manager.get('recursive_watch', True)
                delay_sort = self.config_manager.get('delay_sort', True)
                active_profiles = []
                if watch_folder and Path(watch_folder).exists():
                    active_profiles.append({
                        'path': watch_folder,
                        'recursive': recursive,
                        'delay_sort': delay_sort,
                        'enabled': True,
                    })
                for p in raw_profiles:
                    if isinstance(p, dict) and p.get('enabled', True) and p.get('path') and Path(p['path']).exists():
                        active_profiles.append(p)
                if active_profiles:
                    watch_roots = [p['path'] for p in active_profiles]
                    if self.file_ops is None:
                        fallback_dest = str(Path(watch_roots[0]).parent)
                        self._ensure_file_ops(fallback_dest, "Organized Files", allowed_dirs=watch_roots)
                    else:
                        self._ensure_file_ops(self.file_ops.base_dir.parent, self.file_ops.base_dir.name, allowed_dirs=watch_roots)
                    if self.file_ops is not None:
                        try:
                            if len(active_profiles) > 1:
                                self.watcher = MultiFolderWatcher(
                                    active_profiles,
                                    self.file_ops,
                                    self.categorizer,
                                )
                            else:
                                self.watcher = FolderWatcher(
                                    active_profiles[0]['path'],
                                    self.file_ops,
                                    self.categorizer,
                                    recursive=recursive,
                                    delay_sort=delay_sort,
                                )
                            self.watcher.start()
                            self.auto_sort_action.blockSignals(True)
                            try:
                                self.auto_sort_action.setChecked(True)
                            finally:
                                self.auto_sort_action.blockSignals(False)
                            label_suffix = (
                                f"{len(active_profiles)} profiles"
                                if len(active_profiles) > 1
                                else Path(self.watcher.watch_path).name
                            )
                            self.auto_sort_action.setText(f"Auto-Sort: On ({label_suffix})")
                            self.status_bar.showMessage(f"Auto-sort enabled ({label_suffix})")
                            logger.info(f"Started auto-sort watcher for {len(active_profiles)} profile(s)")
                        except Exception as e:
                            logger.error(f"Error starting watcher: {e}")
                    else:
                        logger.info("Skipping auto-sort: file_ops could not be initialized")
            
            # Schedule settings
            if self.config_manager.get('schedule_enabled', False):
                if schedule_folder and Path(schedule_folder).exists():
                    if self.file_ops is None:
                        fallback_dest = str(Path(schedule_folder).parent)
                        self._ensure_file_ops(fallback_dest, "Organized Files", allowed_dirs=[schedule_folder])
                    if self.file_ops is not None:
                        if not self.scheduler:
                            self.scheduler = SortScheduler(self.file_ops, self.categorizer)
                        self.scheduler.start()
                        
                        scheduled_jobs = self.config_manager.get('scheduled_jobs', [])
                        if isinstance(scheduled_jobs, list) and scheduled_jobs:
                            for idx, job_cfg in enumerate(scheduled_jobs):
                                try:
                                    j_folder = job_cfg.get('folder_path', '')
                                    if not j_folder or not Path(j_folder).exists():
                                        continue
                                    j_type = job_cfg.get('trigger_type', 'daily')
                                    j_name = job_cfg.get('name') or f"schedule_{idx}_{Path(j_folder).name}"
                                    self.scheduler.add_job(
                                        j_folder,
                                        name=j_name,
                                        trigger_type=j_type,
                                        day_of_week=job_cfg.get('day_of_week'),
                                        hour=job_cfg.get('hour', 0),
                                        minute=job_cfg.get('minute', 0),
                                        day=job_cfg.get('day', 1),
                                        replace=True,
                                    )
                                except Exception as je:
                                    logger.error(f"Error adding scheduled job {job_cfg}: {je}")
                        else:
                            schedule_type = self.config_manager.get('schedule_type', 'daily')
                            hour = self.config_manager.get('schedule_hour', 0)
                            minute = self.config_manager.get('schedule_minute', 0)
                            day = self.config_manager.get('schedule_day', 0)

                            try:
                                job_name = f"schedule_{Path(schedule_folder).name}"
                                day_of_week = day if schedule_type == 'weekly' else None
                                month_day = max(1, min(31, day if isinstance(day, int) and day >= 1 else 1))
                                self.scheduler.add_job(
                                    schedule_folder,
                                    name=job_name,
                                    trigger_type=schedule_type,
                                    day_of_week=day_of_week,
                                    hour=hour,
                                    minute=minute,
                                    day=month_day,
                                    replace=True,
                                )
                                logger.info(f"Added {schedule_type} schedule for: {schedule_folder}")
                            except Exception as e:
                                logger.error(f"Error adding scheduled job: {e}")
                    else:
                        logger.info("Skipping scheduler: file_ops could not be initialized")
            
            # AI settings
            if self.config_manager.get('ai_enabled', False):
                model_path = self.config_manager.get('model_path', '')
                if model_path and Path(model_path).exists():
                    try:
                        from core.ai_categorizer import AIFileClassifier
                        self.ai_classifier = AIFileClassifier(model_path)
                        self.categorizer.set_ai_classifier(self.ai_classifier)
                        logger.info(f"Loaded AI classifier from: {model_path}")
                    except Exception as e:
                        logger.error(f"Error loading AI classifier: {e}")
            
            logger.info("Finished applying saved settings")
            
        except Exception as e:
            logger.error(f"Error applying saved settings: {e}")
    
    def closeEvent(self, event):
        """Handle window close event"""
        try:
            logger.info("Application closing, cleaning up resources...")
            
            # Close history manager database connection
            if hasattr(self, 'history_manager') and self.history_manager:
                self.history_manager.close()
                logger.info("History manager closed")
            
            # Finalize file operations if active
            if hasattr(self, 'file_ops') and self.file_ops:
                if hasattr(self.file_ops, 'session_active') and self.file_ops.session_active:
                    self.file_ops.finalize_operations()
                    logger.info("File operations finalized")
            
            # Clean up background threads
            if hasattr(self, 'processing_thread') and self.processing_thread:
                if self.processing_thread.isRunning():
                    self.processing_thread.cancel()
                    self.processing_thread.quit()
                    self.processing_thread.wait(5000)
                self.processing_thread.deleteLater()
                logger.info("Processing thread cleaned up")
            
            if hasattr(self, '_cmd_thread') and self._cmd_thread:
                if self._cmd_thread.isRunning():
                    self._cmd_thread.quit()
                    self._cmd_thread.wait(5000)
                self._cmd_thread.deleteLater()
                self._cmd_thread = None

            if hasattr(self, 'dup_scan_thread') and self.dup_scan_thread:
                if self.dup_scan_thread.isRunning():
                    self.dup_scan_thread.quit()
                    self.dup_scan_thread.wait(5000)
                self.dup_scan_thread.deleteLater()
                self.dup_scan_thread = None

            if hasattr(self, 'loader_thread') and self.loader_thread:
                if self.loader_thread.isRunning():
                    self.loader_thread.quit()
                    self.loader_thread.wait(5000)
                self.loader_thread.deleteLater()
                logger.info("Loader thread cleaned up")
            
            # Stop scheduler
            if hasattr(self, 'scheduler') and self.scheduler:
                self.scheduler.stop()
                logger.info("Scheduler stopped")
            
            # Stop watcher
            if hasattr(self, 'watcher') and self.watcher:
                self.watcher.stop()
                logger.info("Watcher stopped")
            
            logger.info("Resource cleanup completed successfully")
            event.accept()
            
        except Exception as e:
            logger.error(f"Error during window close: {e}")
            # Accept the event anyway to allow the window to close
            event.accept()

    
    def _ensure_file_ops(self, base_path, folder_name, allowed_dirs=None):
        """
        Ensure FileOperations is initialized with valid parameters.
        Also initializes scheduler when file_ops is created.
        
        Args:
            base_path: Base directory path
            folder_name: Organization folder name
            allowed_dirs: Additional directories to allow (e.g. source file locations)
            
        Returns:
            bool: True if file_ops is ready, False otherwise
        """
        try:
            if self.file_ops is None:
                # Pass config_manager, allowed_dirs, and categorizer to FileOperations
                self.file_ops = FileOperations(
                    base_path, folder_name,
                    config_manager=self.config_manager,
                    allowed_dirs=allowed_dirs,
                    categorizer=self.categorizer,
                )
                
                # Initialize scheduler now that file_ops exists
                if self.scheduler is None:
                    from core.scheduler import SortScheduler
                    self.scheduler = SortScheduler(self.file_ops, self.categorizer)
                    if not self.scheduler.scheduler.running:
                        self.scheduler.start()
                    logger.info("Scheduler initialized with file_ops")
                else:
                    # Scheduler exists, just update file_ops
                    self.scheduler.file_ops = self.file_ops
                    if not self.scheduler.scheduler.running:
                        self.scheduler.start()
            else:
                # file_ops already exists — extend its allowed dirs with any new ones
                if allowed_dirs:
                    for d in allowed_dirs:
                        try:
                            resolved = Path(d).resolve()
                            if resolved not in self.file_ops.allowed_dirs:
                                self.file_ops.allowed_dirs.append(resolved)
                        except Exception:
                            pass
            if self.config_manager and base_path:
                self.config_manager.set('default_destination_dir', str(base_path))
            return True
        except ValueError as e:
            self.show_message("Configuration Error", str(e), QMessageBox.Icon.Warning)
            return False
        except Exception as e:
            self.show_message("Error", f"Failed to initialize file operations: {str(e)}", QMessageBox.Icon.Critical)
            return False

    def setup_ui(self):
        self.setWindowTitle("Sortify - Smart File Organizer")
        self.setMinimumSize(900, 700)
        
        # Set window icon from resolved application resources
        from core.paths import get_base_path
        base_dir = get_base_path()
        icon_path = base_dir / "resources" / "icons" / "app_icon.png"
        if not icon_path.exists():
            icon_path = base_dir / "resources" / "icons" / "app_icon.ico"
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))

        # central widget and main layout
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setSpacing(20)
        main_layout.setContentsMargins(20, 20, 20, 20)

        # Create tabs
        self.tabs = QTabWidget()
        self.main_tab = QWidget()
        self.history_tab = QWidget()
        self.command_tab = QWidget()
        self.duplicates_tab = QWidget()
        
        self.tabs.addTab(self.main_tab, "Organize")
        self.tabs.addTab(self.history_tab, "History")
        self.tabs.addTab(self.command_tab, "Commands")
        self.tabs.addTab(self.duplicates_tab, "Duplicates & Storage")
        
        # Setup each tab
        self.setup_main_tab()
        self.setup_history_tab()
        self.setup_command_tab()
        self.setup_duplicates_tab()
        
        main_layout.addWidget(self.tabs)
        
        # Status bar
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage("Ready")
        
        # Toolbar
        self.setup_toolbar()

    def setup_toolbar(self):
        """Set up the toolbar"""
        toolbar = QToolBar("Main Toolbar")
        toolbar.setIconSize(QSize(24, 24))
        self.addToolBar(toolbar)
        
        # Settings action
        settings_action = QAction("Settings", self)
        settings_action.triggered.connect(self.open_settings)
        toolbar.addAction(settings_action)
        
        # Auto-sort toggle
        self.auto_sort_action = QAction("Auto-Sort: Off", self)
        self.auto_sort_action.setCheckable(True)
        self.auto_sort_action.toggled.connect(self.toggle_auto_sort)
        toolbar.addAction(self.auto_sort_action)
        
        toolbar.addSeparator()
        
        # Undo action
        undo_action = QAction("Undo Last Action", self)
        undo_action.triggered.connect(self.undo_last_action)
        toolbar.addAction(undo_action)

        # Redo action
        redo_action = QAction("Redo Last Action", self)
        redo_action.triggered.connect(self.redo_last_action)
        toolbar.addAction(redo_action)
        
        # Undo last session action
        undo_session_action = QAction("Undo Last Session", self)
        undo_session_action.triggered.connect(self.undo_last_session)
        toolbar.addAction(undo_session_action)

    def setup_main_tab(self):
        """Set up the main organization tab"""
        layout = QVBoxLayout(self.main_tab)
        
        # Header with search
        search_layout = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search files...")
        self.search_input.setMinimumHeight(40)
        search_button = QPushButton("Search")
        search_button.setMinimumHeight(40)
        search_layout.addWidget(self.search_input)
        search_layout.addWidget(search_button)

        # Action buttons
        button_layout = QHBoxLayout()
        self.select_button = QPushButton("Select Files")
        self.select_folder_button = QPushButton("Select Folder")
        self.move_button = QPushButton("Move Files")
        self.move_button.setObjectName("primaryButton")  # Set ID for blue styling
        self.undo_button = QPushButton("Undo Last Action")
        
        for button in [self.select_button, self.select_folder_button, self.move_button, self.undo_button]:
            button.setMinimumHeight(40)
            button_layout.addWidget(button)

        # File list with drag & drop support
        file_list_label = QLabel("Selected Files (Drag & Drop Files Here)")
        file_list_label.setObjectName("sectionHeader")
        self.file_list = QListWidget()
        self.file_list.setMinimumHeight(200)
        self.file_list.setAcceptDrops(True)
        
        # Progress bar and cancel button
        progress_layout = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setMinimumHeight(40)
        self.cancel_button.setVisible(False)
        self.cancel_button.clicked.connect(self._cancel_operation)
        
        progress_layout.addWidget(self.progress_bar)
        progress_layout.addWidget(self.cancel_button)

        # organization options
        organize_layout = QHBoxLayout()
        self.organize_combo = QComboBox()
        self.organize_combo.addItems(['All Categories'] + list(self.flat_categories.keys()))
        
        # Add preview mode checkbox
        self.preview_checkbox = QCheckBox("Preview Mode")
        self.preview_checkbox.setToolTip("Preview file operations before executing them")
        
        organize_button = QPushButton("Organize Files")
        organize_button.setObjectName("organize_button") # Set ID for styling
        organize_layout.addWidget(QLabel("Organize by:"))
        organize_layout.addWidget(self.organize_combo)
        organize_layout.addWidget(self.preview_checkbox)
        organize_layout.addWidget(organize_button)

        # all widgets to main layout
        layout.addLayout(search_layout)
        layout.addLayout(button_layout)
        layout.addLayout(organize_layout)
        layout.addWidget(file_list_label)
        layout.addWidget(self.file_list)
        layout.addLayout(progress_layout)

        # Connect signals
        self.select_button.clicked.connect(self.select_files)
        self.select_folder_button.clicked.connect(self.select_folder)
        self.move_button.clicked.connect(self.move_files)
        self.undo_button.clicked.connect(self.undo_last_action)
        search_button.clicked.connect(self.search_files)
        self.search_input.returnPressed.connect(self.search_files)
        self.search_input.textChanged.connect(self._on_search_text_changed)
        organize_button.clicked.connect(self.organize_files)

    def setup_history_tab(self):
        """Set up the history tab"""
        layout = QVBoxLayout(self.history_tab)
        
        # Tab widget for History and Sessions
        tabs = QTabWidget()
        
        # --- History Tab ---
        history_widget = QWidget()
        history_layout = QVBoxLayout(history_widget)
        
        # History list and search filter
        history_label = QLabel("Recent Actions")
        history_label.setObjectName("sectionHeader")
        self.history_search_input = QLineEdit()
        self.history_search_input.setPlaceholderText("Filter history by filename or path...")
        self.history_search_input.textChanged.connect(lambda _: self.refresh_history())
        self.history_list = QListWidget()
        
        # Undo / Redo / Recovery buttons
        undo_layout = QHBoxLayout()
        self.undo_selected_button = QPushButton("Undo Selected")
        self.redo_last_button = QPushButton("Redo Last Action")
        self.recover_pending_button = QPushButton("Recover Interrupted")
        self.recover_pending_button.setVisible(False)
        self.clear_history_button = QPushButton("Clear History")
        
        undo_layout.addWidget(self.undo_selected_button)
        undo_layout.addWidget(self.redo_last_button)
        undo_layout.addWidget(self.recover_pending_button)
        undo_layout.addWidget(self.clear_history_button)
        
        history_layout.addWidget(history_label)
        history_layout.addWidget(self.history_search_input)
        history_layout.addWidget(self.history_list)
        history_layout.addLayout(undo_layout)
        
        # --- Sessions Tab ---
        sessions_widget = QWidget()
        sessions_layout = QVBoxLayout(sessions_widget)
        
        sessions_label = QLabel("Operation Sessions")
        sessions_label.setObjectName("sectionHeader")
        self.sessions_list = QListWidget()
        
        # Session buttons
        session_button_layout = QHBoxLayout()
        self.view_session_button = QPushButton("View Session Details")
        self.undo_session_button = QPushButton("Undo Selected Session")
        self.refresh_sessions_button = QPushButton("Refresh")
        
        session_button_layout.addWidget(self.view_session_button)
        session_button_layout.addWidget(self.undo_session_button)
        session_button_layout.addWidget(self.refresh_sessions_button)
        
        sessions_layout.addWidget(sessions_label)
        sessions_layout.addWidget(self.sessions_list)
        sessions_layout.addLayout(session_button_layout)
        
        # Add tabs
        tabs.addTab(history_widget, "History")
        tabs.addTab(sessions_widget, "Sessions")
        layout.addWidget(tabs)
        
        # Connect signals
        self.undo_selected_button.clicked.connect(self.undo_selected_action)
        self.redo_last_button.clicked.connect(self.redo_last_action)
        self.recover_pending_button.clicked.connect(self.recover_interrupted_operations)
        self.clear_history_button.clicked.connect(self.clear_history)
        self.view_session_button.clicked.connect(self.view_session_details)
        self.undo_session_button.clicked.connect(self.undo_selected_session)
        self.refresh_sessions_button.clicked.connect(self.refresh_sessions)
        
        # Populate history and sessions
        self.refresh_history()
        self.refresh_sessions()

    def setup_command_tab(self):
        """Set up the natural language command tab"""
        layout = QVBoxLayout(self.command_tab)
        
        # Command input
        command_label = QLabel("Enter Natural Language Command:")
        command_label.setObjectName("sectionHeader")
        
        self.command_input = QLineEdit()
        self.command_input.setPlaceholderText("E.g., 'Move all PDFs older than 30 days to Archive folder'")
        self.command_input.setMinimumHeight(40)
        
        self.execute_command_button = QPushButton("Execute Command")
        self.execute_command_button.setObjectName("primaryButton")
        self.execute_command_button.setMinimumHeight(40)
        
        # Example commands
        examples_label = QLabel("Example Commands:")
        examples_label.setObjectName("sectionHeader")
        # Add margin top using QSS if possible, or keep simple
        
        examples = [
            "Move all PDFs to Archive folder",
            "Move all files older than 30 days to Archive folder",
            "Sort Downloads folder",
            "Organize Documents by type"
        ]
        
        self.examples_list = QListWidget()
        self.examples_list.addItems(examples)
        self.examples_list.itemClicked.connect(self.use_example_command)
        
        # Command output
        output_label = QLabel("Command Output:")
        output_label.setObjectName("sectionHeader")
        
        self.command_output = QListWidget()
        
        layout.addWidget(command_label)
        layout.addWidget(self.command_input)
        layout.addWidget(self.execute_command_button)
        layout.addWidget(examples_label)
        layout.addWidget(self.examples_list)
        layout.addWidget(output_label)
        layout.addWidget(self.command_output)
        
        # Connect signals
        self.execute_command_button.clicked.connect(self.execute_command)

    def setup_duplicates_tab(self):
        """Set up the Duplicate Finder, Storage Analytics, and Quarantine tab."""
        layout = QVBoxLayout(self.duplicates_tab)

        # Directory selection row
        dir_row = QHBoxLayout()
        self.dup_dir_input = QLineEdit()
        self.dup_dir_input.setPlaceholderText("Select directory to scan for duplicate files and storage analytics...")
        self.dup_browse_btn = QPushButton("Browse")
        self.dup_recursive_cb = QCheckBox("Include Subfolders")
        self.dup_recursive_cb.setChecked(True)
        self.dup_near_cb = QCheckBox("Near-Duplicate Images")
        self.dup_near_cb.setChecked(False)
        self.dup_scan_btn = QPushButton("Scan Duplicates")
        self.dup_scan_btn.setObjectName("primaryButton")

        dir_row.addWidget(self.dup_dir_input, 1)
        dir_row.addWidget(self.dup_browse_btn)
        dir_row.addWidget(self.dup_recursive_cb)
        dir_row.addWidget(self.dup_near_cb)
        dir_row.addWidget(self.dup_scan_btn)
        layout.addLayout(dir_row)

        # Storage analytics summary
        self.dup_stats_label = QLabel("No scan run yet. Select a folder and click Scan Duplicates.")
        self.dup_stats_label.setWordWrap(True)
        self.dup_stats_label.setObjectName("sectionHeader")
        layout.addWidget(self.dup_stats_label)

        # Duplicate groups table
        self.dup_table = QTableWidget(0, 4, self.duplicates_tab)
        self.dup_table.setHorizontalHeaderLabels(["Group", "Action", "Size", "File Path"])
        self.dup_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.dup_table.setAlternatingRowColors(True)
        self.dup_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.dup_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.dup_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.dup_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.dup_table)

        # Action bar
        action_row = QHBoxLayout()
        self.quarantine_dups_btn = QPushButton("Move Duplicates to Quarantine")
        self.quarantine_dups_btn.setEnabled(False)
        self.restore_quarantine_btn = QPushButton("Restore Last Quarantined")
        action_row.addWidget(self.quarantine_dups_btn)
        action_row.addWidget(self.restore_quarantine_btn)
        action_row.addStretch()
        layout.addLayout(action_row)

        self.dup_browse_btn.clicked.connect(self.browse_duplicates_dir)
        self.dup_scan_btn.clicked.connect(self.scan_duplicates)
        self.quarantine_dups_btn.clicked.connect(self.quarantine_selected_duplicates)
        self.restore_quarantine_btn.clicked.connect(self.restore_last_quarantined)

    def browse_duplicates_dir(self):
        """Prompt user for a directory to scan for duplicates."""
        last_dir = self.config_manager.get_last_directory('file') if self.config_manager else ''
        folder = QFileDialog.getExistingDirectory(self, "Select Directory to Scan", last_dir)
        if folder:
            self.dup_dir_input.setText(folder)

    def scan_duplicates(self, directory=None):
        """Scan directory for duplicate files and storage analytics in a background thread."""
        target = directory or self.dup_dir_input.text().strip()
        if not target or not Path(target).is_dir():
            self.show_message("Invalid Folder", "Please select a valid folder to scan.", QMessageBox.Icon.Warning)
            return

        if self.dup_scan_thread and self.dup_scan_thread.isRunning():
            self.dup_scan_thread.quit()
            self.dup_scan_thread.wait(5000)

        self.dup_scan_btn.setEnabled(False)
        self.quarantine_dups_btn.setEnabled(False)
        self.dup_stats_label.setText(f"Scanning {target}...")
        self.status_bar.showMessage(f"Scanning duplicates in {target}...")

        self.dup_scan_thread = DuplicateScanThread(
            target,
            recursive=self.dup_recursive_cb.isChecked(),
            near_images=self.dup_near_cb.isChecked(),
        )
        self.dup_scan_thread.finished.connect(self._on_duplicates_scan_finished)
        self.dup_scan_thread.error.connect(self._on_duplicates_scan_error)
        self.dup_scan_thread.start()

    def _on_duplicates_scan_finished(self, payload):
        """Populate duplicate table and storage analytics when background scan finishes."""
        self.dup_scan_btn.setEnabled(True)
        duplicates = payload.get('duplicates', {}) or {}
        stats = payload.get('stats', {}) or {}
        breakdown = payload.get('breakdown', {}) or {}

        self.last_duplicates = duplicates
        self.last_dup_stats = stats

        rows = []
        for idx, (group_key, paths) in enumerate(duplicates.items(), 1):
            sorted_paths = sorted(paths, key=lambda p: str(p))
            for pos, p in enumerate(sorted_paths):
                try:
                    sz = Path(p).stat().st_size
                except OSError:
                    sz = 0
                role = "Keep (Original)" if pos == 0 else "Quarantine Candidate"
                rows.append((f"#{idx} ({str(group_key)[:10]})", role, f"{sz:,} B", str(p)))

        self.dup_table.setRowCount(len(rows))
        for r_idx, (grp, role, sz_txt, path_txt) in enumerate(rows):
            self.dup_table.setItem(r_idx, 0, QTableWidgetItem(grp))
            self.dup_table.setItem(r_idx, 1, QTableWidgetItem(role))
            self.dup_table.setItem(r_idx, 2, QTableWidgetItem(sz_txt))
            self.dup_table.setItem(r_idx, 3, QTableWidgetItem(path_txt))

        top_exts = ", ".join(
            f"{ext}: {size / (1024 * 1024):.2f} MB"
            for ext, size in list(breakdown.items())[:4]
        ) or "none"

        self.dup_stats_label.setText(
            f"Duplicate Groups: {stats.get('duplicate_groups', 0)} | "
            f"Reclaimable Space: {stats.get('wasted_space_mb', 0):.2f} MB "
            f"({stats.get('wasted_space_bytes', 0):,} B) | Top Types: {top_exts}"
        )
        self.quarantine_dups_btn.setEnabled(bool(duplicates))
        self.status_bar.showMessage("Duplicate scan completed")

    def _on_duplicates_scan_error(self, message):
        self.dup_scan_btn.setEnabled(True)
        self.dup_stats_label.setText(f"Scan error: {message}")
        self.status_bar.showMessage("Duplicate scan failed")

    def quarantine_selected_duplicates(self, confirm=True):
        """Move non-kept duplicate copies to safe Quarantine Trash."""
        if not self.last_duplicates:
            self.show_message("No Duplicates", "No duplicates scanned yet.", QMessageBox.Icon.Information)
            return 0, 0

        if confirm:
            extra_count = sum(max(0, len(paths) - 1) for paths in self.last_duplicates.values())
            reply = QMessageBox.question(
                self,
                "Confirm Quarantine",
                f"Move {extra_count} duplicate file(s) to Sortify Quarantine Trash?\n(Files can still be restored from Quarantine.)",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return 0, 0

        from core.duplicate_finder import DuplicateFinder
        from core.safety_manager import SafetyManager

        safety = SafetyManager(config={'skip_confirmations': True})
        finder = DuplicateFinder()
        moved, errors = finder.quarantine_duplicates(
            self.last_duplicates, safety, keep_first=True, dry_run=False
        )
        self.last_duplicates = {}
        self.dup_table.setRowCount(0)
        self.quarantine_dups_btn.setEnabled(False)
        self.dup_stats_label.setText(f"Moved {moved} duplicate(s) to Quarantine ({errors} errors).")
        self.status_bar.showMessage(f"Quarantined {moved} duplicate(s)")
        return moved, errors

    def restore_last_quarantined(self):
        """Restore the most recently quarantined file back to its original path."""
        from core.safety_manager import SafetyManager

        safety = SafetyManager(config={'skip_confirmations': True})
        items = safety.list_quarantined_files()
        if not items:
            self.show_message("Quarantine Empty", "No files are currently in Quarantine.", QMessageBox.Icon.Information)
            return None
        latest = sorted(items, key=lambda x: x.get('quarantined_at', ''))[-1]
        restored = safety.restore_from_quarantine(latest['quarantine_path'])
        self.status_bar.showMessage(f"Restored {restored.name} from Quarantine")
        self.dup_stats_label.setText(f"Restored '{restored.name}' back to '{restored.parent}'.")
        return restored

    def select_files(self):
        """Open file dialog to select files"""
        # Get the last file directory from config if available
        last_dir = ''
        if hasattr(self, 'config_manager') and self.config_manager:
            last_dir = self.config_manager.get_last_directory('file')
            
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Select Files",
            last_dir,
            "All Files (*.*)"
        )
        
        if files:
            # Save the selected directory to config
            if hasattr(self, 'config_manager') and self.config_manager:
                # Use the directory of the first selected file
                file_dir = str(Path(files[0]).parent)
                self.config_manager.set_last_directory('file', file_dir)
                
            self.selected_files = files
            self.update_file_list()
            self.status_bar.showMessage(f"Selected {len(files)} files")

    def select_folder(self):
        """Open folder dialog and recursively collect non-symlink files inside it"""
        last_dir = ''
        if hasattr(self, 'config_manager') and self.config_manager:
            last_dir = self.config_manager.get_last_directory('file')

        folder = QFileDialog.getExistingDirectory(
            self,
            "Select Folder to Organize",
            last_dir
        )
        if folder:
            if hasattr(self, 'config_manager') and self.config_manager:
                self.config_manager.set_last_directory('file', folder)
            collected = self._expand_paths_to_files([folder])
            self.selected_files = collected
            self.update_file_list()
            self.status_bar.showMessage(f"Selected {len(collected)} files from {Path(folder).name}")
            
    def move_files(self):
        """Move selected files to chosen directory"""
        if not self.selected_files:
            self.show_message("Warning", "Please select files first!", QMessageBox.Icon.Warning)
            return

        # Get the last destination directory from config if available
        last_dir = ''
        if hasattr(self, 'config_manager') and self.config_manager:
            last_dir = self.config_manager.get_last_directory('destination')

        dest_dir = QFileDialog.getExistingDirectory(
            self,
            "Select Destination Directory",
            last_dir
        )
        
        if dest_dir:
            # Save the selected directory to config
            if hasattr(self, 'config_manager') and self.config_manager:
                self.config_manager.set_last_directory('destination', dest_dir)

            # Collect unique parent directories of all selected files so that
            # _validate_path allows reading them regardless of which drive they live on.
            source_dirs = list({
                str(Path(f).resolve().parent) for f in self.selected_files
            })

            # Reset file_ops so it gets rebuilt with the correct allowed_dirs
            # (needed when files come from a different source between runs)
            self.file_ops = None

            # Ensure file operations is initialized
            if not self._ensure_file_ops(dest_dir, "Organized Files", allowed_dirs=source_dirs):
                return  # Failed to initialize
            
            try:
                # Show progress and cancel button
                self.progress_bar.setVisible(True)
                self.progress_bar.setValue(0)
                self.cancel_button.setVisible(True)
                
                # Clean up previous thread if it exists
                if hasattr(self, 'processing_thread') and self.processing_thread:
                    if self.processing_thread.isRunning():
                        self.processing_thread.quit()
                        self.processing_thread.wait()
                    self.processing_thread.deleteLater()
                
                # Create a processing thread to handle file operations
                self.processing_thread = ProcessingThread(self.selected_files, self.file_ops)
                self.processing_thread.progress.connect(self.update_progress)
                self.processing_thread.finished.connect(self.on_processing_finished)
                self.processing_thread.error.connect(self.on_processing_error)
                self.processing_thread.cancelled.connect(self.on_processing_cancelled)
                self.processing_thread.start()
                
                # Update status
                self.status_bar.showMessage(f"Organizing {len(self.selected_files)} files...")
                
            except Exception as e:
                self.on_processing_error(str(e))

    def update_progress(self, value):
        """Update progress bar"""
        self.progress_bar.setValue(value)

    def on_processing_finished(self, results):
        """Handle processing completion with detailed results
        
        Args:
            results (dict): Dictionary with 'success' and 'failed' lists
        """
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.file_list.clear()
        self.selected_files = []
        self.refresh_history()
        self.refresh_sessions()
        
        # Calculate counts
        success_count = len(results.get('success', []))
        failed_count = len(results.get('failed', []))
        total_count = success_count + failed_count
        
        # Build status message
        if failed_count == 0:
            # All successful
            self.status_bar.showMessage(f"All {success_count} files organized successfully")
            self.show_message("Success", f"✅ Successfully processed {success_count} file(s)!")
        elif success_count == 0:
            # All failed
            self.status_bar.showMessage("Failed to organize files")
            error_details = "\n".join([f"• {Path(file).name}: {error}" for file, error in results['failed'][:5]])
            if failed_count > 5:
                error_details += f"\n... and {failed_count - 5} more"
            self.show_message(
                "Error", 
                f"❌ Failed to process all {failed_count} file(s):\n\n{error_details}",
                QMessageBox.Icon.Critical
            )
        else:
            # Partial success
            self.status_bar.showMessage(f"Processed {success_count}/{total_count} files successfully")
            
            # Build detailed message
            msg = f"📊 Operation Summary:\n\n"
            msg += f"✅ Successfully processed: {success_count} file(s)\n"
            msg += f"❌ Failed: {failed_count} file(s)\n\n"
            
            # Show details of failures (limit to first 5)
            if failed_count > 0:
                msg += "Failed files:\n"
                for file, error in results['failed'][:5]:
                    msg += f"• {Path(file).name}\n  Error: {error}\n"
                
                if failed_count > 5:
                    msg += f"\n... and {failed_count - 5} more failures"
            
            self.show_message("Partial Success", msg, QMessageBox.Icon.Warning)
        
        # Clean up thread
        if hasattr(self, 'processing_thread') and self.processing_thread:
            self.processing_thread.quit()
            self.processing_thread.wait()
            self.processing_thread.deleteLater()
            self.processing_thread = None

    def on_processing_error(self, error_msg):
        """Handle processing error"""
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.status_bar.showMessage("Error organizing files")
        self.show_message("Error", f"Error organizing files: {error_msg}")
        
        # Clean up thread
        if hasattr(self, 'processing_thread') and self.processing_thread:
            self.processing_thread.quit()
            self.processing_thread.wait()
            self.processing_thread.deleteLater()
            self.processing_thread = None
    
    def on_processing_cancelled(self):
        """Handle processing cancellation"""
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.status_bar.showMessage("Operation cancelled by user")
        self.show_message("Cancelled", "File operation was cancelled", QMessageBox.Icon.Information)
        
        # Clean up thread
        if hasattr(self, 'processing_thread') and self.processing_thread:
            self.processing_thread.quit()
            self.processing_thread.wait()
            self.processing_thread.deleteLater()
            self.processing_thread = None
    
    def _cancel_operation(self):
        """Cancel the current file operation"""
        if hasattr(self, 'processing_thread') and self.processing_thread:
            self.processing_thread.cancel()
            logging.info("User requested operation cancellation")

    def undo_last_action(self):
        """Undo the last file operation"""
        success, message = self.history_manager.undo_last_operation()
        if success:
            self.refresh_history()
            self.refresh_sessions()
            self.status_bar.showMessage("Last action undone")
            self.show_message("Success", message)
        else:
            self.status_bar.showMessage("Could not undo last action")
            self.show_message("Warning", message, QMessageBox.Icon.Warning)

    def redo_last_action(self, silent=False):
        """Redo the most recently undone file operation."""
        success, message = self.history_manager.redo_last_operation()
        if success:
            self.refresh_history()
            self.refresh_sessions()
            self.status_bar.showMessage("Last undone action redone")
            if not silent:
                self.show_message("Success", message)
        else:
            self.status_bar.showMessage("Could not redo action")
            if not silent:
                self.show_message("Warning", message, QMessageBox.Icon.Warning)
        return success, message

    def _refresh_pending_recovery_notice(self):
        """Check crash-recovery intent journal without blocking startup."""
        try:
            pending = self.history_manager.get_pending_intents()
            if hasattr(self, 'recover_pending_button'):
                if pending:
                    self.recover_pending_button.setText(f"Recover Interrupted ({len(pending)})")
                    self.recover_pending_button.setVisible(True)
                    self.status_bar.showMessage(
                        f"{len(pending)} interrupted operation(s) detected in History — click Recover Interrupted to reconcile."
                    )
                else:
                    self.recover_pending_button.setVisible(False)
        except Exception as e:
            logger.debug(f"Could not check pending intents: {e}")

    def recover_interrupted_operations(self, silent=False):
        """Reconcile any leftover 'pending' intent journal rows after an unexpected shutdown."""
        summary = self.history_manager.recover_pending_intents()
        committed = len(summary.get('committed', []))
        aborted = len(summary.get('aborted', []))
        unresolved = len(summary.get('unresolved', []))
        self.refresh_history()
        self.refresh_sessions()
        self._refresh_pending_recovery_notice()
        msg = f"Recovery complete: {committed} committed, {aborted} aborted, {unresolved} needing review."
        self.status_bar.showMessage(msg)
        if not silent:
            self.show_message("Crash Recovery", msg)
        return summary

    def undo_selected_action(self):
        """Undo the selected action from history using stored operation ID."""
        selected_items = self.history_list.selectedItems()
        if not selected_items:
            self.show_message("Warning", "Please select an action to undo", QMessageBox.Icon.Warning)
            return

        operation_id = selected_items[0].data(Qt.ItemDataRole.UserRole)
        if operation_id is None:
            self.show_message("Warning", "Please select a valid action to undo", QMessageBox.Icon.Warning)
            return

        success, message = self.history_manager.undo_operation_by_id(operation_id)
        if success:
            self.refresh_history()
            self.refresh_sessions()
            self.status_bar.showMessage("Selected action undone")
            self.show_message("Success", message)
        else:
            self.status_bar.showMessage("Could not undo selected action")
            self.show_message("Warning", message, QMessageBox.Icon.Warning)

    def clear_history(self):
        """Clear operation history"""
        confirm = QMessageBox.question(
            self,
            "Confirm Clear History",
            "Are you sure you want to clear all history? This cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        
        if confirm == QMessageBox.StandardButton.Yes:
            try:
                if self.history_manager.clear_all_history():
                    self.refresh_history()
                    self.refresh_sessions()
                    self.status_bar.showMessage("History cleared")
                    self.show_message("Success", "History has been cleared successfully")
                else:
                    raise Exception("Failed to clear history table")
            except Exception as e:
                self.status_bar.showMessage("Error clearing history")
                self.show_message("Error", f"Could not clear history: {str(e)}")

    def refresh_history(self):
        """Refresh the history list with UserRole operation IDs."""
        self.history_list.clear()
        search_term = self.history_search_input.text().strip() if hasattr(self, 'history_search_input') else ''
        history_items = self.history_manager.get_operations_with_id(
            limit=200,
            search_term=search_term or None,
        )

        if not history_items:
            placeholder = QListWidgetItem("No history items found. Perform file operations to see them here.")
            placeholder.setData(Qt.ItemDataRole.UserRole, None)
            self.history_list.addItem(placeholder)
        else:
            for item in history_items:
                timestamp = item.get('timestamp', '')
                if timestamp:
                    try:
                        dt = datetime.strptime(timestamp, '%Y-%m-%d %H:%M:%S')
                        formatted_time = dt.strftime('%Y-%m-%d %H:%M')
                    except Exception:
                        formatted_time = timestamp
                else:
                    formatted_time = ''

                list_item = QListWidgetItem(
                    f"{item['file_name']} → {Path(item['target']).name} ({formatted_time})"
                )
                list_item.setData(Qt.ItemDataRole.UserRole, item['id'])
                self.history_list.addItem(list_item)

    def _on_search_text_changed(self, text):
        """Restore full list cleanly when search input is cleared, or filter live."""
        if not text.strip():
            self.update_file_list()
            if self.selected_files:
                self.status_bar.showMessage(f"Showing all {len(self.selected_files)} selected files")
        else:
            self._apply_search_filter(text.strip())

    def _apply_search_filter(self, search_term: str):
        needle = search_term.lower()
        matches = [
            f for f in self.selected_files
            if needle in Path(f).name.lower() or needle in str(f).lower()
        ]
        self._render_file_list_items(matches)
        self.status_bar.showMessage(f"Showing {len(matches)} of {len(self.selected_files)} matching files")
        return matches

    def _render_file_list_items(self, paths, max_display: int = 2000):
        """Batch-render file list items safely with a cap for large selections."""
        self.file_list.setUpdatesEnabled(False)
        try:
            self.file_list.clear()
            displayed = [Path(f).name for f in paths[:max_display]]
            if displayed:
                self.file_list.addItems(displayed)
            remaining = len(paths) - len(displayed)
            if remaining > 0:
                summary = QListWidgetItem(
                    f"... and {remaining} more files ({len(paths)} total selected)"
                )
                summary.setFlags(Qt.ItemFlag.NoItemFlags)
                self.file_list.addItem(summary)
        finally:
            self.file_list.setUpdatesEnabled(True)

    def search_files(self):
        """Filter the selected file list by filename or path substring."""
        search_term = self.search_input.text().strip()
        if not search_term:
            self.update_file_list()
            self.status_bar.showMessage("Search cleared")
            return
        matches = self._apply_search_filter(search_term)
        if not matches:
            self.status_bar.showMessage(f"No files matching '{search_term}'")

    def _get_files_for_organize(self):
        """Return selected files filtered by search query and organize_combo category."""
        files = list(self.selected_files)
        search_term = self.search_input.text().strip().lower() if hasattr(self, 'search_input') else ''
        if search_term:
            files = [f for f in files if search_term in Path(f).name.lower() or search_term in str(f).lower()]

        selected_cat = self.organize_combo.currentText() if hasattr(self, 'organize_combo') else 'All Categories'
        if not selected_cat or selected_cat == 'All Categories':
            return files

        cat_exts = {e.lower() for e in self.flat_categories.get(selected_cat, []) if e and e != '*'}
        cat_lower = selected_cat.lower()
        filtered = []
        for f in files:
            p = Path(f)
            if p.suffix.lower() in cat_exts:
                filtered.append(f)
                continue
            try:
                detected = self.categorizer.categorize_file(p).lower()
                if detected == cat_lower or detected.split('/')[-1] == cat_lower.split('/')[-1]:
                    filtered.append(f)
            except Exception:
                pass
        return filtered

    def organize_files(self):
        """Organize selected files by category"""
        if not self.selected_files:
            self.show_message("Warning", "Please select files first!", QMessageBox.Icon.Warning)
            return

        files_to_organize = self._get_files_for_organize()
        if not files_to_organize:
            selected_cat = self.organize_combo.currentText() if hasattr(self, 'organize_combo') else 'All Categories'
            self.show_message("Info", f"No selected files match filter '{selected_cat}'.", QMessageBox.Icon.Information)
            return
        
        # Check if preview mode is enabled
        preview_mode = self.preview_checkbox.isChecked()
        
        # Get the last destination directory from config if available
        last_dir = ''
        if hasattr(self, 'config_manager') and self.config_manager:
            last_dir = self.config_manager.get_last_directory('destination')
        
        dest_dir = QFileDialog.getExistingDirectory(
            self,
            "Select Destination Directory for Organized Files",
            last_dir
        )
        
        if not dest_dir:
            return
        
        try:
            # Save the selected directory to config
            if hasattr(self, 'config_manager') and self.config_manager:
                self.config_manager.set_last_directory('destination', dest_dir)
            
            # Show progress
            self.progress_bar.setVisible(True)
            self.progress_bar.setValue(0)
            
            # Collect unique parent directories of all matching files
            source_dirs = list({
                str(Path(f).resolve().parent) for f in files_to_organize
            })

            if preview_mode:
                # DRY-RUN MODE: Create FileOperations in dry-run mode
                self.preview_file_ops = FileOperations(
                    base_path=dest_dir,
                    folder_name="Organized Files",
                    dry_run=True,
                    allowed_dirs=source_dirs,
                    config_manager=self.config_manager,
                    categorizer=self.categorizer,
                )
                
                if not self.preview_file_ops:
                    self.progress_bar.setVisible(False)
                    self.show_message("Error", "Failed to initialize file operations", QMessageBox.Icon.Critical)
                    return
                
                if hasattr(self, 'processing_thread') and self.processing_thread:
                    if self.processing_thread.isRunning():
                        self.processing_thread.quit()
                        self.processing_thread.wait()
                    self.processing_thread.deleteLater()
                
                self.processing_thread = ProcessingThread(files_to_organize, self.preview_file_ops)
                self.processing_thread.progress.connect(self.update_progress)
                self.processing_thread.finished.connect(
                    lambda results, _d=dest_dir, _s=source_dirs, _f=files_to_organize: self._on_preview_finished(_d, _s, _f)
                )
                self.processing_thread.error.connect(self.on_processing_error)
                self.processing_thread.start()
                
                self.status_bar.showMessage(f"Generating preview for {len(files_to_organize)} files...")
                
            else:
                # NORMAL MODE: Execute immediately using background thread
                self._execute_organization(dest_dir, source_dirs, files_to_organize)
                
        except Exception as e:
            self.progress_bar.setVisible(False)
            self.show_message("Error", f"Error organizing files: {str(e)}", QMessageBox.Icon.Critical)
            logging.error(f"Error in organize_files: {e}")
    
    def _on_preview_finished(self, dest_dir, source_dirs=None, files_to_organize=None):
        """Handle preview processing completion - show interactive preview dialog"""
        try:
            self.progress_bar.setVisible(False)
            
            if hasattr(self, 'preview_file_ops') and self.preview_file_ops.dry_run_manager and self.preview_file_ops.dry_run_manager.has_operations():
                known_cats = sorted(self.flat_categories.keys()) if hasattr(self, 'flat_categories') else []
                dialog = PreviewDialog(self.preview_file_ops.dry_run_manager, self, categories=known_cats)
                result = dialog.exec()
                
                if result == QDialog.DialogCode.Accepted:
                    selected_files, overrides, corrections = dialog.get_selected_plan()
                    if corrections and hasattr(self, 'categorizer') and self.categorizer:
                        self.categorizer.record_user_feedback(corrections)
                    if selected_files:
                        self._execute_organization(
                            dest_dir,
                            source_dirs,
                            selected_files,
                            category_overrides=overrides,
                        )
                    else:
                        self.status_bar.showMessage("No files selected in preview")
                else:
                    self.status_bar.showMessage("Preview cancelled")
            else:
                self.show_message("Info", "No files to organize.", QMessageBox.Icon.Information)
                self.status_bar.showMessage("No files to organize")
        except Exception as e:
            self.show_message("Error", f"Error showing preview: {str(e)}", QMessageBox.Icon.Critical)
            logging.error(f"Error in _on_preview_finished: {e}")
    
    def _execute_organization(self, dest_dir, source_dirs=None, files_to_organize=None, category_overrides=None):
        """Execute the actual file organization (extracted for reuse)"""
        try:
            target_files = list(files_to_organize) if files_to_organize is not None else list(self.selected_files)
            if not target_files:
                self.status_bar.showMessage("No files to organize")
                return

            self.file_ops = None
            if not self._ensure_file_ops(dest_dir, "Organized Files", allowed_dirs=source_dirs):
                return
            
            # Show progress and cancel button
            self.progress_bar.setVisible(True)
            self.progress_bar.setValue(0)
            self.cancel_button.setVisible(True)
            
            if hasattr(self, 'processing_thread') and self.processing_thread:
                if self.processing_thread.isRunning():
                    self.processing_thread.quit()
                    self.processing_thread.wait()
                self.processing_thread.deleteLater()
            
            self.processing_thread = ProcessingThread(
                target_files,
                self.file_ops,
                category_overrides=category_overrides,
            )
            self.processing_thread.progress.connect(self.update_progress)
            self.processing_thread.finished.connect(self.on_processing_finished)
            self.processing_thread.error.connect(self.on_processing_error)
            self.processing_thread.cancelled.connect(self.on_processing_cancelled)
            self.processing_thread.start()
            
            self.status_bar.showMessage(f"Organizing {len(target_files)} files...")
            
        except Exception as e:
            self.on_processing_error(str(e))

    def show_message(self, title, message, icon=QMessageBox.Icon.Information):
        """Show a message box"""
        msg_box = QMessageBox(self)
        msg_box.setWindowTitle(title)
        msg_box.setText(message)
        msg_box.setIcon(icon)
        msg_box.exec()  # In PyQt6, exec() is the correct method name for QMessageBox

    def open_settings(self):
        """Open the settings window"""
        try:
            settings = SettingsWindow(
                self.file_ops,
                self.history_manager,
                self,
                config_manager=getattr(self, 'config_manager', None)
            )
            settings.set_categorizer(self.categorizer)
            settings.set_watcher(self.watcher)
            settings.set_scheduler(self.scheduler)
            settings.set_ai_classifier(self.ai_classifier)
            settings.set_image_analyzer(self.image_analyzer)
            settings.set_command_parser(self.command_parser)
            settings.settings_applied.connect(self._on_settings_applied)

            settings.show()

        except Exception as e:
            logging.error(f"Error opening settings: {e}")
            self.show_message("Settings Error", f"Error opening settings: {str(e)}", QMessageBox.Icon.Critical)

    def _on_settings_applied(self, state):
        """Sync runtime services and toolbar state after SettingsWindow saves or toggles watcher."""
        if state.get('file_ops') is not None:
            self.file_ops = state['file_ops']
        if 'watcher' in state:
            self.watcher = state['watcher']
        if state.get('scheduler') is not None:
            self.scheduler = state['scheduler']
        if state.get('ai_classifier') is not None:
            self.ai_classifier = state['ai_classifier']
            self.categorizer.set_ai_classifier(self.ai_classifier)
        if hasattr(self, 'config_manager') and self.config_manager is not None:
            self.categorizer.set_config_manager(self.config_manager)

        if self.watcher and self.watcher.is_running():
            watch_name = Path(self.watcher.watch_path).name
            self.auto_sort_action.blockSignals(True)
            try:
                self.auto_sort_action.setChecked(True)
            finally:
                self.auto_sort_action.blockSignals(False)
            self.auto_sort_action.setText(f"Auto-Sort: On ({watch_name})")
            self.status_bar.showMessage(f"Watching folder: {self.watcher.watch_path}")
        else:
            self.auto_sort_action.blockSignals(True)
            try:
                self.auto_sort_action.setChecked(False)
            finally:
                self.auto_sort_action.blockSignals(False)
            self.auto_sort_action.setText("Auto-Sort: Off")

    def toggle_auto_sort(self, checked):
        """Toggle auto-sort functionality"""
        if checked:
            # Auto-sort is being turned on
            if not self.watcher or not self.watcher.is_running():
                # Ask for folder to watch
                folder = QFileDialog.getExistingDirectory(
                    self,
                    "Select Folder to Watch",
                    ""
                )
                
                if folder:
                    try:
                        # Initialize file operations if needed
                        if self.file_ops is None:
                            dest_dir = QFileDialog.getExistingDirectory(
                                self,
                                "Select Destination Directory for Sorted Files",
                                ""
                            )
                            if not dest_dir:
                                self.auto_sort_action.setChecked(False)
                                return
                                
                            # Use _ensure_file_ops to properly initialize file_ops and scheduler
                            if not self._ensure_file_ops(dest_dir, "Organized Files", allowed_dirs=[folder]):
                                self.auto_sort_action.setChecked(False)
                                return

                        recursive = self.config_manager.get('recursive_watch', True) if self.config_manager else True
                        delay_sort = self.config_manager.get('delay_sort', True) if self.config_manager else True

                        # Create and start watcher using MainWindow's shared categorizer
                        from core.watcher import FolderWatcher
                        self.watcher = FolderWatcher(
                            folder,
                            self.file_ops,
                            self.categorizer,
                            recursive=recursive,
                            delay_sort=delay_sort,
                        )
                        self.watcher.start()

                        if self.config_manager:
                            self.config_manager.set('watch_folder', folder)
                            self.config_manager.set('auto_sort_enabled', True)
                        
                        self.auto_sort_action.setText(f"Auto-Sort: On ({Path(folder).name})")
                        self.status_bar.showMessage(f"Watching folder: {folder}")
                    except Exception as e:
                        self.show_message("Error", f"Error starting auto-sort: {str(e)}")
                        self.auto_sort_action.setChecked(False)
                else:
                    self.auto_sort_action.setChecked(False)
            else:
                # Watcher already exists, check if it's already running
                if not self.watcher.is_running():
                    self.watcher.start()
                self.auto_sort_action.setText(f"Auto-Sort: On ({Path(self.watcher.watch_path).name})")
                self.status_bar.showMessage(f"Watching folder: {self.watcher.watch_path}")
        else:
            # Stop auto-sort watcher
            if self.watcher and self.watcher.is_running():
                self.watcher.stop()
            if self.config_manager:
                self.config_manager.set('auto_sort_enabled', False)
            self.auto_sort_action.setText("Auto-Sort: Off")
            self.status_bar.showMessage("Auto-sort disabled")

    def execute_command(self):
        """Parse and execute a natural language command asynchronously."""
        command = self.command_input.text().strip()
        if not command:
            self.show_message("Warning", "Please enter a command", QMessageBox.Icon.Warning)
            return

        if not self.command_parser:
            self.command_output.addItem("⚠️ Command parser not available")
            self.command_output.addItem("   The AI models may still be loading. Please wait a moment and try again.")
            self.status_bar.showMessage("Command parser not initialized")
            return

        if getattr(self, '_cmd_thread', None) and self._cmd_thread.isRunning():
            self.status_bar.showMessage("A command is already running...")
            return

        self.command_output.addItem(f"⏳ Processing: {command}")
        self.status_bar.showMessage("Parsing command...")
        self.command_input.setEnabled(False)

        self._pending_command = command
        self._cmd_thread = CommandParseThread(self.command_parser, command)
        self._cmd_thread.finished.connect(self._on_command_parsed)
        self._cmd_thread.error.connect(self._on_command_worker_error)
        self._cmd_thread.start()

    def _cleanup_command_thread(self):
        if getattr(self, '_cmd_thread', None):
            self._cmd_thread.quit()
            self._cmd_thread.wait(5000)
            self._cmd_thread.deleteLater()
            self._cmd_thread = None

    def _on_command_parsed(self, parsed_command):
        """Continue command execution on the GUI thread after async parsing."""
        self._cleanup_command_thread()
        try:
            if parsed_command.get('action') == 'unknown':
                error_msg = parsed_command.get('error', 'Could not understand command')
                self.command_output.addItem(f"❌ {error_msg}")
                self.command_output.addItem("   Try rephrasing or use one of the example commands below.")
                self.status_bar.showMessage("Could not parse command")
                self.command_input.setEnabled(True)
                return

            action = parsed_command.get('action', 'unknown')
            self.command_output.addItem(f"📝 Parsed as: {action} command")

            if self.file_ops is None:
                self.command_output.addItem("🗂️ No base directory set. Please select one...")
                last_dir = ''
                if hasattr(self, 'config_manager') and self.config_manager:
                    last_dir = self.config_manager.get_last_directory('destination')

                dest_dir = QFileDialog.getExistingDirectory(
                    self,
                    "Select Base Directory for File Operations",
                    last_dir
                )
                if not dest_dir:
                    self.command_output.addItem("❌ Operation cancelled - no directory selected")
                    self.command_input.setEnabled(True)
                    return

                if hasattr(self, 'config_manager') and self.config_manager:
                    self.config_manager.set_last_directory('destination', dest_dir)

                if not self._ensure_file_ops(dest_dir, "Organized Files"):
                    self.command_output.addItem("❌ Failed to initialize file operations")
                    self.command_input.setEnabled(True)
                    return

                self.command_output.addItem(f"✅ Base directory: {dest_dir}")

            self.status_bar.showMessage("Executing command...")
            self._cmd_thread = CommandExecuteThread(self.command_parser, parsed_command, self.file_ops)
            self._cmd_thread.finished.connect(self._on_command_executed)
            self._cmd_thread.error.connect(self._on_command_worker_error)
            self._cmd_thread.start()
        except Exception as e:
            self._on_command_worker_error(str(e))

    def _on_command_executed(self, success, message):
        """Handle completion of background command execution."""
        self._cleanup_command_thread()
        self.command_input.setEnabled(True)
        if success:
            self.command_output.addItem(f"✅ {message}")
            self.status_bar.showMessage("Command executed successfully")
            self.command_input.clear()
            self.refresh_history()
            self.refresh_sessions()
        else:
            self.command_output.addItem(f"❌ {message}")
            self.status_bar.showMessage("Command execution failed")

    def _on_command_worker_error(self, error_msg):
        """Handle worker errors during command parsing or execution."""
        self._cleanup_command_thread()
        self.command_input.setEnabled(True)
        self.command_output.addItem(f"❌ Error: {error_msg}")
        self.command_output.addItem("   Please try again or report this issue.")
        self.status_bar.showMessage("Error executing command")
        logging.error(f"Error executing command '{getattr(self, '_pending_command', '')}': {error_msg}")


    def use_example_command(self, item):
        """Use an example command"""
        self.command_input.setText(item.text())

    def dragEnterEvent(self, event: QDragEnterEvent):
        """Handle drag enter events for drag & drop"""
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            
    def _expand_paths_to_files(self, paths, max_files: int = 50000):
        """Expand dropped/selected files and directories into unique non-symlink file paths."""
        from core.file_utils import iter_files_scandir

        collected = []
        seen = set()

        for raw in paths:
            if not raw or len(collected) >= max_files:
                continue
            p = Path(raw)
            try:
                if p.is_symlink() or not p.exists():
                    continue
                if p.is_file():
                    norm = os.path.normcase(os.path.abspath(p))
                    if norm not in seen:
                        seen.add(norm)
                        collected.append(str(p))
                elif p.is_dir():
                    for f in iter_files_scandir(p, recursive=True, max_files=max_files - len(collected)):
                        norm = os.path.normcase(os.path.abspath(f))
                        if norm not in seen:
                            seen.add(norm)
                            collected.append(str(f))
            except OSError:
                continue
        return collected

    def dropEvent(self, event: QDropEvent):
        """Handle drop events for drag & drop, expanding directories recursively"""
        local_paths = [
            url.toLocalFile() for url in event.mimeData().urls()
            if url.isLocalFile() and url.toLocalFile()
        ]
        files = self._expand_paths_to_files(local_paths)
        if files:
            self.selected_files = files
            self.update_file_list()
            logging.info(f"Added {len(files)} files via drag and drop")
            self.status_bar.showMessage(f"Added {len(files)} files via drag and drop")
            event.acceptProposedAction()
        else:
            event.ignore()

    def update_file_list(self):
        """Update the file list with selected files"""
        self._render_file_list_items(self.selected_files)
        logging.info(f"Updated file list with {len(self.selected_files)} files")

    def undo_last_session(self):
        """Undo the last complete operation session"""
        sessions = self.history_manager.get_sessions(limit=1)
        
        if not sessions:
            self.show_message("Info", "No sessions found to undo", QMessageBox.Icon.Information)
            return
        
        last_session = sessions[0]
        session_id = last_session['session_id']
        op_count = last_session['operation_count']
        
        # Confirm with user
        confirm = QMessageBox.question(
            self,
            "Confirm Undo Session",
            f"Are you sure you want to undo the last session?\n\n"
            f"Session: {session_id}\n"
            f"Operations: {op_count}\n\n"
            f"This will reverse all operations from this session.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        
        if confirm == QMessageBox.StandardButton.Yes:
            success, message = self.history_manager.undo_session(session_id)
            if success:
                self.refresh_history()
                self.refresh_sessions()
                self.status_bar.showMessage(f"Session {session_id} undone")
                self.show_message("Success", message)
            else:
                self.status_bar.showMessage("Failed to undo session")
                self.show_message("Warning", message, QMessageBox.Icon.Warning)
    
    def refresh_sessions(self):
        """Refresh the sessions list with UserRole session IDs."""
        self.sessions_list.clear()
        sessions = self.history_manager.get_sessions()

        if not sessions:
            placeholder = QListWidgetItem("No sessions found. Sessions track groups of file operations.")
            placeholder.setData(Qt.ItemDataRole.UserRole, None)
            self.sessions_list.addItem(placeholder)
        else:
            for session in sessions:
                session_id = session['session_id']
                op_count = session['operation_count']
                start_time = session['start_time']
                successful = session.get('successful_ops', 0)
                undone = session.get('undone_ops', 0)

                display_text = f"{session_id} | {op_count} ops ({successful} success, {undone} undone) | {start_time}"
                list_item = QListWidgetItem(display_text)
                list_item.setData(Qt.ItemDataRole.UserRole, {'session_id': session_id, 'op_count': op_count})
                self.sessions_list.addItem(list_item)

    def view_session_details(self):
        """View detailed information about selected session in a scrollable dialog."""
        selected_items = self.sessions_list.selectedItems()
        if not selected_items:
            self.show_message("Warning", "Please select a session to view", QMessageBox.Icon.Warning)
            return

        payload = selected_items[0].data(Qt.ItemDataRole.UserRole)
        if not payload or not isinstance(payload, dict) or not payload.get('session_id'):
            self.show_message("Warning", "Please select a valid session to view", QMessageBox.Icon.Warning)
            return

        session_id = payload['session_id']
        operations = self.history_manager.get_session_operations(session_id)

        if not operations:
            self.show_message("Info", "No operations found in this session", QMessageBox.Icon.Information)
            return

        dialog = SessionDetailsDialog(session_id, operations, self)
        dialog.exec()

    def undo_selected_session(self):
        """Undo the selected session"""
        selected_items = self.sessions_list.selectedItems()
        if not selected_items:
            self.show_message("Warning", "Please select a session to undo", QMessageBox.Icon.Warning)
            return

        payload = selected_items[0].data(Qt.ItemDataRole.UserRole)
        if not payload or not isinstance(payload, dict) or not payload.get('session_id'):
            self.show_message("Warning", "Please select a valid session to undo", QMessageBox.Icon.Warning)
            return

        session_id = payload['session_id']
        op_count = payload.get('op_count', 0)

        confirm = QMessageBox.question(
            self,
            "Confirm Undo Session",
            f"Are you sure you want to undo this session?\n\n"
            f"Session: {session_id}\n"
            f"Operations: {op_count}\n\n"
            f"This will reverse all operations from this session.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )

        if confirm == QMessageBox.StandardButton.Yes:
            success, message = self.history_manager.undo_session(session_id)
            if success:
                self.refresh_history()
                self.refresh_sessions()
                self.status_bar.showMessage(f"Session {session_id} undone")
                self.show_message("Success", message)
            else:
                self.status_bar.showMessage("Failed to undo session")
                self.show_message("Warning", message, QMessageBox.Icon.Warning)