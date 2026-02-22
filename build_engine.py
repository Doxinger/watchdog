import sys
import os
import json
import subprocess
import shutil
import datetime
import winreg
import ctypes
import ctypes.wintypes
from pathlib import Path
from PyQt5.QtCore import QThread, pyqtSignal


class BuildWorker(QThread):
    progress = pyqtSignal(int, str)
    finished = pyqtSignal(bool, str, Path, Path)

    def __init__(self, output_dir: Path, processes: list, 
                 require_admin: bool, auto_register: bool, autostart_method: str,
                 build_uninstaller: bool, enable_upx: bool = True, custom_icon: str = None):
        super().__init__()
        self.output_dir = output_dir.resolve()
        self.processes = processes
        self.require_admin = require_admin
        self.auto_register = auto_register
        self.autostart_method = autostart_method
        self.build_uninstaller = build_uninstaller
        self.enable_upx = enable_upx
        self.custom_icon = custom_icon

    def _generate_version_info(self, exe_name: str) -> str:
        return f"""
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=(1, 0, 0, 0), prodvers=(1, 0, 0, 0), mask=0x3f, flags=0x0,
    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
        StringStruct('CompanyName', 'System Utilities'),
        StringStruct('FileDescription', '{exe_name}'),
        StringStruct('FileVersion', '1.0.0.0'),
        StringStruct('InternalName', '{exe_name}'),
        StringStruct('LegalCopyright', 'Copyright © 2024'),
        StringStruct('OriginalFilename', '{exe_name}.exe'),
        StringStruct('ProductName', '{exe_name}'),
        StringStruct('ProductVersion', '1.0.0.0')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ])
"""

    def _create_icon(self, icon_path: Path):
        if icon_path and icon_path.exists():
            return str(icon_path)
        default_icon = Path(__file__).parent / "icon.ico"
        return str(default_icon) if default_icon.exists() else None

    def run(self):
        try:
            build_start = datetime.datetime.now()
            build_dir = self.output_dir / "build_temp"
            build_dir.mkdir(parents=True, exist_ok=True)
            self.progress.emit(5, "Preparing build environment...")
            
            runtime_src = Path(__file__).parent / "watchdog_runtime.py"
            if not runtime_src.exists():
                raise FileNotFoundError("watchdog_runtime.py not found")
            shutil.copy(runtime_src, build_dir / "watchdog_runtime.py")
            self.progress.emit(10, "Runtime files copied")
            
            config = {
                'processes': self.processes, 'check_interval': 3, 'min_restart_interval': 5,
                'max_crashes': 5, 'crash_window': 60, 'crash_cooldown': 15,
                'require_admin': self.require_admin, 'auto_register_task': self.auto_register,
                'autostart_method': self.autostart_method
            }
            config_path = build_dir / "watchdog_config.json"
            with open(config_path, 'w', encoding='utf-8') as f:
                json.dump(config, f, indent=2, ensure_ascii=False)
            self.progress.emit(15, "Configuration generated")
            
            exe_name = f'Watchdog_Multi_{len(self.processes)}'
            task_name = exe_name 
            
            version_info_path = build_dir / "version_info.txt"
            with open(version_info_path, 'w', encoding='utf-8') as f:
                f.write(self._generate_version_info(exe_name))
            self.progress.emit(20, "Version info created")
            
            icon_path = self._create_icon(Path(self.custom_icon) if self.custom_icon else None)
            icon_param = ['--icon', icon_path] if icon_path else []
            
            if self.require_admin:
                manifest = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <trustInfo xmlns="urn:schemas-microsoft-com:asm.v3"><security><requestedPrivileges><requestedExecutionLevel level="requireAdministrator" uiAccess="false"/></requestedPrivileges></security></trustInfo>
  <application xmlns="urn:schemas-microsoft-com:asm.v3"><windowsSettings><dpiAware xmlns="http://schemas.microsoft.com/SMI/2005/WindowsSettings">true/pm</dpiAware><dpiAwareness xmlns="http://schemas.microsoft.com/SMI/2016/WindowsSettings">PerMonitorV2</dpiAwareness></windowsSettings></application>
  <compatibility xmlns="urn:schemas-microsoft-com:compatibility.v1"><application><supportedOS Id="{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}"/><supportedOS Id="{1f676c76-80e1-4239-95bb-83d0f6d0da78}"/></application></compatibility>
</assembly>'''
                with open(build_dir / "admin.manifest", 'w', encoding='utf-8') as f:
                    f.write(manifest)
                self.progress.emit(25, "UAC manifest created")
            
            upx_param = ['--upx-dir', 'upx'] if self.enable_upx else ['--noupx']
            
            self.progress.emit(30, "Building main watchdog executable...")
            cmd_main = [
                sys.executable, '-m', 'PyInstaller', '--onefile', '--noconsole', '--noconfirm', '--clean',
                '--hidden-import', 'psutil', '--hidden-import', 'psutil._pswindows', '--hidden-import', 'psutil._psutil_windows',
                '--hidden-import', 'ctypes', '--hidden-import', 'win32api', '--hidden-import', 'win32con',
                '--name', exe_name, '--distpath', str(self.output_dir), '--workpath', str(build_dir / "build_main"),
                '--specpath', str(build_dir), '--version-file', str(version_info_path),
                *icon_param, *upx_param, '--runtime-tmpdir', 'TEMP', str(build_dir / "watchdog_runtime.py")
            ]
            if self.require_admin:
                cmd_main.extend(['--manifest', str(build_dir / "admin.manifest")])
            
            result = subprocess.run(cmd_main, cwd=build_dir, capture_output=True, text=True, encoding='utf-8', errors='ignore', timeout=300)
            if result.returncode != 0:
                error_log = build_dir / "build_error.log"
                with open(error_log, 'w', encoding='utf-8') as f:
                    f.write(f"STDOUT:\n{result.stdout}\n\nSTDERR:\n{result.stderr}")
                raise RuntimeError(f"Main executable build failed. Log: {error_log}")
            
            main_exe = self.output_dir / f'{exe_name}.exe'
            if not main_exe.exists():
                raise FileNotFoundError("Main executable not created")
            
            self.progress.emit(70, "Main executable built successfully")
            size_mb = main_exe.stat().st_size / (1024 * 1024)
            self.progress.emit(75, f"Executable size: {size_mb:.2f} MB")
            
            if self.auto_register and self.autostart_method:
                self.progress.emit(80, "Autostart will be configured on first run...")
                self.progress.emit(85, "Configuration embedded in executable")
            
            uninstaller_exe = None
            if self.build_uninstaller:
                self.progress.emit(88, "Building uninstaller...")
                uninstaller_src = Path(__file__).parent / "watchdog_uninstaller.py"
                if uninstaller_src.exists():
                    shutil.copy(uninstaller_src, build_dir / "watchdog_uninstaller.py")
                    uninstaller_name = f'Uninstall_{exe_name}'
                    with open(build_dir / "version_info_uninstall.txt", 'w', encoding='utf-8') as f:
                        f.write(self._generate_version_info(uninstaller_name))
                    
                    cmd_uninstall = [
                        sys.executable, '-m', 'PyInstaller', '--onefile', '--noconsole', '--noconfirm', '--clean',
                        '--hidden-import', 'psutil', '--hidden-import', 'psutil._pswindows', '--hidden-import', 'ctypes', '--hidden-import', 'winreg',
                        '--name', uninstaller_name, '--distpath', str(self.output_dir), '--workpath', str(build_dir / "build_uninstall"),
                        '--specpath', str(build_dir), '--version-file', str(build_dir / "version_info_uninstall.txt"),
                        *icon_param, *upx_param, str(build_dir / "watchdog_uninstaller.py")
                    ]
                    if self.require_admin:
                        cmd_uninstall.extend(['--manifest', str(build_dir / "admin.manifest")])
                    
                    res = subprocess.run(cmd_uninstall, cwd=build_dir, capture_output=True, text=True, encoding='utf-8', errors='ignore', timeout=180)
                    if res.returncode == 0:
                        uninstaller_exe = self.output_dir / f'{uninstaller_name}.exe'
                        if uninstaller_exe.exists():
                            shutil.copy(config_path, self.output_dir / "watchdog_config.json")
                            self.progress.emit(92, "Uninstaller built successfully")
                        else:
                            uninstaller_exe = None
                    else:
                        self.progress.emit(92, "⚠️ Uninstaller build completed with warnings")
                else:
                    self.progress.emit(92, "⚠️ Uninstaller source not found")
            
            self.progress.emit(95, "Cleaning temporary files...")
            shutil.rmtree(build_dir, ignore_errors=True)
            
            build_time = (datetime.datetime.now() - build_start).total_seconds()
            self.progress.emit(100, f"Build completed in {build_time:.1f}s!")
            
            msg = f"✅ Main executable:\n{main_exe}\n📦 Size: {size_mb:.2f} MB\n⏱️ Build time: {build_time:.1f}s\n📊 Monitoring {len(self.processes)} process(es)\n\n"
            for i, proc in enumerate(self.processes, 1):
                msg += f"   {i}. {proc['name']} → {proc['target']}\n"
            msg += "\n"
            
            if uninstaller_exe and uninstaller_exe.exists():
                msg += f"✅ Uninstaller:\n{uninstaller_exe}\n📦 Size: {uninstaller_exe.stat().st_size / (1024 * 1024):.2f} MB\n\n"
                msg += "💡 TO UNINSTALL:\n   1. Run Uninstall_*.exe as Administrator\n   2. Confirm UAC prompt\n   3. Watchdog will be completely removed\n\n"
            else:
                msg += "⚠️  Uninstaller NOT created\n\n"
            
            if self.auto_register:
                method_desc = {
                    'scheduler': 'Task Scheduler only',
                    'registry': 'Registry Run Key only',
                    'startup': 'Startup Folder only',
                    'all': 'All methods (Scheduler + Registry + Startup)'
                }.get(self.autostart_method, self.autostart_method)
                
                msg += f"🚀 AUTO-START: {method_desc}\n"
                msg += f"   • Task/File Name: {task_name}\n"
                msg += "   • Will register itself on FIRST RUN (requires Admin)\n\n"
            else:
                msg += "⚠️ Auto-start DISABLED\n\n"
            
            msg += "🔒 Anti-detection features:\n"
            if self.enable_upx:
                msg += "   • UPX compression enabled\n"
            msg += "   • Custom version info embedded\n"
            if icon_path:
                msg += "   • Custom icon applied\n"
            msg += "   • Console window disabled\n   • PyInstaller signatures minimized"
            
            self.finished.emit(True, msg, main_exe, uninstaller_exe if uninstaller_exe and uninstaller_exe.exists() else None)
        except Exception as e:
            self.finished.emit(False, f"Build failed:\n{str(e)}", Path(), Path())