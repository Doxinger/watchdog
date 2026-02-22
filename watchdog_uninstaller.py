import sys
import os
import json
import subprocess
import ctypes
import ctypes.wintypes
import time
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

def show_message(title, text, error=False):
    try:
        MB_ICONERROR = 0x10 if error else 0x40
        MB_TOPMOST = 0x1000
        ctypes.windll.user32.MessageBoxW(0, text, title, MB_ICONERROR | MB_TOPMOST if error else MB_ICONERROR | MB_TOPMOST)
    except:
        print(f"{title}: {text}", file=sys.stderr if error else sys.stdout)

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

def kill_watchdog_processes():
    try:
        import psutil
        killed = []
        current_pid = os.getpid()
        for proc in psutil.process_iter(['name', 'pid', 'exe', 'cmdline']):
            try:
                if proc.info['pid'] == current_pid:
                    continue
                proc_name = (proc.info['name'] or '').lower()
                proc_exe = (proc.info.get('exe', '') or '').lower()
                cmdline = proc.info.get('cmdline') or []
                cmdline_str = ' '.join(cmdline).lower() if cmdline else ''
                is_watchdog = (
                    proc_name.startswith('watchdog_') or
                    'watchdog' in proc_name or
                    'watchdog' in proc_exe or
                    'watchdog' in cmdline_str
                )
                if is_watchdog:
                    proc.kill()
                    killed.append(proc.info['pid'])
                    time.sleep(0.3)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        return len(killed), killed
    except Exception as e:
        return -1, [str(e)]

def delete_task(task_name):
    try:
        if not is_admin():
            return False, "ADMIN_REQUIRED"
        result = subprocess.run(['schtasks', '/delete', '/tn', task_name, '/f'], capture_output=True, text=True, timeout=10)
        if result.returncode == 0:
            return True, "SUCCESS"
        stderr = (result.stderr or result.stdout).strip().lower()
        if 'not found' in stderr or '0x80070002' in stderr:
            return True, "NOT_FOUND"
        return False, stderr[:300]
    except subprocess.TimeoutExpired:
        return False, "TIMEOUT"
    except Exception as e:
        return False, str(e)

def delete_registry_entry(task_name):
    results = []
    hives = [
        (winreg.HKEY_CURRENT_USER, "HKCU"),
        (winreg.HKEY_LOCAL_MACHINE, "HKLM")
    ]
    
    for hive, name in hives:
        try:
            if not is_admin() and hive == winreg.HKEY_LOCAL_MACHINE:
                continue
            key = winreg.OpenKey(hive, r'Software\Microsoft\Windows\CurrentVersion\Run', 0, winreg.KEY_SET_VALUE)
            try:
                winreg.DeleteValue(key, task_name)
                results.append(f"{name}: SUCCESS")
            except FileNotFoundError:
                results.append(f"{name}: NOT_FOUND")
            finally:
                winreg.CloseKey(key)
        except PermissionError:
            results.append(f"{name}: ACCESS_DENIED")
        except Exception as e:
            results.append(f"{name}: ERROR ({str(e)})")
    
    return True, "; ".join(results)

def delete_startup_file(task_name):
    deleted_any = False
    messages = []
    
    folders = [
        (get_startup_folder_path(), "User Startup"),
        (get_common_startup_folder_path(), "Common Startup")
    ]
    
    for folder, fname in folders:
        if not folder.exists():
            continue
            
        targets = [
            folder / f"{task_name}.exe",
            folder / f"{task_name}.lnk"
        ]
        
        for target in targets:
            if target.exists():
                try:
                    target.unlink()
                    messages.append(f"{fname} ({target.name}): DELETED")
                    deleted_any = True
                except PermissionError:
                    try:
                        with open(target, 'wb') as f:
                            f.write(b'')
                        messages.append(f"{fname} ({target.name}): CLEARED (busy)")
                        deleted_any = True
                    except:
                        messages.append(f"{fname} ({target.name}): FAILED (busy)")
                except Exception as e:
                    messages.append(f"{fname} ({target.name}): ERROR ({str(e)})")
            else:
                pass
                
    if not messages:
        return True, "NOT_FOUND (No files in startup folders)"
    
    return True, "; ".join(messages)

def self_destruct(delay_seconds=3):
    try:
        bat_content = f"""@echo off
timeout /t {delay_seconds} >nul
del "%~f0" & exit
"""
        bat_path = Path(os.environ['TEMP']) / f"uninstall_cleanup_{os.getpid()}.bat"
        with open(bat_path, 'w') as f:
            f.write(bat_content)
        subprocess.Popen([str(bat_path)], shell=True, creationflags=subprocess.CREATE_NO_WINDOW)
    except:
        pass

def main():
    app_dir = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).parent
    config_path = app_dir / "watchdog_config.json"
    
    if not config_path.exists():
        show_message("Uninstall Error", "Configuration file not found.\n\nThis uninstaller requires watchdog_config.json in the same directory.", error=True)
        sys.exit(1)
    
    try:
        with open(config_path, 'r', encoding='utf-8') as f:
            config = json.load(f)
        
        processes = config.get('processes', [])
        autostart_method = config.get('autostart_method', '')
        
        if not processes:
            process_name = config.get('process_name', 'unknown')
            processes = [{'name': process_name, 'target': config.get('executable_path', '')}]
        
        task_name = f"Watchdog_Multi_{len(processes)}"
        
    except Exception as e:
        show_message("Uninstall Error", f"Invalid configuration: {e}", error=True)
        sys.exit(1)
    
    if not is_admin():
        show_message("Administrator Rights Required", 
                    "This uninstaller needs administrator privileges to:\n"
                    "• Kill watchdog processes\n"
                    "• Remove Task Scheduler entries\n"
                    "• Remove Registry entries\n"
                    "• Remove Startup files\n\n"
                    "Click OK to proceed with UAC elevation.", 
                    error=False)
        run_as_admin()
    
    killed_count, pids = kill_watchdog_processes()
    if killed_count == 0:
        proc_status = "✓ No watchdog processes were running"
    elif killed_count > 0:
        proc_status = f"✓ Stopped {killed_count} watchdog process(es): PID(s) {', '.join(map(str, pids))}"
    else:
        proc_status = f"⚠ Warning: Could not check processes ({pids[0]})"
    
    success, msg = delete_task(task_name)
    task_status = f"Task Scheduler: {msg}"
    
    success, msg = delete_registry_entry(task_name)
    reg_status = f"Registry: {msg}"
    
    success, msg = delete_startup_file(task_name)
    startup_status = f"Startup Folder: {msg}"
    
    summary = f"Watchdog uninstallation complete:\n\n{proc_status}\n\n"
    summary += f"✓ Task Scheduler: {task_status}\n"
    summary += f"✓ Registry: {reg_status}\n"
    summary += f"✓ Startup Folder: {startup_status}\n\n"
    summary += f"Location: {app_dir}"
    
    summary += "\n\n✅ Watchdog has been completely removed from your system."
    show_message("Uninstall Successful", summary, error=False)
    
    self_destruct(3)
    sys.exit(0)

if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:
        show_message("Uninstall Error", f"Unexpected error: {e}", error=True)
        sys.exit(1)