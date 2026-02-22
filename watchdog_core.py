import os
import subprocess
import json
import datetime
import time
import logging
from pathlib import Path
from typing import Optional, List
import ctypes
from ctypes import wintypes


class MutexError(Exception):
    pass


class CrashLoopProtection:
    def __init__(self, max_crashes: int = 5, window_seconds: int = 60, cooldown_minutes: int = 15):
        self.max_crashes = max_crashes
        self.window_seconds = window_seconds
        self.cooldown_minutes = cooldown_minutes
        self.crash_timestamps: List[datetime.datetime] = []
        self.safe_mode_until: Optional[datetime.datetime] = None

    def can_restart(self) -> tuple[bool, str]:
        now = datetime.datetime.now()
        if self.safe_mode_until and now < self.safe_mode_until:
            remaining = int((self.safe_mode_until - now).total_seconds())
            return False, f"CRASH LOOP PROTECTION (cooldown: {remaining}s)"
        self.crash_timestamps = [ts for ts in self.crash_timestamps if (now - ts).total_seconds() < self.window_seconds]
        if len(self.crash_timestamps) >= self.max_crashes:
            self.safe_mode_until = now + datetime.timedelta(minutes=self.cooldown_minutes)
            return False, f"CRASH LOOP DETECTED! Entering {self.cooldown_minutes}m cooldown"
        return True, ""

    def record_crash(self):
        self.crash_timestamps.append(datetime.datetime.now())

    def is_in_safe_mode(self) -> bool:
        return self.safe_mode_until and datetime.datetime.now() < self.safe_mode_until

    def get_stats(self) -> dict:
        now = datetime.datetime.now()
        recent = len([ts for ts in self.crash_timestamps if (now - ts).total_seconds() < self.window_seconds])
        return {
            'recent_crashes': recent,
            'max_allowed': self.max_crashes,
            'window_seconds': self.window_seconds,
            'in_safe_mode': self.is_in_safe_mode(),
            'safe_mode_until': self.safe_mode_until.isoformat() if self.safe_mode_until else None
        }


class ProcessMutex:
    def __init__(self, name: str):
        self.name = name
        self.handle = None

    def acquire(self) -> bool:
        try:
            kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
            mutex_name = f"Global\\{self.name}"
            self.handle = kernel32.CreateMutexW(None, wintypes.BOOL(False), mutex_name)
            if not self.handle:
                raise MutexError(f"Failed to create mutex: {ctypes.get_last_error()}")
            last_error = kernel32.GetLastError()
            if last_error == 183:
                kernel32.CloseHandle(self.handle)
                self.handle = None
                return False
            return True
        except Exception as e:
            raise MutexError(f"Mutex acquisition failed: {e}")

    def release(self):
        if self.handle:
            try:
                ctypes.windll.kernel32.CloseHandle(self.handle)
            except:
                pass
            self.handle = None

    def __enter__(self):
        if not self.acquire():
            raise MutexError(f"Another instance already running: {self.name}")
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.release()


class WatchdogCore:
    def __init__(self, config_path: Optional[Path] = None):
        self.config_path = config_path
        self.config = {}
        self.logger = None
        self.mutex = None
        self.crash_protection = CrashLoopProtection()
        self.restart_count = 0
        self.start_time = datetime.datetime.now()
        self.last_check = None

    def load_config(self) -> bool:
        if not self.config_path or not self.config_path.exists():
            return False
        try:
            with open(self.config_path, 'r', encoding='utf-8') as f:
                self.config = json.load(f)
            required = ['process_name', 'executable_path']
            if not all(key in self.config for key in required):
                return False
            self.config.setdefault('check_interval', 3)
            self.config.setdefault('min_restart_interval', 5)
            self.config.setdefault('max_crashes', 5)
            self.config.setdefault('crash_window', 60)
            self.config.setdefault('crash_cooldown', 15)
            self.crash_protection = CrashLoopProtection(
                max_crashes=self.config['max_crashes'],
                window_seconds=self.config['crash_window'],
                cooldown_minutes=self.config['crash_cooldown']
            )
            return True
        except:
            return False

    def setup_logging(self, log_path: Optional[Path] = None):
        if not log_path:
            log_path = self.config_path.parent / "watchdog.log" if self.config_path else Path("watchdog.log")
        self.logger = logging.getLogger("WatchdogCore")
        self.logger.setLevel(logging.INFO)
        self.logger.handlers.clear()
        handler = logging.FileHandler(log_path, encoding='utf-8')
        formatter = logging.Formatter('%(asctime)s | %(levelname)-8s | %(message)s', datefmt='%Y-%m-%d %H:%M:%S')
        handler.setFormatter(formatter)
        self.logger.addHandler(handler)

    def acquire_mutex(self) -> bool:
        mutex_name = f"Watchdog_{self.config['process_name'].replace('.', '_').replace(' ', '_')}"
        self.mutex = ProcessMutex(mutex_name)
        try:
            return self.mutex.acquire()
        except MutexError:
            return False

    def release_mutex(self):
        if self.mutex:
            self.mutex.release()

    def is_process_running(self) -> bool:
        try:
            import psutil
            target = self.config['process_name'].lower()
            for proc in psutil.process_iter(['name']):
                try:
                    if proc.info['name'] and proc.info['name'].lower() == target:
                        return True
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    continue
            return False
        except Exception as e:
            if self.logger:
                self.logger.error(f"Process check failed: {e}")
            return False

    def restart_process(self) -> tuple[bool, str]:
        if self.crash_protection.is_in_safe_mode():
            remaining = int((self.crash_protection.safe_mode_until - datetime.datetime.now()).total_seconds())
            msg = f"CRASH LOOP PROTECTION: restart blocked (cooldown: {remaining}s)"
            if self.logger:
                self.logger.warning(msg)
            return False, msg
        can_restart, reason = self.crash_protection.can_restart()
        if not can_restart:
            if self.logger:
                self.logger.critical(reason)
            self.crash_protection.record_crash()
            return False, reason
        exe_path = self.config['executable_path']
        try:
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            proc = subprocess.Popen(
                [exe_path],
                cwd=os.path.dirname(exe_path) or None,
                startupinfo=startupinfo,
                creationflags=subprocess.CREATE_NO_WINDOW
            )
            self.restart_count += 1
            self.crash_protection.record_crash()
            msg = f"Restart #{self.restart_count} successful (PID: {proc.pid})"
            if self.logger:
                self.logger.info(msg)
            return True, msg
        except PermissionError as e:
            msg = f"PERMISSION DENIED: {e} (requires administrator privileges)"
            if self.logger:
                self.logger.error(msg)
            return False, msg
        except Exception as e:
            msg = f"Restart failed: {e}"
            if self.logger:
                self.logger.error(msg)
            return False, msg

    def get_uptime(self) -> str:
        uptime = datetime.datetime.now() - self.start_time
        hours, remainder = divmod(int(uptime.total_seconds()), 3600)
        minutes, seconds = divmod(remainder, 60)
        return f"{hours}h {minutes}m {seconds}s"

    def get_stats(self) -> dict:
        return {
            'uptime': self.get_uptime(),
            'restart_count': self.restart_count,
            'last_check': self.last_check.isoformat() if self.last_check else None,
            'crash_protection': self.crash_protection.get_stats(),
            'process_name': self.config.get('process_name', 'unknown'),
            'is_safe_mode': self.crash_protection.is_in_safe_mode()
        }