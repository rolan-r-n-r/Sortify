from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
                           QTabWidget, QLineEdit, QFileDialog, QCheckBox, QComboBox,
                           QSpinBox, QTimeEdit, QListWidget, QMessageBox, QGroupBox, QProgressDialog,
                           QFormLayout, QSpacerItem, QSizePolicy)
from PyQt6.QtCore import Qt, QTime, QThread, pyqtSignal, QTimer
from pathlib import Path
import logging

# Import required modules for settings functionality
from core.file_operations import FileOperations
from core.watcher import FolderWatcher, MultiFolderWatcher
from core.scheduler import SortScheduler
from core.categorization import FileCategorizationAI
from core.image_analyzer import ImageAnalyzer
from core.command_parser import CommandParser

class SettingsWindow(QWidget):
    """Settings window for configuring Sortify features"""
    settings_applied = pyqtSignal(dict)

    def __init__(self, file_ops, history_manager, parent=None, config_manager=None):
        super().__init__(parent)
        self.file_ops = file_ops
        self.history_manager = history_manager
        self.config_manager = config_manager
        self.watcher = None
        self.scheduler = None
        self.ai_classifier = None
        self.image_analyzer = None
        self.command_parser = None
        self.categorizer = None
        self.scheduled_jobs = []
        self.custom_rules = []
        self.watch_profiles = []
        
        self.setup_ui()
        self.load_settings()
        
    def setup_ui(self):
        """Set up the settings UI"""
        self.setWindowTitle("Sortify Settings")
        self.setMinimumSize(700, 540)

        # Apply a lightweight modern style
        self.setMinimumSize(700, 540)

        # Ensure stylesheet backgrounds are applied (prevents transparency)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        
        main_layout = QVBoxLayout(self)
        
        # Create tabs
        self.tabs = QTabWidget()
        self.auto_sort_tab = QWidget()
        self.schedule_tab = QWidget()
        self.ai_tab = QWidget()
        self.rules_tab = QWidget()
        
        self.tabs.addTab(self.auto_sort_tab, "Auto Sort")
        self.tabs.addTab(self.schedule_tab, "Scheduled Sorting")
        self.tabs.addTab(self.ai_tab, "AI Categorization")
        self.tabs.addTab(self.rules_tab, "Custom Rules")
        
        # Set up each tab
        self.setup_auto_sort_tab()
        self.setup_schedule_tab()
        self.setup_ai_tab()
        self.setup_rules_tab()
        
        # Add tabs to main layout
        main_layout.addWidget(self.tabs)
        
        # Footer buttons
        footer = QHBoxLayout()
        footer.addItem(QSpacerItem(20, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum))
        save_button = QPushButton("Save Settings")
        save_button.setObjectName("primaryButton")
        save_button.clicked.connect(self.save_settings)
        cancel_button = QPushButton("Cancel")
        cancel_button.clicked.connect(self.close)
        footer.addWidget(cancel_button)
        footer.addWidget(save_button)
        main_layout.addLayout(footer)

        # Apply styles after all widgets are created
        self.apply_styles()
        
    def setup_auto_sort_tab(self):
        """Set up the auto sort tab"""
        layout = QVBoxLayout(self.auto_sort_tab)
        
        # Enable auto sort
        self.auto_sort_enabled = QCheckBox("Enable Real-time Auto Sort")
        layout.addWidget(self.auto_sort_enabled)
        
        # Watch folder selection
        folder_group = QGroupBox("Watched Folder")
        folder_layout = QHBoxLayout(folder_group)
        
        self.watch_folder_path = QLineEdit()
        self.watch_folder_path.setPlaceholderText("Select folder to watch...")
        self.watch_folder_path.setReadOnly(True)
        
        self.browse_watch_folder = QPushButton("Browse...")
        self.browse_watch_folder.clicked.connect(self.select_watch_folder)
        
        folder_layout.addWidget(self.watch_folder_path)
        folder_layout.addWidget(self.browse_watch_folder)
        
        layout.addWidget(folder_group)
        
        # Options
        options_group = QGroupBox("Options")
        options_layout = QVBoxLayout(options_group)
        
        self.recursive_watch = QCheckBox("Watch subfolders recursively")
        self.recursive_watch.setChecked(True)
        
        self.delay_sort = QCheckBox("Delay sorting (wait for file to be fully written)")
        self.delay_sort.setChecked(True)
        
        options_layout.addWidget(self.recursive_watch)
        options_layout.addWidget(self.delay_sort)

        tmpl_row = QHBoxLayout()
        tmpl_row.addWidget(QLabel("Destination Template:"))
        self.dest_template_input = QLineEdit()
        self.dest_template_input.setPlaceholderText("{Category} or {Category}/{Year}/{Month}")
        tmpl_row.addWidget(self.dest_template_input, 1)
        options_layout.addLayout(tmpl_row)

        layout.addWidget(options_group)

        # Multi-folder Watch Profiles
        profiles_group = QGroupBox("Additional Watch Profiles")
        profiles_layout = QVBoxLayout(profiles_group)
        self.watch_profiles_list = QListWidget()
        self.watch_profiles_list.setMaximumHeight(90)
        prof_btns = QHBoxLayout()
        self.add_watch_profile_btn = QPushButton("Add Watch Profile")
        self.remove_watch_profile_btn = QPushButton("Remove Profile")
        self.add_watch_profile_btn.clicked.connect(lambda: self.add_watch_profile())
        self.remove_watch_profile_btn.clicked.connect(self.remove_watch_profile)
        prof_btns.addWidget(self.add_watch_profile_btn)
        prof_btns.addWidget(self.remove_watch_profile_btn)
        profiles_layout.addWidget(self.watch_profiles_list)
        profiles_layout.addLayout(prof_btns)
        layout.addWidget(profiles_group)
        
        # Status
        status_group = QGroupBox("Status")
        status_layout = QVBoxLayout(status_group)
        
        self.watcher_status = QLabel("Watcher is not running")
        self.start_stop_watcher = QPushButton("Start Watcher")
        self.start_stop_watcher.clicked.connect(self.toggle_watcher)
        
        status_layout.addWidget(self.watcher_status)
        status_layout.addWidget(self.start_stop_watcher)
        
        layout.addWidget(status_group)
        layout.addStretch()
        
    def setup_schedule_tab(self):
        """Set up the schedule tab"""
        layout = QVBoxLayout(self.schedule_tab)
        
        # Enable scheduling
        self.schedule_enabled = QCheckBox("Enable Scheduled Sorting")
        layout.addWidget(self.schedule_enabled)
        
        # Folder selection
        folder_group = QGroupBox("Folder to Sort")
        folder_layout = QHBoxLayout(folder_group)
        
        self.schedule_folder_path = QLineEdit()
        self.schedule_folder_path.setPlaceholderText("Select folder to sort...")
        self.schedule_folder_path.setReadOnly(True)
        
        self.browse_schedule_folder = QPushButton("Browse...")
        self.browse_schedule_folder.clicked.connect(self.select_schedule_folder)
        
        folder_layout.addWidget(self.schedule_folder_path)
        folder_layout.addWidget(self.browse_schedule_folder)
        
        layout.addWidget(folder_group)
        
        # Schedule settings
        schedule_group = QGroupBox("Schedule Settings")
        schedule_layout = QVBoxLayout(schedule_group)
        
        # Schedule type
        type_layout = QHBoxLayout()
        type_layout.addWidget(QLabel("Schedule Type:"))
        self.schedule_type = QComboBox()
        self.schedule_type.addItems(["Daily", "Weekly", "Monthly"])
        type_layout.addWidget(self.schedule_type)
        
        # Time settings
        time_layout = QHBoxLayout()
        time_layout.addWidget(QLabel("Time:"))
        self.schedule_time = QTimeEdit()
        self.schedule_time.setTime(QTime(0, 0))
        self.schedule_time.setDisplayFormat("HH:mm")
        time_layout.addWidget(self.schedule_time)
        
        # Day settings (for weekly/monthly)
        day_layout = QHBoxLayout()
        day_layout.addWidget(QLabel("Day:"))
        self.schedule_day = QComboBox()
        self.schedule_day.addItems(["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"])
        day_layout.addWidget(self.schedule_day)
        
        schedule_layout.addLayout(type_layout)
        schedule_layout.addLayout(time_layout)
        schedule_layout.addLayout(day_layout)
        
        layout.addWidget(schedule_group)
        
        # Scheduled jobs
        jobs_group = QGroupBox("Scheduled Jobs")
        jobs_layout = QVBoxLayout(jobs_group)
        
        self.jobs_list = QListWidget()
        self.add_job_button = QPushButton("Add Job")
        self.remove_job_button = QPushButton("Remove Job")
        
        jobs_layout.addWidget(self.jobs_list)
        
        job_buttons_layout = QHBoxLayout()
        job_buttons_layout.addWidget(self.add_job_button)
        job_buttons_layout.addWidget(self.remove_job_button)
        jobs_layout.addLayout(job_buttons_layout)
        
        # Connect signals
        self.add_job_button.clicked.connect(self.add_scheduled_job)
        self.remove_job_button.clicked.connect(self.remove_scheduled_job)
        
        layout.addWidget(jobs_group)
        
    def setup_ai_tab(self):
        """Set up the AI categorization tab"""
        layout = QVBoxLayout(self.ai_tab)

        header = QLabel("AI Categorization")
        header.setObjectName("sectionHeader")
        layout.addWidget(header)
        
        # Enable AI categorization
        self.ai_enabled = QCheckBox("Enable AI-Based Categorization")
        self.ai_enabled.setToolTip("Use the trained model to improve file categorization beyond simple rules")
        layout.addWidget(self.ai_enabled)
        
        # Model settings
        model_group = QGroupBox("AI Model")
        model_layout = QVBoxLayout(model_group)
        
        # Model path
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        
        model_path_layout = QHBoxLayout()
        self.model_path = QLineEdit()
        self.model_path.setPlaceholderText("Path to trained model (ai_model.json)")
        self.model_path.setReadOnly(True)
        self.model_path.setToolTip("Location where the trained model is saved")
        
        self.browse_model = QPushButton("Browse…")
        self.browse_model.clicked.connect(self.select_model_path)
        
        model_path_layout.addWidget(self.model_path)
        model_path_layout.addWidget(self.browse_model)
        form.addRow("Model file:", model_path_layout)
        
        # Model status
        self.model_status_label = QLabel("No model loaded")
        self.model_status_label.setObjectName("statusLabel")
        form.addRow("Status:", self.model_status_label)
        
        # Training
        training_layout = QHBoxLayout()
        self.train_model_button = QPushButton("Train New Model")
        self.train_model_button.setObjectName("primaryButton")
        self.train_model_button.setToolTip("Select a root folder organized by subfolders (categories) to train a classifier")
        self.train_model_button.clicked.connect(self.train_ai_model)
        training_layout.addWidget(self.train_model_button)
        
        model_layout.addLayout(form)
        model_layout.addLayout(training_layout)

        # Training metrics
        self.training_metrics_label = QLabel("")
        self.training_metrics_label.setObjectName("subtleLabel")
        self.training_metrics_label.setWordWrap(True)
        model_layout.addWidget(self.training_metrics_label)
        
        layout.addWidget(model_group)
        
        # Image analysis
        image_group = QGroupBox("Image Content Analysis")
        image_layout = QVBoxLayout(image_group)
        
        self.enable_image_analysis = QCheckBox("Enable Image Content Analysis")
        self.enable_image_analysis.setToolTip("Analyze image content (faces, screenshots, AI hints) to assist categorization")
        image_layout.addWidget(self.enable_image_analysis)
        
        # Image categories
        self.image_categories = QListWidget()
        self.image_categories.addItems([
            "People/Faces", 
            "Documents", 
            "Screenshots", 
            "Nature", 
            "Graphics"
        ])
        
        image_layout.addWidget(QLabel("Detected Categories:"))
        image_layout.addWidget(self.image_categories)
        
        layout.addWidget(image_group)

        self.enable_document_subsorting = QCheckBox(
            "Enable Content-Aware Document Sub-Sorting (Invoices, Receipts, Contracts, Resumes, Recipes)"
        )
        self.enable_document_subsorting.setChecked(True)
        layout.addWidget(self.enable_document_subsorting)

        self.enable_ocr = QCheckBox(
            "Enable Local OCR for Scanned Images (optional pytesseract + Tesseract binary)"
        )
        self.enable_ocr.setChecked(False)
        layout.addWidget(self.enable_ocr)
        layout.addStretch()

    def setup_rules_tab(self):
        """Set up the priority custom rule builder tab."""
        layout = QVBoxLayout(self.rules_tab)

        form = QFormLayout()
        self.rule_name_input = QLineEdit()
        self.rule_name_input.setPlaceholderText("E.g., Quarterly Tax PDFs")
        self.rule_priority_spin = QSpinBox()
        self.rule_priority_spin.setRange(0, 1000)
        self.rule_priority_spin.setValue(100)
        self.rule_ext_input = QLineEdit()
        self.rule_ext_input.setPlaceholderText(".pdf, .docx (optional)")
        self.rule_pattern_input = QLineEdit()
        self.rule_pattern_input.setPlaceholderText("Filename keywords or regex (optional)")
        self.rule_regex_checkbox = QCheckBox("Use regular expression for pattern")
        self.rule_keywords_input = QLineEdit()
        self.rule_keywords_input.setPlaceholderText("Content keywords comma-separated (optional)")
        self.rule_min_size_spin = QSpinBox()
        self.rule_min_size_spin.setRange(0, 1048576)
        self.rule_min_size_spin.setSuffix(" KB")
        self.rule_category_input = QLineEdit()
        self.rule_category_input.setPlaceholderText("Target category e.g. Finance/Taxes")

        form.addRow("Rule Name:", self.rule_name_input)
        form.addRow("Priority (high first):", self.rule_priority_spin)
        form.addRow("Extensions:", self.rule_ext_input)
        form.addRow("Filename Pattern:", self.rule_pattern_input)
        form.addRow("", self.rule_regex_checkbox)
        form.addRow("Content Keywords:", self.rule_keywords_input)
        form.addRow("Minimum Size:", self.rule_min_size_spin)
        form.addRow("Target Category:", self.rule_category_input)
        layout.addLayout(form)

        btn_row = QHBoxLayout()
        self.add_rule_button = QPushButton("Add Rule")
        self.remove_rule_button = QPushButton("Remove Selected Rule")
        self.add_rule_button.clicked.connect(self.add_custom_rule)
        self.remove_rule_button.clicked.connect(self.remove_custom_rule)
        btn_row.addWidget(self.add_rule_button)
        btn_row.addWidget(self.remove_rule_button)
        layout.addLayout(btn_row)

        self.custom_rules_list = QListWidget()
        layout.addWidget(self.custom_rules_list)

    @staticmethod
    def _format_rule_text(rule: dict) -> str:
        parts = [f"[P{rule.get('priority', 0)}] {rule.get('name', 'Rule')}"]
        if rule.get('extension'):
            parts.append(f"ext={rule['extension']}")
        if rule.get('pattern'):
            parts.append(f"pat={rule['pattern']}")
        if rule.get('content_keywords'):
            parts.append(f"kw={rule['content_keywords']}")
        return f"{' | '.join(parts)} -> {rule.get('category', '')}"

    def add_custom_rule(self):
        """Add a priority categorization rule to the list and config."""
        category = self.rule_category_input.text().strip()
        if not category:
            QMessageBox.warning(self, "Missing Category", "Please enter a target category.")
            return
        name = self.rule_name_input.text().strip() or f"Rule {len(self.custom_rules) + 1}"
        rule = {
            'name': name,
            'priority': self.rule_priority_spin.value(),
            'enabled': True,
            'extension': self.rule_ext_input.text().strip(),
            'pattern': self.rule_pattern_input.text().strip(),
            'regex': self.rule_regex_checkbox.isChecked(),
            'content_keywords': self.rule_keywords_input.text().strip(),
            'min_size_kb': self.rule_min_size_spin.value(),
            'category': category,
        }
        self.custom_rules.append(rule)
        self.custom_rules.sort(key=lambda r: int(r.get('priority', 0)), reverse=True)
        self.custom_rules_list.clear()
        for r in self.custom_rules:
            self.custom_rules_list.addItem(self._format_rule_text(r))
        if self.config_manager:
            self.config_manager.set('custom_rules', self.custom_rules)
        if self.categorizer and self.config_manager:
            self.categorizer.set_config_manager(self.config_manager)

    def remove_custom_rule(self):
        """Remove selected priority categorization rule."""
        selected = self.custom_rules_list.selectedItems()
        if not selected:
            QMessageBox.warning(self, "No Selection", "Please select a rule to remove.")
            return
        rows = sorted((self.custom_rules_list.row(it) for it in selected), reverse=True)
        for row in rows:
            self.custom_rules_list.takeItem(row)
            if 0 <= row < len(self.custom_rules):
                self.custom_rules.pop(row)
        if self.config_manager:
            self.config_manager.set('custom_rules', self.custom_rules)
        if self.categorizer and self.config_manager:
            self.categorizer.set_config_manager(self.config_manager)
        
    def apply_styles(self):
        """
        Apply object IDs to widgets so they can be targeted by the global stylesheet.
        The styles themselves are now in resources/theme.qss.
        """
        # Assign object names for specific styling
        self.ai_enabled.setObjectName("aiCheckbox")
        self.model_status_label.setObjectName("statusLabel")
        self.training_metrics_label.setObjectName("subtleLabel")
        
        # Primary buttons are already set in setup_ui but let's ensure consistency
        # Find children and apply if needed, though they are set in other methods.
        pass
        
    def select_watch_folder(self):
        """Select folder to watch for auto-sorting"""
        # Get the last watch directory from config if available
        last_dir = ''
        if self.config_manager:
            last_dir = self.config_manager.get_last_directory('watch')
            
        folder = QFileDialog.getExistingDirectory(
            self,
            "Select Folder to Watch",
            last_dir
        )
        if folder:
            self.watch_folder_path.setText(folder)
            # Save the selected directory to config
            if self.config_manager:
                self.config_manager.set_last_directory('watch', folder)

    def add_watch_profile(self, folder=None):
        """Add an additional watched folder profile."""
        if not folder:
            last_dir = self.config_manager.get_last_directory('watch') if self.config_manager else ''
            folder = QFileDialog.getExistingDirectory(self, "Select Watch Profile Folder", last_dir)
        if not folder:
            return
        prof = {
            'path': str(folder),
            'recursive': self.recursive_watch.isChecked(),
            'delay_sort': self.delay_sort.isChecked(),
            'enabled': True,
        }
        if not any(isinstance(p, dict) and p.get('path') == str(folder) for p in self.watch_profiles):
            self.watch_profiles.append(prof)
            self.watch_profiles_list.addItem(str(folder))

    def remove_watch_profile(self):
        """Remove selected additional watch profile."""
        rows = sorted((self.watch_profiles_list.row(i) for i in self.watch_profiles_list.selectedItems()), reverse=True)
        for row in rows:
            self.watch_profiles_list.takeItem(row)
            if 0 <= row < len(self.watch_profiles):
                self.watch_profiles.pop(row)
            
    def select_schedule_folder(self):
        """Select folder for scheduled sorting"""
        # Get the last schedule directory from config if available
        last_dir = ''
        if self.config_manager:
            last_dir = self.config_manager.get_last_directory('schedule')
            
        folder = QFileDialog.getExistingDirectory(
            self,
            "Select Folder to Sort",
            last_dir
        )
        if folder:
            self.schedule_folder_path.setText(folder)
            # Save the selected directory to config
            if self.config_manager:
                self.config_manager.set_last_directory('schedule', folder)
            
    def select_model_path(self):
        """Select AI model path"""
        # Get the last model directory from config if available
        last_dir = ''
        if self.config_manager:
            last_dir = self.config_manager.get_last_directory('model')
            
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Model File",
            last_dir,
            "Model Files (*.json);;All Files (*.*)"
        )
        if file_path:
            self.model_path.setText(file_path)
            # Save the selected directory to config
            if self.config_manager and file_path:
                # Save the directory, not the file path
                model_dir = str(Path(file_path).parent)
                self.config_manager.set_last_directory('model', model_dir)
    
    def load_settings(self):
        """Load settings from config and populate UI"""
        if not self.config_manager:
            return
        
        try:
            # Auto-sort tab
            self.auto_sort_enabled.setChecked(self.config_manager.get('auto_sort_enabled', False))
            watch_folder = self.config_manager.get('watch_folder', '')
            if watch_folder:
                self.watch_folder_path.setText(watch_folder)
            self.recursive_watch.setChecked(self.config_manager.get('recursive_watch', True))
            self.delay_sort.setChecked(self.config_manager.get('delay_sort', True))
            self.dest_template_input.setText(
                self.config_manager.get('destination_template', '{Category}') or '{Category}'
            )
            self.watch_profiles = list(self.config_manager.get('watch_profiles', []) or [])
            self.watch_profiles_list.clear()
            for prof in self.watch_profiles:
                p_str = prof.get('path', '') if isinstance(prof, dict) else str(prof)
                if p_str:
                    self.watch_profiles_list.addItem(p_str)
            
            # Schedule tab
            self.schedule_enabled.setChecked(self.config_manager.get('schedule_enabled', False))
            schedule_folder = self.config_manager.get('schedule_folder', '')
            if schedule_folder:
                self.schedule_folder_path.setText(schedule_folder)
            
            # Schedule parameters
            schedule_type = self.config_manager.get('schedule_type', 'daily')
            index = self.schedule_type.findText(schedule_type.capitalize())
            if index >= 0:
                self.schedule_type.setCurrentIndex(index)
            
            hour = self.config_manager.get('schedule_hour', 0)
            minute = self.config_manager.get('schedule_minute', 0)
            self.schedule_time.setTime(QTime(hour, minute))
            
            day = self.config_manager.get('schedule_day', 0)
            if 0 <= day < 7:
                self.schedule_day.setCurrentIndex(day)

            # Populate persisted scheduled jobs list
            self.jobs_list.clear()
            self.scheduled_jobs = list(self.config_manager.get('scheduled_jobs', []) or [])
            for job_cfg in self.scheduled_jobs:
                self.jobs_list.addItem(self._format_job_text(job_cfg))
            
            # AI tab
            self.ai_enabled.setChecked(self.config_manager.get('ai_enabled', False))
            model_path = self.config_manager.get('model_path', '')
            if model_path:
                self.model_path.setText(model_path)
            self.enable_image_analysis.setChecked(self.config_manager.get('enable_image_analysis', True))
            self.enable_document_subsorting.setChecked(
                self.config_manager.get('enable_document_subsorting', True)
            )
            self.enable_ocr.setChecked(bool(self.config_manager.get('enable_ocr', False)))
            self.custom_rules = list(self.config_manager.get('custom_rules', []) or [])
            self.custom_rules.sort(key=lambda r: int(r.get('priority', 0)), reverse=True)
            self.custom_rules_list.clear()
            for r in self.custom_rules:
                self.custom_rules_list.addItem(self._format_rule_text(r))
            
            logging.info("Loaded settings from config")
        except Exception as e:
            logging.error(f"Error loading settings: {e}")
            
    def _ensure_file_ops_instance(self, extra_allowed_dirs=None):
        """Ensure SettingsWindow has an initialized FileOperations instance."""
        if self.file_ops is not None:
            if extra_allowed_dirs:
                for d in extra_allowed_dirs:
                    if not d:
                        continue
                    try:
                        resolved = Path(d).resolve()
                        if resolved not in self.file_ops.allowed_dirs:
                            self.file_ops.allowed_dirs.append(resolved)
                    except Exception:
                        pass
            return self.file_ops

        dest_base = ''
        if self.config_manager:
            dest_base = (
                self.config_manager.get('default_destination_dir', '')
                or self.config_manager.get_last_directory('destination')
            )
        if not dest_base:
            dest_base = str(Path.home() / "Documents")

        allowed = [d for d in (extra_allowed_dirs or []) if d]
        self.file_ops = FileOperations(
            base_path=dest_base,
            folder_name="Organized Files",
            allowed_dirs=allowed,
            config_manager=self.config_manager,
            history_manager=self.history_manager,
            categorizer=self.categorizer,
        )
        return self.file_ops

    def _emit_settings_applied(self):
        self.settings_applied.emit({
            'file_ops': self.file_ops,
            'watcher': self.watcher,
            'scheduler': self.scheduler,
            'ai_classifier': self.ai_classifier,
            'categorizer': self.categorizer,
            'auto_sort_enabled': self.auto_sort_enabled.isChecked(),
            'schedule_enabled': self.schedule_enabled.isChecked(),
        })

    def save_settings(self):
        """Save all settings to config, apply them, and notify parent window"""
        try:
            watch_folder = self.watch_folder_path.text()
            schedule_folder = self.schedule_folder_path.text()

            # Save to ConfigManager
            if self.config_manager:
                # Auto-sort settings
                self.config_manager.set('auto_sort_enabled', self.auto_sort_enabled.isChecked())
                self.config_manager.set('watch_folder', watch_folder)
                self.config_manager.set('watch_profiles', self.watch_profiles)
                self.config_manager.set('recursive_watch', self.recursive_watch.isChecked())
                self.config_manager.set('delay_sort', self.delay_sort.isChecked())
                tmpl = self.dest_template_input.text().strip() or '{Category}'
                self.config_manager.set('destination_template', tmpl)
                
                # Schedule settings
                self.config_manager.set('schedule_enabled', self.schedule_enabled.isChecked())
                self.config_manager.set('schedule_folder', schedule_folder)
                self.config_manager.set('schedule_type', self.schedule_type.currentText().lower())
                
                time = self.schedule_time.time()
                self.config_manager.set('schedule_hour', time.hour())
                self.config_manager.set('schedule_minute', time.minute())
                self.config_manager.set('schedule_day', self.schedule_day.currentIndex())
                self.config_manager.set('scheduled_jobs', self.scheduled_jobs)
                
                # AI settings
                self.config_manager.set('ai_enabled', self.ai_enabled.isChecked())
                self.config_manager.set('model_path', self.model_path.text())
                self.config_manager.set('enable_image_analysis', self.enable_image_analysis.isChecked())
                self.config_manager.set(
                    'enable_document_subsorting',
                    self.enable_document_subsorting.isChecked(),
                )
                self.config_manager.set('enable_ocr', self.enable_ocr.isChecked())
                self.config_manager.set('custom_rules', self.custom_rules)
                
                logging.info("Saved settings to config file")

            if self.categorizer is None:
                self.categorizer = FileCategorizationAI(
                    nlp=None,
                    config_manager=self.config_manager,
                    image_analyzer=self.image_analyzer,
                    ai_classifier=self.ai_classifier,
                )
            elif self.config_manager is not None:
                self.categorizer.set_config_manager(self.config_manager)

            if self.ai_classifier is not None:
                self.ai_classifier.enable_ocr = self.enable_ocr.isChecked()

            profile_dirs = [
                p.get('path', '') for p in self.watch_profiles if isinstance(p, dict) and p.get('path')
            ]
            extra_dirs = [d for d in [watch_folder, schedule_folder, *profile_dirs] if d and Path(d).exists()]

            # Auto-sort tab settings
            if self.auto_sort_enabled.isChecked():
                active_profiles = []
                if watch_folder and Path(watch_folder).exists():
                    active_profiles.append({
                        'path': watch_folder,
                        'recursive': self.recursive_watch.isChecked(),
                        'delay_sort': self.delay_sort.isChecked(),
                        'enabled': True,
                    })
                for p in self.watch_profiles:
                    if isinstance(p, dict) and p.get('enabled', True) and p.get('path') and Path(p['path']).exists():
                        active_profiles.append(p)
                if active_profiles:
                    self._ensure_file_ops_instance(extra_allowed_dirs=extra_dirs)
                    if self.watcher and self.watcher.is_running():
                        self.watcher.stop()
                    if len(active_profiles) > 1:
                        self.watcher = MultiFolderWatcher(
                            active_profiles,
                            self.file_ops,
                            self.categorizer,
                        )
                    else:
                        first_p = active_profiles[0]
                        self.watcher = FolderWatcher(
                            first_p['path'],
                            self.file_ops,
                            self.categorizer,
                            recursive=bool(first_p.get('recursive', self.recursive_watch.isChecked())),
                            delay_sort=bool(first_p.get('delay_sort', self.delay_sort.isChecked())),
                        )
                    self.watcher.start()
                    self.watcher_status.setText(f"Watching folder: {Path(self.watcher.watch_path).name}")
                    self.start_stop_watcher.setText("Stop Watcher")
                    logging.info(f"Started auto-sort watcher for {len(active_profiles)} profile(s)")
            else:
                if self.watcher and self.watcher.is_running():
                    self.watcher.stop()
                    self.watcher_status.setText("Watcher is not running")
                    self.start_stop_watcher.setText("Start Watcher")
                    logging.info("Stopped auto-sort watcher")
            
            # Schedule tab settings
            if self.schedule_enabled.isChecked():
                if schedule_folder and Path(schedule_folder).exists():
                    self._ensure_file_ops_instance(extra_allowed_dirs=extra_dirs)
                    if not self.scheduler:
                        self.scheduler = SortScheduler(self.file_ops, self.categorizer)
                    else:
                        self.scheduler.file_ops = self.file_ops
                    self.scheduler.start()

                    schedule_type = self.schedule_type.currentText().lower()
                    time_val = self.schedule_time.time()
                    hour = time_val.hour()
                    minute = time_val.minute()
                    day_index = self.schedule_day.currentIndex()
                    day_of_week = day_index if schedule_type == 'weekly' else None
                    day = 1

                    jobs_to_register = self.scheduled_jobs or [{
                        'name': f"schedule_{Path(schedule_folder).name}",
                        'folder_path': schedule_folder,
                        'trigger_type': schedule_type,
                        'day_of_week': day_of_week,
                        'hour': hour,
                        'minute': minute,
                        'day': day,
                    }]
                    for idx, job_cfg in enumerate(jobs_to_register):
                        j_folder = job_cfg.get('folder_path', '')
                        if not j_folder or not Path(j_folder).exists():
                            continue
                        j_name = job_cfg.get('name') or f"schedule_{idx}_{Path(j_folder).name}"
                        self.scheduler.add_job(
                            j_folder,
                            name=j_name,
                            trigger_type=job_cfg.get('trigger_type', 'daily'),
                            day_of_week=job_cfg.get('day_of_week'),
                            hour=job_cfg.get('hour', 0),
                            minute=job_cfg.get('minute', 0),
                            day=job_cfg.get('day', 1),
                            replace=True,
                        )
                    logging.info(f"Scheduled sorting enabled for {schedule_folder}")
            else:
                if self.scheduler:
                    self.scheduler.stop()
                    logging.info("Stopped scheduler")
            
            # AI categorization tab settings
            if self.ai_enabled.isChecked():
                model_path = self.model_path.text()
                if model_path and Path(model_path).exists():
                    try:
                        from core.ai_categorizer import AIFileClassifier
                        self.ai_classifier = AIFileClassifier(
                            model_path,
                            enable_ocr=self.enable_ocr.isChecked(),
                        )
                        self.categorizer.set_ai_classifier(self.ai_classifier)
                        logging.info(f"Configured AI classifier with model: {model_path}")
                    except Exception as e:
                        logging.error(f"Error loading AI model: {e}")
            
            self._emit_settings_applied()
            QMessageBox.information(self, "Settings Saved", "Settings have been saved successfully.")
            self.close()
            
        except Exception as e:
            logging.error(f"Error saving settings: {e}")
            QMessageBox.critical(self, "Error", f"Failed to save settings: {str(e)}")

    def set_categorizer(self, categorizer):
        """Set the shared FileCategorizationAI instance"""
        self.categorizer = categorizer

    def set_watcher(self, watcher):
        """Set the folder watcher instance and sync status label"""
        self.watcher = watcher
        if watcher and watcher.is_running():
            self.watcher_status.setText(f"Watching folder: {Path(watcher.watch_path).name}")
            self.start_stop_watcher.setText("Stop Watcher")
        else:
            self.watcher_status.setText("Watcher is not running")
            self.start_stop_watcher.setText("Start Watcher")
        
    def set_scheduler(self, scheduler):
        """Set the scheduler instance"""
        self.scheduler = scheduler
        
    def set_ai_classifier(self, classifier):
        """Set the AI classifier instance"""
        self.ai_classifier = classifier
        
    def set_image_analyzer(self, analyzer):
        """Set the image analyzer instance"""
        self.image_analyzer = analyzer
        
    def set_command_parser(self, parser):
        """Set the command parser instance"""
        self.command_parser = parser
        
    @staticmethod
    def _format_job_text(job_cfg):
        label = job_cfg.get('trigger_type', 'daily').capitalize()
        hh = int(job_cfg.get('hour', 0))
        mm = int(job_cfg.get('minute', 0))
        text = f"{label} at {hh:02d}:{mm:02d}"
        if job_cfg.get('trigger_type') == 'weekly':
            days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
            dow = int(job_cfg.get('day_of_week') or 0)
            text += f" on {days[max(0, min(6, dow))]}"
        text += f": {Path(job_cfg.get('folder_path', '')).name}"
        return text

    def add_scheduled_job(self):
        """Add a new scheduled job and persist/register it."""
        folder = self.schedule_folder_path.text()
        if not folder:
            QMessageBox.warning(self, "Missing Folder", "Please select a folder to sort first.")
            return

        schedule_type = self.schedule_type.currentText().lower()
        t = self.schedule_time.time()
        day_index = self.schedule_day.currentIndex() if schedule_type == 'weekly' else None
        job_name = f"schedule_{len(self.scheduled_jobs)}_{Path(folder).name}_{schedule_type}"
        job_cfg = {
            'name': job_name,
            'folder_path': folder,
            'trigger_type': schedule_type,
            'day_of_week': day_index,
            'hour': t.hour(),
            'minute': t.minute(),
            'day': 1,
        }
        self.scheduled_jobs.append(job_cfg)
        self.jobs_list.addItem(self._format_job_text(job_cfg))

        if self.scheduler and self.schedule_enabled.isChecked():
            self.scheduler.add_job(
                folder,
                name=job_name,
                trigger_type=schedule_type,
                day_of_week=day_index,
                hour=t.hour(),
                minute=t.minute(),
                day=1,
                replace=True,
            )
        if self.config_manager:
            self.config_manager.set('scheduled_jobs', self.scheduled_jobs)

    def remove_scheduled_job(self):
        """Remove the selected scheduled job from UI, scheduler, and config."""
        selected_items = self.jobs_list.selectedItems()
        if not selected_items:
            QMessageBox.warning(self, "No Selection", "Please select a job to remove.")
            return

        rows = sorted((self.jobs_list.row(item) for item in selected_items), reverse=True)
        for row in rows:
            self.jobs_list.takeItem(row)
            if 0 <= row < len(self.scheduled_jobs):
                removed = self.scheduled_jobs.pop(row)
                if self.scheduler and removed.get('name'):
                    self.scheduler.remove_job(removed['name'])
        if self.config_manager:
            self.config_manager.set('scheduled_jobs', self.scheduled_jobs)
            
    def train_ai_model(self):
        """Train a new AI model from a directory of categorized files (runs in background)"""
        # Get the last training directory from config if available
        last_dir = ''
        if self.config_manager:
            last_dir = self.config_manager.get_last_directory('training')
            
        # Prompt user for training directory
        training_dir = QFileDialog.getExistingDirectory(
            self,
            "Select Directory with Categorized Files for Training",
            last_dir
        )
        
        if not training_dir:
            return
            
        # Save the selected directory to config
        if self.config_manager:
            self.config_manager.set_last_directory('training', training_dir)
            
        try:
            # Disable button to prevent double clicks
            self.train_model_button.setEnabled(False)
            
            # Show progress dialog (non-blocking, busy indicator)
            self._training_progress = QProgressDialog("Training AI model. This may take a few minutes...", None, 0, 0, self)
            self._training_progress.setWindowTitle("Training Model")
            self._training_progress.setWindowModality(Qt.WindowModality.WindowModal)
            self._training_progress.setCancelButton(None)
            self._training_progress.setMinimumDuration(0)
            self._training_progress.show()
            
            # Background worker
            class TrainWorker(QThread):
                finished_ok = pyqtSignal(dict, object)
                failed = pyqtSignal(str)
                def __init__(self, root):
                    super().__init__()
                    self.root = root
                def run(self):
                    try:
                        from core.ai_categorizer import AIFileClassifier
                        clf = AIFileClassifier()
                        metrics = clf.train_from_directory(self.root, recursive=True)
                        self.finished_ok.emit(metrics, clf)
                    except Exception as e:
                        self.failed.emit(str(e))
            
            self._train_worker = TrainWorker(training_dir)
            self._train_worker.finished_ok.connect(self._on_training_done)
            self._train_worker.failed.connect(self._on_training_error)
            # Always close the dialog when the thread finishes, even if signals fail
            self._train_worker.finished.connect(self._on_training_finalize_anyway)
            self._train_worker.start()

            # Start a watchdog timer to ensure the dialog closes when the worker stops
            self._train_watchdog = QTimer(self)
            self._train_watchdog.setInterval(1000)
            self._train_watchdog.timeout.connect(self._check_training_watchdog)
            self._train_watchdog.start()
            
        except Exception as e:
            QMessageBox.critical(self, "Training Error", f"Error starting training: {str(e)}")
            logging.error(f"Error starting training: {e}")

    def _on_training_done(self, metrics, classifier):
        """Handle training completion from background thread"""
        try:
            # Assign the trained classifier
            self.ai_classifier = classifier
            
            # Save the model
            save_path = Path('data/ai_model.json')
            save_path.parent.mkdir(exist_ok=True)
            self.ai_classifier.save_model(str(save_path))
            self.model_path.setText(str(save_path))
            self.model_status_label.setText(f"Loaded • {save_path}")
            
            # Close progress and re-enable UI
            if hasattr(self, '_training_progress') and self._training_progress:
                self._training_progress.close()
                self._training_progress.deleteLater()
                self._training_progress = None
            self.train_model_button.setEnabled(True)
            
            # Show metrics summary
            if metrics and metrics.get('success'):
                acc = metrics.get('accuracy', 0.0)
                prec = metrics.get('precision', 0.0)
                rec = metrics.get('recall', 0.0)
                f1 = metrics.get('f1_score', 0.0)
                cats = metrics.get('categories', metrics.get('categories_count', []))
                cats_count = len(cats) if isinstance(cats, list) else int(cats)
                summary = f"Accuracy {acc:.3f} • Precision {prec:.3f} • Recall {rec:.3f} • F1 {f1:.3f} • Categories {cats_count}"
                self.training_metrics_label.setText(summary)
                QMessageBox.information(self, "Training Complete", f"Saved to {save_path}\n\n{summary}")
            else:
                err = metrics.get('error', 'Unknown error') if isinstance(metrics, dict) else 'Unknown error'
                self.training_metrics_label.setText(f"Training warning: {err}")
                QMessageBox.warning(self, "Training Finished with Warnings", f"Model saved to {save_path}\nBut training reported: {err}")
        except Exception as e:
            QMessageBox.critical(self, "Training Error", f"Error finalizing training: {str(e)}")
            logging.error(f"Error finalizing training: {e}")
        finally:
            self._train_worker = None
            if hasattr(self, '_train_watchdog') and self._train_watchdog:
                self._train_watchdog.stop()
                self._train_watchdog = None

    def _on_training_error(self, error_msg):
        """Handle training error from background thread"""
        try:
            if hasattr(self, '_training_progress') and self._training_progress:
                self._training_progress.close()
                self._training_progress.deleteLater()
                self._training_progress = None
            self.train_model_button.setEnabled(True)
            QMessageBox.critical(self, "Training Error", error_msg)
            logging.error(f"Training error: {error_msg}")
        finally:
            self._train_worker = None

    def _on_training_finalize_anyway(self):
        """Fail-safe: ensure progress dialog is closed and UI re-enabled when thread finishes."""
        try:
            if hasattr(self, '_training_progress') and self._training_progress:
                self._training_progress.close()
                self._training_progress.deleteLater()
                self._training_progress = None
            self.train_model_button.setEnabled(True)
            if hasattr(self, '_train_watchdog') and self._train_watchdog:
                self._train_watchdog.stop()
                self._train_watchdog = None
        except Exception:
            pass

    def _check_training_watchdog(self):
        """Timer-based watchdog to close the dialog if the worker has stopped."""
        try:
            running = self._train_worker.isRunning() if hasattr(self, '_train_worker') and self._train_worker else False
            if not running:
                if hasattr(self, '_training_progress') and self._training_progress:
                    self._training_progress.close()
                    self._training_progress.deleteLater()
                    self._training_progress = None
                self.train_model_button.setEnabled(True)
                if hasattr(self, '_train_watchdog') and self._train_watchdog:
                    self._train_watchdog.stop()
                    self._train_watchdog = None
        except Exception:
            # Stop watchdog silently on any unexpected error
            if hasattr(self, '_train_watchdog') and self._train_watchdog:
                self._train_watchdog.stop()
                self._train_watchdog = None
            
    def toggle_watcher(self):
        """Toggle the folder watcher on/off"""
        watch_folder = self.watch_folder_path.text()
        
        if not watch_folder:
            QMessageBox.warning(self, "Missing Folder", "Please select a folder to watch first.")
            return
            
        if not Path(watch_folder).exists():
            QMessageBox.warning(self, "Invalid Folder", "The selected folder does not exist.")
            return
            
        try:
            # Check if watcher is running
            if self.watcher and self.watcher.is_running():
                self.watcher.stop()
                self.watcher_status.setText("Watcher is not running")
                self.start_stop_watcher.setText("Start Watcher")
                self._emit_settings_applied()
                logging.info(f"Stopped watching folder: {watch_folder}")
            else:
                self._ensure_file_ops_instance(extra_allowed_dirs=[watch_folder])

                if self.categorizer is None:
                    self.categorizer = FileCategorizationAI(
                        config_manager=self.config_manager,
                        image_analyzer=self.image_analyzer,
                        ai_classifier=self.ai_classifier,
                    )

                self.watcher = FolderWatcher(
                    watch_folder,
                    self.file_ops,
                    self.categorizer,
                    recursive=self.recursive_watch.isChecked(),
                    delay_sort=self.delay_sort.isChecked(),
                )
                self.watcher.start()

                self.watcher_status.setText(f"Watching folder: {Path(watch_folder).name}")
                self.start_stop_watcher.setText("Stop Watcher")
                self._emit_settings_applied()
                logging.info(f"Started watching folder: {watch_folder}")
                
        except Exception as e:
            QMessageBox.critical(self, "Watcher Error", 
                               f"Error toggling watcher: {str(e)}")
            logging.error(f"Error toggling watcher: {e}")