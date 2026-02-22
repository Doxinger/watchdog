import sys
import os
import ctypes
import json
from pathlib import Path
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QLabel, QLineEdit,
    QPushButton, QFileDialog, QMessageBox, QGridLayout,
    QProgressBar, QGroupBox, QCheckBox, QVBoxLayout, QFrame, 
    QHBoxLayout, QComboBox, QScrollArea, QInputDialog
)
from PyQt5.QtCore import Qt, QSettings, pyqtSignal
from build_engine import BuildWorker


class ProcessRow(QWidget):
    removed = pyqtSignal()
    
    def __init__(self, row_number: int, parent=None):
        super().__init__(parent)
        self.row_number = row_number
        self._init_ui()
    
    def _init_ui(self):
        layout = QHBoxLayout()
        layout.setSpacing(8)
        
        self.label = QLabel(f"#{self.row_number}")
        self.label.setFixedWidth(30)
        
        self.process_edit = QLineEdit()
        self.process_edit.setPlaceholderText("Process name (e.g., notepad.exe)")
        
        self.target_edit = QLineEdit()
        self.target_edit.setPlaceholderText("Target executable path")
        
        browse_btn = QPushButton("Browse")
        browse_btn.setFixedWidth(70)
        browse_btn.clicked.connect(self._browse)
        
        remove_btn = QPushButton("🗑️")
        remove_btn.setFixedWidth(40)
        remove_btn.setStyleSheet("background-color: #f44336; color: white; font-weight: bold;")
        remove_btn.clicked.connect(self.removed.emit)
        
        layout.addWidget(self.label)
        layout.addWidget(self.process_edit)
        layout.addWidget(self.target_edit)
        layout.addWidget(browse_btn)
        layout.addWidget(remove_btn)
        
        self.setLayout(layout)
    
    def _browse(self):
        flt = "Executable files (*.exe *.bat *.cmd)" if os.name == 'nt' else "All files (*)"
        path, _ = QFileDialog.getOpenFileName(self, "Select Target Executable", "", flt)
        if path:
            self.target_edit.setText(path)
    
    def get_data(self) -> dict:
        return {
            'name': self.process_edit.text().strip(),
            'target': self.target_edit.text().strip()
        }
    
    def set_data(self, data: dict):
        self.process_edit.setText(data.get('name', ''))
        self.target_edit.setText(data.get('target', ''))


class WatchdogBuilder(QMainWindow):
    def __init__(self):
        super().__init__()
        self.process_rows = []
        self._init_ui()
        self._check_admin()
        self._load_profiles_list()

    def _check_admin(self):
        try:
            is_admin = ctypes.windll.shell32.IsUserAnAdmin() != 0
            status = "✅ Running WITH administrator privileges" if is_admin else "⚠️ Running WITHOUT administrator privileges"
            color = "#4CAF50" if is_admin else "#FF9800"
            self.admin_label.setText(status)
            self.admin_label.setStyleSheet(f"color: {color}; font-weight: bold;")
        except:
            self.admin_label.setText("❓ Unknown privilege status")

    def _init_ui(self):
        self.setWindowTitle("Watchdog Builder")
        self.setFixedSize(850, 750)
        
        header = QLabel("🛡️ WATCHDOG BUILDER PRO")
        header.setStyleSheet("font-size: 22px; font-weight: bold; color: #2196F3;")
        header.setAlignment(Qt.AlignCenter)
        
        self.admin_label = QLabel("")
        self.admin_label.setAlignment(Qt.AlignCenter)
        
        profile_layout = QHBoxLayout()
        profile_layout.addWidget(QLabel("💾 Profile:"))
        self.profile_combo = QComboBox()
        self.profile_combo.setMinimumWidth(200)
        save_profile_btn = QPushButton("💾 Save")
        save_profile_btn.clicked.connect(self._save_profile)
        load_profile_btn = QPushButton("📂 Load")
        load_profile_btn.clicked.connect(self._load_profile)
        delete_profile_btn = QPushButton("🗑️ Delete")
        delete_profile_btn.clicked.connect(self._delete_profile)
        profile_layout.addWidget(self.profile_combo)
        profile_layout.addWidget(save_profile_btn)
        profile_layout.addWidget(load_profile_btn)
        profile_layout.addWidget(delete_profile_btn)
        
        processes_group = QGroupBox("📊 Processes to Monitor")
        processes_layout = QVBoxLayout()
        
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setMinimumHeight(150)
        
        self.processes_container = QWidget()
        self.processes_layout = QVBoxLayout()
        self.processes_container.setLayout(self.processes_layout)
        self.scroll_area.setWidget(self.processes_container)
        
        add_process_btn = QPushButton("➕ Add Process")
        add_process_btn.setStyleSheet("background-color: #4CAF50; color: white; font-weight: bold;")
        add_process_btn.clicked.connect(self._add_process_row)
        
        processes_layout.addWidget(self.scroll_area)
        processes_layout.addWidget(add_process_btn)
        processes_group.setLayout(processes_layout)
        
        output_label = QLabel("Output directory:")
        self.output_edit = QLineEdit(str(Path.cwd() / "watchdog_builds"))
        
        output_layout = QHBoxLayout()
        output_layout.addWidget(self.output_edit)
        output_browse = QPushButton("Browse")
        output_browse.setFixedWidth(80)
        output_browse.clicked.connect(self._browse_output)
        output_layout.addWidget(output_browse)
        
        icon_label = QLabel("Custom icon (.ico):")
        self.icon_edit = QLineEdit()
        self.icon_edit.setPlaceholderText("Optional - default icon will be used")
        
        icon_layout = QHBoxLayout()
        icon_layout.addWidget(self.icon_edit)
        icon_btn = QPushButton("Browse")
        icon_btn.setFixedWidth(80)
        icon_btn.clicked.connect(self._browse_icon)
        icon_layout.addWidget(icon_btn)
        
        protection_group = QGroupBox("🛡️ Protection & Autostart")
        protection_layout = QVBoxLayout()
        
        self.admin_checkbox = QCheckBox("Require Administrator Privileges (UAC)")
        self.admin_checkbox.setChecked(True)
        
        self.scheduler_checkbox = QCheckBox("Enable Auto-start")
        self.scheduler_checkbox.setChecked(True)
        
        self.autostart_combo = QComboBox()
        self.autostart_combo.addItems(['Task Scheduler (Recommended)', 'Registry (Stealthy)', 'Startup Folder (Visible)', 'All Methods (Maximum)'])
        self.autostart_combo.setEnabled(True)
        self.scheduler_checkbox.toggled.connect(self.autostart_combo.setEnabled)
        
        self.uninstaller_checkbox = QCheckBox("Generate Uninstaller (removes watchdog completely)")
        self.uninstaller_checkbox.setChecked(True)
        
        protection_layout.addWidget(self.admin_checkbox)
        protection_layout.addWidget(self.scheduler_checkbox)
        protection_layout.addWidget(self.autostart_combo)
        protection_layout.addWidget(self.uninstaller_checkbox)
        protection_group.setLayout(protection_layout)
        
        optimization_group = QGroupBox("⚡ Build Optimization")
        optimization_layout = QVBoxLayout()
        
        self.upx_checkbox = QCheckBox("Enable UPX compression (smaller size, harder to analyze)")
        self.upx_checkbox.setChecked(True)
        self.upx_checkbox.setToolTip("Reduces executable size by 50-70% and makes reverse engineering harder")
        
        optimization_layout.addWidget(self.upx_checkbox)
        optimization_group.setLayout(optimization_layout)
        
        features_group = QGroupBox("✨ Anti-Detection Features")
        features_layout = QVBoxLayout()
        features_layout.addWidget(QLabel("✅ Custom version info (Company, Product, Version)"))
        features_layout.addWidget(QLabel("✅ UPX compression & obfuscation"))
        features_layout.addWidget(QLabel("✅ Custom icon support"))
        features_layout.addWidget(QLabel("✅ Console window completely disabled"))
        features_layout.addWidget(QLabel("✅ PyInstaller signatures minimized"))
        features_layout.addWidget(QLabel("✅ Windows compatibility manifest embedded"))
        features_layout.addWidget(QLabel("✅ Multiple process monitoring support"))
        features_group.setLayout(features_layout)
        
        self.build_btn = QPushButton("🔨 BUILD WATCHDOG + UNINSTALLER")
        self.build_btn.setStyleSheet("""
            QPushButton {
                background-color: #2196F3;
                color: white;
                font-weight: bold;
                font-size: 16px;
                padding: 14px;
                border-radius: 6px;
            }
            QPushButton:hover {
                background-color: #1976D2;
            }
        """)
        self.build_btn.clicked.connect(self._build_executable)
        self.build_btn.setFixedHeight(60)
        
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        self.progress_bar.setFixedHeight(25)
        
        self.status_label = QLabel("Status: ready to build")
        self.status_label.setStyleSheet("color: #666; font-weight: bold;")
        
        layout = QGridLayout()
        layout.setSpacing(12)
        layout.addWidget(header, 0, 0, 1, 4)
        layout.addWidget(self.admin_label, 1, 0, 1, 4)
        layout.addWidget(QFrame(frameShape=QFrame.HLine), 2, 0, 1, 4)
        layout.addLayout(profile_layout, 3, 0, 1, 4)
        layout.addWidget(processes_group, 4, 0, 1, 4)
        layout.addWidget(output_label, 5, 0, 1, 4)
        layout.addLayout(output_layout, 6, 0, 1, 4)
        layout.addWidget(icon_label, 7, 0, 1, 4)
        layout.addLayout(icon_layout, 8, 0, 1, 4)
        layout.addWidget(protection_group, 9, 0, 1, 4)
        layout.addWidget(optimization_group, 10, 0, 1, 4)
        layout.addWidget(features_group, 11, 0, 1, 4)
        layout.addWidget(self.build_btn, 12, 0, 1, 4)
        layout.addWidget(self.progress_bar, 13, 0, 1, 4)
        layout.addWidget(self.status_label, 14, 0, 1, 4)
        
        container = QWidget()
        container.setLayout(layout)
        self.setCentralWidget(container)
        
        self._add_process_row()

    def _add_process_row(self):
        row_number = len(self.process_rows) + 1
        row = ProcessRow(row_number)
        row.removed.connect(lambda: self._remove_process_row(row))
        self.process_rows.append(row)
        self.processes_layout.addWidget(row)
        self._update_row_numbers()

    def _remove_process_row(self, row: ProcessRow):
        if len(self.process_rows) > 1:
            self.process_rows.remove(row)
            row.deleteLater()
            self._update_row_numbers()
        else:
            QMessageBox.warning(self, "Warning", "At least one process is required")

    def _update_row_numbers(self):
        for i, row in enumerate(self.process_rows, 1):
            row.label.setText(f"#{i}")
            row.row_number = i

    def _browse_output(self):
        path = QFileDialog.getExistingDirectory(self, "Select Output Directory", str(Path.cwd()))
        if path:
            self.output_edit.setText(path)

    def _browse_icon(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select Icon", "", "Icon files (*.ico)")
        if path:
            self.icon_edit.setText(path)

    def _get_processes(self) -> list:
        processes = []
        for row in self.process_rows:
            data = row.get_data()
            if data['name'] and data['target']:
                processes.append(data)
        return processes

    def _build_executable(self):
        processes = self._get_processes()
        out_dir = Path(self.output_edit.text().strip())
        icon = self.icon_edit.text().strip()
        
        if not processes:
            QMessageBox.warning(self, "Error", "At least one process with valid name and target is required")
            return
        for proc in processes:
            if not Path(proc['target']).exists():
                QMessageBox.warning(self, "Error", f"Target executable not found: {proc['target']}")
                return
        if not out_dir.parent.exists():
            QMessageBox.warning(self, "Error", "Output directory parent must exist")
            return
        
        autostart_map = {
            'Task Scheduler (Recommended)': 'scheduler',
            'Registry (Stealthy)': 'registry',
            'Startup Folder (Visible)': 'startup',
            'All Methods (Maximum)': 'all'
        }
        autostart_method = autostart_map[self.autostart_combo.currentText()] if self.scheduler_checkbox.isChecked() else ''
        
        self.build_btn.setEnabled(False)
        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(0)
        self.status_label.setText("Starting build...")
        
        self.worker = BuildWorker(
            out_dir,
            processes,
            self.admin_checkbox.isChecked(),
            self.scheduler_checkbox.isChecked(),
            autostart_method,
            self.uninstaller_checkbox.isChecked(),
            self.upx_checkbox.isChecked(),
            icon if icon else None
        )
        self.worker.progress.connect(self._update_progress)
        self.worker.finished.connect(self._build_finished)
        self.worker.start()

    def _update_progress(self, value: int, message: str):
        self.progress_bar.setValue(value)
        self.status_label.setText(message)

    def _build_finished(self, success: bool, message: str, main_exe: Path, uninstaller_exe: Path):
        self.build_btn.setEnabled(True)
        self.progress_bar.setVisible(False)
        
        if success:
            QMessageBox.information(self, "✅ Build Successful", message)
            self.status_label.setText("✅ Build completed successfully")
        else:
            QMessageBox.critical(self, "❌ Build Failed", message)
            self.status_label.setText("❌ Build failed")

    def _save_profile(self):
        name, ok = QInputDialog.getText(self, "Save Profile", "Enter profile name:")
        if ok and name:
            settings = QSettings('WatchdogBuilder', 'Profiles')
            settings.beginGroup(name)
            processes = self._get_processes()
            settings.setValue('processes', json.dumps(processes))
            settings.setValue('output_dir', self.output_edit.text())
            settings.setValue('icon', self.icon_edit.text())
            settings.setValue('require_admin', self.admin_checkbox.isChecked())
            settings.setValue('auto_register', self.scheduler_checkbox.isChecked())
            settings.setValue('autostart_method', self.autostart_combo.currentText())
            settings.setValue('build_uninstaller', self.uninstaller_checkbox.isChecked())
            settings.setValue('enable_upx', self.upx_checkbox.isChecked())
            settings.endGroup()
            self._load_profiles_list()
            QMessageBox.information(self, "Profile Saved", f"Profile '{name}' saved successfully")

    def _load_profiles_list(self):
        settings = QSettings('WatchdogBuilder', 'Profiles')
        self.profile_combo.clear()
        groups = settings.childGroups()
        self.profile_combo.addItems(groups if groups else ['No saved profiles'])

    def _load_profile(self):
        name = self.profile_combo.currentText()
        if name == 'No saved profiles':
            return
        settings = QSettings('WatchdogBuilder', 'Profiles')
        settings.beginGroup(name)
        
        while self.processes_layout.count():
            item = self.processes_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.process_rows = []
        
        processes_json = settings.value('processes', '[]')
        processes = json.loads(processes_json) if processes_json else []
        
        if processes:
            for proc in processes:
                self._add_process_row()
                self.process_rows[-1].set_data(proc)
        else:
            self._add_process_row()
        
        self.output_edit.setText(settings.value('output_dir', str(Path.cwd() / "watchdog_builds")))
        self.icon_edit.setText(settings.value('icon', ''))
        self.admin_checkbox.setChecked(settings.value('require_admin', True, type=bool))
        self.scheduler_checkbox.setChecked(settings.value('auto_register', True, type=bool))
        autostart = settings.value('autostart_method', 'Task Scheduler (Recommended)')
        idx = self.autostart_combo.findText(autostart)
        if idx >= 0:
            self.autostart_combo.setCurrentIndex(idx)
        self.uninstaller_checkbox.setChecked(settings.value('build_uninstaller', True, type=bool))
        self.upx_checkbox.setChecked(settings.value('enable_upx', True, type=bool))
        settings.endGroup()
        QMessageBox.information(self, "Profile Loaded", f"Profile '{name}' loaded successfully")

    def _delete_profile(self):
        name = self.profile_combo.currentText()
        if name == 'No saved profiles':
            return
        reply = QMessageBox.question(self, "Confirm Delete", f"Delete profile '{name}'?")
        if reply == QMessageBox.Yes:
            settings = QSettings('WatchdogBuilder', 'Profiles')
            settings.remove(f'/{name}')
            self._load_profiles_list()
            QMessageBox.information(self, "Profile Deleted", f"Profile '{name}' deleted")

    def closeEvent(self, event):
        if hasattr(self, 'worker') and self.worker and self.worker.isRunning():
            if QMessageBox.question(self, "Confirm Exit", "Build in progress. Exit anyway?") == QMessageBox.No:
                event.ignore()
                return
            self.worker.terminate()
        event.accept()


def check_deps():
    missing = []
    for pkg in ['psutil', 'PyInstaller']:
        try:
            __import__(pkg)
        except ImportError:
            missing.append(pkg)
    if missing:
        QMessageBox.critical(None, "Missing Dependencies", 
            "Install required packages:\n" + 
            "\n".join(f"  • {p}" for p in missing) +
            "\n\nRun: pip install " + " ".join(missing))
        return False
    return True


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("WatchdogBuilder")
    if not check_deps():
        sys.exit(1)
    window = WatchdogBuilder()
    window.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()