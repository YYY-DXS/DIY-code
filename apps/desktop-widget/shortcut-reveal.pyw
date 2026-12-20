"""Fast, windowless entry point for the user-facing desktop-widget shortcut.

Healthy instances are revealed immediately. If the host is missing or is a
stale process without a window, hand recovery to launch-cards-reveal.ps1,
which only stops processes owned by this component and rebuilds them.
"""

from __future__ import annotations

import ctypes
import http.client
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path


APP_ROOT = Path(__file__).resolve().parent
RECOVERY_SCRIPT = APP_ROOT / "launch-cards-reveal.ps1"
WIDGET_LOG = APP_ROOT / "widget.log"


def log(message: str) -> None:
    try:
        with WIDGET_LOG.open("a", encoding="utf-8") as handle:
            handle.write(f"[{datetime.now():%H:%M:%S}] [shortcut] {message}\n")
    except OSError:
        pass


def bridge_ready() -> bool:
    connection = None
    try:
        connection = http.client.HTTPConnection("127.0.0.1", 8765, timeout=1.5)
        connection.request("GET", "/state")
        response = connection.getresponse()
        response.read()
        return response.status == 200
    except OSError:
        return False
    finally:
        if connection is not None:
            connection.close()


def host_is_visible() -> bool:
    user32 = ctypes.windll.user32
    user32.FindWindowExW.restype = ctypes.c_void_p
    progman = user32.FindWindowExW(None, None, "Progman", None)
    host = user32.FindWindowExW(progman, None, "LumenDesktopHost", None)
    return bool(host and user32.IsWindowVisible(host))


def foreground_class() -> str:
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    buffer = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(user32.GetForegroundWindow(), buffer, len(buffer))
    return buffer.value


def show_desktop_layer() -> None:
    """Use the same Win+D gesture as the Windows taskbar."""
    if foreground_class() in {"Progman", "WorkerW", "Shell_TrayWnd"}:
        return
    user32 = ctypes.windll.user32
    vk_lwin, vk_d, key_up = 0x5B, 0x44, 0x0002
    user32.keybd_event(vk_lwin, 0, 0, 0)
    user32.keybd_event(vk_d, 0, 0, 0)
    user32.keybd_event(vk_d, 0, key_up, 0)
    user32.keybd_event(vk_lwin, 0, key_up, 0)
    time.sleep(0.15)


def main() -> int:
    try:
        if host_is_visible() and bridge_ready():
            show_desktop_layer()
            return 0

        # Keep the slow, defensive repair path out of the normal click path.
        log("unhealthy instance; handing recovery to PowerShell")
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen(
            [
                str(Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"),
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-WindowStyle",
                "Hidden",
                "-File",
                str(RECOVERY_SCRIPT),
            ],
            cwd=str(APP_ROOT),
            creationflags=creation_flags,
            close_fds=True,
        )
        return 0
    except Exception as exc:
        log(f"entry failed: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
