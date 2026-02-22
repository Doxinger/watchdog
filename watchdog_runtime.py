import sys
import os
import json
import time
import datetime
import subprocess
import ctypes
import ctypes.wintypes
import winreg
import shutil
from pathlib import Path

def is_admin():
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except:
        return False

def run_as_admin():
    executable = sys.executable if not getattr(sys, 'frozen', False) else sys.argv[0]
    try:
        ctypes.windll.shell32.ShellExecuteW(None, "runas", executable, None, None, 1)
        sys.exit(0)
    except Exception:
        sys.exit(1)

def get_startup_folder_path():
    csidl_startup = 7
    shell32 = ctypes.windll.shell32
    buf = ctypes.create_unicode_buffer(ctypes.wintypes.MAX_PATH)
    shell32.SHGetFolderPathW(None, csidl_startup, None, 0, buf)
    return Path(buf.value)

def get_common_startup_folder_path():
    csidl_common_startup = 23
    shell32 = ctypes.windll.shell32
    buf = ctypes.create_unicode_buffer(ctypes.wintypes.MAX_PATH)
    shell32.SHGetFolderPathW(None, csidl_common_startup, None, 0, buf)
    return Path(buf.value)

class CrashLoopProtection:
    def __init__(self, max_crashes=5, window_seconds=60, cooldown_minutes=15):
        self.max_crashes = max_crashes
        self.window_seconds = window_seconds
        self.cooldown_minutes = cooldown_minutes
        self.crash_timestamps = {}
        self.safe_mode_until = {}

    def can_restart(self, name):
        now = datetime.datetime.now()
        if name in self.safe_mode_until and now < self.safe_mode_until[name]:
            return False, f"COOLDOWN ({int((self.safe_mode_until[name]-now).total_seconds())}s)"
        if name not in self.crash_timestamps:
            self.crash_timestamps[name] = []
        self.crash_timestamps[name] = [ts for ts in self.crash_timestamps[name] if (now-ts).total_seconds() < self.window_seconds]
        if len(self.crash_timestamps[name]) >= self.max_crashes:
            self.safe_mode_until[name] = now + datetime.timedelta(minutes=self.cooldown_minutes)
            return False, "CRASH LOOP DETECTED"
        return True, ""

    def record(self, name):
        if name not in self.crash_timestamps:
            self.crash_timestamps[name] = []
        self.crash_timestamps[name].append(datetime.datetime.now())

    def is_safe(self, name):
        return name in self.safe_mode_until and datetime.datetime.now() < self.safe_mode_until[name]

class ProcessMutex:
    def __init__(self, name):
        self.name = f"Global\\{name}"
        self.handle = None

    def acquire(self):
        try:
            k = ctypes.WinDLL('kernel32', use_last_error=True)
            self.handle = k.CreateMutexW(None, False, self.name)
            if not self.handle or k.GetLastError() == 183:
                if self.handle:
                    k.CloseHandle(self.handle)
                self.handle = None
                return False
            return True
        except:
            return False

    def release(self):
        if self.handle:
            try:
                ctypes.windll.kernel32.CloseHandle(self.handle)
            except:
                pass
            self.handle = None

class AutoStartManager:
    def __init__(self, task_name, exe_path, require_admin, method):
        self.task_name = task_name
        self.exe_path = str(exe_path)
        self.require_admin = require_admin
        self.method = method

    def register_all(self, logger):
        if not self.method or self.method == 'none':
            return
        logger.info(f"Registering autostart via: {self.method}")
        if self.method in ['scheduler', 'all']:
            self._register_task(logger)
        if self.method in ['registry', 'all']:
            self._register_registry(logger)
        if self.method in ['startup', 'all']:
            self._register_startup_folder(logger)

    def _register_task(self, logger):
        try:
            result = subprocess.run(['schtasks', '/query', '/tn', self.task_name], capture_output=True, timeout=5)
            if result.returncode == 0:
                logger.info(f"Task '{self.task_name}' already exists.")
                return
            safe_path = self.exe_path.replace('"', '`"')
            level = 'Highest' if self.require_admin else 'Limited'
            script = f"""
            $action = New-ScheduledTaskAction -Execute "{safe_path}"
            $trigger = New-ScheduledTaskTrigger -AtLogOn
            $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\\$env:USERNAME" -LogonType Interactive -RunLevel {level}
            $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew
            Register-ScheduledTask -TaskName "{self.task_name}" -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
            """
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0
            res = subprocess.run(
                ['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden', '-Command', script],
                capture_output=True, text=True, timeout=30, startupinfo=si, creationflags=subprocess.CREATE_NO_WINDOW
            )
            if res.returncode == 0:
                logger.info(f"Task Scheduler: Registered '{self.task_name}'")
            else:
                logger.warning(f"Task Scheduler Failed: {res.stderr[:100]}")
        except Exception as e:
            logger.error(f"Task Scheduler Error: {e}")

    def _register_registry(self, logger):
        try:
            try:
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Run', 0, winreg.KEY_SET_VALUE)
                winreg.SetValueEx(key, self.task_name, 0, winreg.REG_SZ, self.exe_path)
                winreg.CloseKey(key)
                logger.info(f"Registry (HKCU): Added '{self.task_name}'")
                return
            except PermissionError:
                pass
            if self.require_admin:
                try:
                    key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'Software\Microsoft\Windows\CurrentVersion\Run', 0, winreg.KEY_SET_VALUE)
                    winreg.SetValueEx(key, self.task_name, 0, winreg.REG_SZ, self.exe_path)
                    winreg.CloseKey(key)
                    logger.info(f"Registry (HKLM): Added '{self.task_name}'")
                except Exception as e:
                    logger.warning(f"Registry (HKLM) Failed: {e}")
        except Exception as e:
            logger.error(f"Registry Error: {e}")

    def _register_startup_folder(self, logger):
        try:
            target_dir = get_startup_folder_path()
            target_file = target_dir / f"{self.task_name}.exe"
            if not target_file.exists():
                shutil.copy2(self.exe_path, target_file)
                logger.info(f"Startup Folder (User): Copied to {target_file}")
            else:
                logger.info(f"Startup Folder (User): Already exists")
            return
        except Exception:
            pass
        if self.require_admin:
            try:
                target_dir = get_common_startup_folder_path()
                target_file = target_dir / f"{self.task_name}.exe"
                if not target_file.exists():
                    shutil.copy2(self.exe_path, target_file)
                    logger.info(f"Startup Folder (All Users): Copied to {target_file}")
            except Exception as e:
                logger.warning(f"Startup Folder (All Users) Failed: {e}")

def setup_logging(path):
    import logging
    log = logging.getLogger("Watchdog")
    log.setLevel(logging.INFO)
    log.handlers.clear()
    h = logging.FileHandler(path, encoding='utf-8')
    h.setFormatter(logging.Formatter('%(asctime)s | %(levelname)-8s | %(message)s', datefmt='%Y-%m-%d %H:%M:%S'))
    log.addHandler(h)
    return log

def is_running(name):
    try:
        import psutil
        t = name.lower()
        return any(p.info['name'] and p.info['name'].lower() == t for p in psutil.process_iter(['name']) if p.info['name'])
    except:
        return False

def restart_target(path, logger):
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        p = subprocess.Popen([path], cwd=os.path.dirname(path) or None, startupinfo=si, creationflags=subprocess.CREATE_NO_WINDOW)
        return True, f"PID:{p.pid}"
    except Exception as e:
        if logger:
            logger.error(str(e))
        return False, str(e)

def main():
    app_dir = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).parent
    cfg_path = app_dir / "watchdog_config.json"
    if not cfg_path.exists():
        print(f"Config not found: {cfg_path}", file=sys.stderr)
        sys.exit(1)
    
    try:
        with open(cfg_path, 'r', encoding='utf-8') as f:
            cfg = json.load(f)
    except Exception as e:
        print(f"Invalid config: {e}", file=sys.stderr)
        sys.exit(1)

    procs = cfg.get('processes', [])
    if not procs:
        if 'process_name' in cfg:
            procs = [{'name': cfg['process_name'], 'target': cfg.get('executable_path','')}]
        else:
            print("No processes defined", file=sys.stderr)
            sys.exit(1)

    logger = setup_logging(app_dir / "watchdog.log")
    logger.info("="*50)
    logger.info(f"WATCHDOG STARTED | Processes: {len(procs)}")
    logger.info(f"Admin: {'YES' if is_admin() else 'NO'}")
    for i, p in enumerate(procs, 1):
        logger.info(f"  {i}. {p['name']} -> {p['target']}")

    task_name = f"Watchdog_Multi_{len(procs)}"
    
    if cfg.get('auto_register_task') and cfg.get('autostart_method'):
        if not is_admin():
            logger.warning("No admin rights, requesting UAC...")
            run_as_admin()
        
        if is_admin():
            logger.info(f"Registering task: {task_name}")
            manager = AutoStartManager(task_name, Path(sys.executable), cfg.get('require_admin', True), cfg.get('autostart_method'))
            manager.register_all(logger)

    mutex = ProcessMutex(task_name)
    if not mutex.acquire():
        logger.critical("Instance already running")
        sys.exit(1)
    logger.info("Mutex acquired")

    protector = CrashLoopProtection(cfg.get('max_crashes',5), cfg.get('crash_window',60), cfg.get('crash_cooldown',15))
    restarts = {p['name']: 0 for p in procs}
    start_time = datetime.datetime.now()

    try:
        while True:
            for p in procs:
                if not is_running(p['name']):
                    logger.warning(f"Missing: {p['name']}")
                    if protector.is_safe(p['name']):
                        logger.warning(f"Safe mode active for {p['name']}")
                    else:
                        ok, msg = restart_target(p['target'], logger)
                        if ok:
                            restarts[p['name']] += 1
                            protector.record(p['name'])
                            logger.info(f"Restarted {p['name']} (#{restarts[p['name']]})")
                        elif "PERMISSION" in msg.upper() and not is_admin():
                            logger.critical("Permission denied, requesting UAC...")
                            time.sleep(3)
                            run_as_admin()
            time.sleep(cfg.get('check_interval', 3))
    except KeyboardInterrupt:
        logger.info("Stop requested")
    except Exception as e:
        logger.critical(f"Fatal: {e}", exc_info=True)
    finally:
        mutex.release()
        uptime = datetime.datetime.now() - start_time
        logger.info(f"Terminated | Uptime: {uptime} | Total Restarts: {sum(restarts.values())}")

if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:
        print(f"FATAL: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        sys.exit(1)