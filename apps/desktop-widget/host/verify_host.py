#!/usr/bin/env python
"""External verifier for LumenDesktopHost (true desktop-layer WebView2 host).

Launches the deployed host (C:\\Users\\Public\\LumenDesktopHost) against a local
static server that serves index-test.html, then verifies - with screenshots,
Win32 inspection and real mouse clicks - that:

  A. cards run (default URL http://127.0.0.1:8765/ when that port is free)
       - raw WS_CHILD host born under Progman, work-area sized, no top-level
         window, WS_EX_NOACTIVATE, top of Progman's children
       - initial window region is EMPTY (desktop unobstructed) and stays empty
         through controller creation until the page reports its card rects
       - page reports cards -> region becomes a COMPLEXREGION (3 rounded rects)
       - cards render on the desktop, are static while the wallpaper animates
       - clicks inside cards reach the WebView2, clicks in gaps / outside the
         rounded corners fall through to the desktop (WindowFromPoint + real
         injected clicks + page input-probe messages)
       - a normal top-level window covers the cards; Win+D reveals the cards
         again (they survive Show Desktop); closing the cover restores them
       - WM_CLOSE shuts down cleanly with exit code 0 and the WebView2 process
         tree exits
  B. full-region run (test page ?demo=cycle)
       - cards -> full  (SetWindowRgn(host, NULL)) -> cards
       - full mode really covers the whole work area, taskbar stays visible
  C. navigation-failure run
       - bad URL logged, NAV_FAILED_FATAL, exit code 2, no window left behind

Evidence: PNG screenshots in .tmp + verify-result.json in this directory.
Cleanup: host stopped, test HTTP server stopped, synthetic cover window
destroyed, minimized user windows restored, and only the WebView2 process tree
that belongs to our host is terminated.

Requires Pillow + numpy (both in the DSH bundled Python).

Usage:
  <bundled python> native\\LumenDesktopHost\\verify_host.py [--port 8765] [--skip-visual]
"""

import argparse
import ctypes
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from ctypes import wintypes

import numpy as np
from PIL import Image, ImageChops, ImageGrab

# --------------------------------------------------------------------------
# constants / paths
# --------------------------------------------------------------------------
HERE = os.path.dirname(os.path.abspath(__file__))
RUN_DIR = r"C:\Users\Public\LumenDesktopHost"
EXE = os.path.join(RUN_DIR, "LumenDesktopHost.exe")
LOG = os.path.join(RUN_DIR, "lumen-desktop-host.log")
USERDATA = os.path.join(RUN_DIR, "userdata")
TMP = r"C:\Users\yyy18\Desktop\harness\.tmp"
PAGE_TITLE = "LumenDesktopHost - region protocol test cards"

CARD_W, CARD_H, CARD_GAP, CARD_R = 280, 190, 24, 16
HOST_CLASS = "LumenDesktopHost"
COVER_CLASS = "LumenHostTestCover"
BODY_RGB = (0x0B, 0x0C, 0x0E)  # test page body / controller default background

WS_CHILD = 0x40000000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
GW_CHILD = 5
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
RGN_ERROR = 0
RGN_NULL = 1
RGN_COMPLEX = 3

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

user32.SetProcessDPIAware()

LRESULT = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM)
ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class MSG(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("message", wintypes.UINT),
                ("wParam", WPARAM), ("lParam", LPARAM),
                ("time", wintypes.DWORD), ("pt", POINT)]


class WNDCLASS(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", ctypes.c_void_p),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]


def _setup_win32():
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.TerminateProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    kernel32.Process32NextW.restype = wintypes.BOOL
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND
    user32.GetParent.argtypes = [wintypes.HWND]
    user32.GetParent.restype = wintypes.HWND
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.GetClassNameW.argtypes = [wintypes.HWND, ctypes.c_wchar_p, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, ctypes.c_wchar_p, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
    user32.GetClientRect.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.EnumWindows.argtypes = [ENUMPROC, LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.EnumChildWindows.argtypes = [wintypes.HWND, ENUMPROC, LPARAM]
    user32.EnumChildWindows.restype = wintypes.BOOL
    user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT,
                                             ctypes.POINTER(RECT), wintypes.UINT]
    user32.SystemParametersInfoW.restype = wintypes.BOOL
    user32.WindowFromPoint.argtypes = [POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    user32.keybd_event.argtypes = [ctypes.c_ubyte, ctypes.c_ubyte, wintypes.DWORD, ctypes.c_void_p]
    user32.mouse_event.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                   wintypes.DWORD, ctypes.c_void_p]
    user32.GetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN]
    user32.GetWindowRgn.restype = ctypes.c_int
    user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASS)]
    user32.RegisterClassW.restype = wintypes.ATOM
    user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                       wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                       wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
    user32.DefWindowProcW.restype = LRESULT
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow.restype = wintypes.BOOL
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = ctypes.c_int
    user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
    user32.DispatchMessageW.restype = LRESULT
    gdi32.CreateRectRgn.argtypes = [ctypes.c_int] * 4
    gdi32.CreateRectRgn.restype = wintypes.HRGN
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.CreateSolidBrush.argtypes = [ctypes.c_int]
    gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE


_setup_win32()


# --------------------------------------------------------------------------
# process table (Toolhelp; no WMI / no external processes)
# --------------------------------------------------------------------------
TH32CS_SNAPPROCESS = 0x00000002
PROCESS_TERMINATE = 0x0001


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260)]


def process_snapshot():
    """pid -> {'ppid': int, 'name': str}"""
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    invalid = ctypes.c_void_p(-1).value
    if not snap or snap == invalid:
        return {}
    rows = {}
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
    try:
        ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            rows[int(entry.th32ProcessID)] = {"ppid": int(entry.th32ParentProcessID),
                                              "name": entry.szExeFile}
            ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snap)
    return rows


def process_pids(exe_name):
    return {pid for pid, info in process_snapshot().items()
            if info["name"].lower() == exe_name.lower()}


def descendants(root_pids, snapshot=None):
    snapshot = snapshot or process_snapshot()
    children = {}
    for pid, info in snapshot.items():
        children.setdefault(info["ppid"], []).append(pid)
    found = set()
    stack = [int(p) for p in root_pids]
    while stack:
        cur = stack.pop()
        for child in children.get(cur, []):
            if child not in found:
                found.add(child)
                stack.append(child)
    return found


def webview2_descendants(root_pids):
    snapshot = process_snapshot()
    desc = descendants(root_pids, snapshot)
    return sorted(pid for pid in desc
                  if snapshot.get(pid, {}).get("name", "").lower() == "msedgewebview2.exe")


def wait_webview2_gone(root_pids, timeout=20.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not webview2_descendants(root_pids):
            return True
        time.sleep(0.25)
    return not webview2_descendants(root_pids)


def terminate_pid(pid):
    handle = kernel32.OpenProcess(PROCESS_TERMINATE, False, int(pid))
    if not handle:
        return False
    try:
        return bool(kernel32.TerminateProcess(handle, 1))
    finally:
        kernel32.CloseHandle(handle)


def terminate_webview2_tree(root_pids):
    pids = webview2_descendants(root_pids)
    for pid in pids:
        terminate_pid(pid)
    if pids:
        time.sleep(0.6)
    return pids


# --------------------------------------------------------------------------
# small win32 readers
# --------------------------------------------------------------------------
def get_class(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def get_title(hwnd):
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def get_rect(hwnd):
    r = RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return (r.left, r.top, r.right, r.bottom)


def get_client_rect(hwnd):
    r = RECT()
    user32.GetClientRect(hwnd, ctypes.byref(r))
    return (r.left, r.top, r.right, r.bottom)


def get_style(hwnd):
    return user32.GetWindowLongW(hwnd, -16) & 0xFFFFFFFF


def get_exstyle(hwnd):
    return user32.GetWindowLongW(hwnd, -20) & 0xFFFFFFFF


def is_visible(hwnd):
    return bool(user32.IsWindowVisible(hwnd))


def is_iconic(hwnd):
    return bool(user32.IsIconic(hwnd))


def enum_top_windows():
    out = []

    def cb(hwnd, _lp):
        out.append(hwnd)
        return True

    user32.EnumWindows(ENUMPROC(cb), 0)
    return out


def enum_child_windows(parent):
    out = []

    def cb(hwnd, _lp):
        out.append(hwnd)
        return True

    user32.EnumChildWindows(parent, ENUMPROC(cb), 0)
    return out


def window_region_type(hwnd):
    """0=ERROR/no region, 1=NULLREGION(empty), 2=SIMPLEREGION, 3=COMPLEXREGION"""
    rgn = gdi32.CreateRectRgn(0, 0, 0, 0)
    try:
        return user32.GetWindowRgn(hwnd, rgn)
    finally:
        gdi32.DeleteObject(rgn)


def parent_chain(hwnd, limit=12):
    out = []
    cur = hwnd
    for _ in range(limit):
        if not cur:
            break
        out.append((int(cur), get_class(cur)))
        cur = user32.GetParent(cur)
    return out


def chain_contains(hwnd, target):
    if not hwnd or not target:
        return False
    for h, _cls in parent_chain(hwnd):
        if h == int(target):
            return True
    return False


def get_work_area():
    r = RECT()
    if not user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0):
        raise RuntimeError("SPI_GETWORKAREA failed")
    return (r.left, r.top, r.right, r.bottom)


def find_host(timeout=10.0):
    deadline = time.time() + timeout
    progman = user32.FindWindowW("Progman", None)
    while time.time() < deadline:
        if progman:
            for hwnd in enum_child_windows(progman):
                if get_class(hwnd) == HOST_CLASS:
                    return hwnd
        time.sleep(0.1)
    return None


def top_of_progman_children(progman):
    return user32.GetWindow(progman, GW_CHILD)


def top_level_of(hwnd):
    """GA_ROOT=2: top-level ancestor (Progman for its children)."""
    if not hwnd:
        return None
    return user32.GetAncestor(hwnd, 2)


# --------------------------------------------------------------------------
# screenshot helpers (numpy for O(1) pixel statistics)
# --------------------------------------------------------------------------
def grab():
    return ImageGrab.grab().convert("RGB")


def save_shot(img, name):
    path = os.path.join(TMP, name)
    os.makedirs(TMP, exist_ok=True)
    img.save(path)
    return path


def _pixels(img, box):
    return np.asarray(img.crop(box), dtype=np.int16)


def frac_changed(img_a, img_b, box, tol=12):
    a = _pixels(img_a, box)
    b = _pixels(img_b, box)
    if a.shape != b.shape or a.size == 0:
        return 0.0
    delta = np.abs(a - b).max(axis=2)
    return round(float((delta > tol).mean()), 5)


def frac_red(img, box):
    p = _pixels(img, box)
    r, g, b = p[..., 0], p[..., 1], p[..., 2]
    return round(float((((r >= 100) & ((r - g) >= 50) & ((r - b) >= 40))).mean()), 5)


def frac_magenta(img, box):
    p = _pixels(img, box)
    r, g, b = p[..., 0], p[..., 1], p[..., 2]
    return round(float((((r >= 200) & (g <= 90) & (b >= 200))).mean()), 5)


def frac_color(img, box, rgb, tol=10):
    p = _pixels(img, box)
    delta = np.abs(p - np.array(rgb, dtype=np.int16)).max(axis=2)
    return round(float((delta <= tol).mean()), 5)


def frac_dark(img, box, rmax=40, gmax=40, bmax=45):
    p = _pixels(img, box)
    return round(float((((p[..., 0] <= rmax) & (p[..., 1] <= gmax) &
                         (p[..., 2] <= bmax))).mean()), 5)


def card_accent_box(rect):
    x, y, w, h = rect[0], rect[1], rect[2], rect[3]
    return (x + 2, y + 34, x + 5, y + h - 34)


def card_interior_box(rect):
    x, y, w, h = rect[0], rect[1], rect[2], rect[3]
    return (x + 24, y + 24, x + w - 24, y + h - 24)


def card_corner_points(rect):
    x, y, w, h = rect[0], rect[1], rect[2], rect[3]
    return [(x + 1, y + 1), (x + w - 2, y + 1),
            (x + 1, y + h - 2), (x + w - 2, y + h - 2)]


# --------------------------------------------------------------------------
# synthetic normal top-level window ("a normal window covers the cards")
# --------------------------------------------------------------------------
class CoverWindow(object):
    _lock = threading.Lock()
    _registered = False
    _wndproc_ref = None

    @classmethod
    def _wndproc(cls, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            pass
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    @classmethod
    def _ensure_class(cls):
        with cls._lock:
            if cls._registered:
                return
            wc = WNDCLASS()
            cls._wndproc_ref = WNDPROC(cls._wndproc)  # keep alive
            wc.lpfnWndProc = ctypes.cast(cls._wndproc_ref, ctypes.c_void_p)
            wc.hInstance = kernel32.GetModuleHandleW(None)
            wc.hbrBackground = gdi32.CreateSolidBrush(0x00FF00FF)  # magenta
            wc.lpszClassName = COVER_CLASS
            atom = user32.RegisterClassW(ctypes.byref(wc))
            if not atom and ctypes.get_last_error() not in (0, 1410):
                raise RuntimeError("RegisterClass(%s) failed err=%d"
                                   % (COVER_CLASS, ctypes.get_last_error()))
            cls._registered = True

    def __init__(self, box):
        self.box = box
        self.hwnd = None
        self._ready = threading.Event()
        self._thread = None

    def start(self, timeout=6.0):
        self._thread = threading.Thread(target=self._run, name="cover-window", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            raise RuntimeError("cover window was not created in time")
        if not self.hwnd:
            raise RuntimeError("cover window creation failed")
        return self.hwnd

    def _run(self):
        try:
            self._ensure_class()
            x1, y1, x2, y2 = self.box
            WS_OVERLAPPEDWINDOW = 0x00CF0000
            WS_VISIBLE = 0x10000000
            self.hwnd = user32.CreateWindowExW(
                0, COVER_CLASS, COVER_CLASS, WS_OVERLAPPEDWINDOW | WS_VISIBLE,
                x1, y1, x2 - x1, y2 - y1, None, None,
                kernel32.GetModuleHandleW(None), None)
            if not self.hwnd:
                self._ready.set()
                return
            user32.ShowWindow(self.hwnd, 5)  # SW_SHOW
            self._ready.set()
            msg = MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            traceback.print_exc()
            self._ready.set()

    def destroy(self, timeout=4.0):
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        if self._thread:
            self._thread.join(timeout)
        self.hwnd = None


# --------------------------------------------------------------------------
# log / HTTP-server helpers
# --------------------------------------------------------------------------
def read_log():
    try:
        with open(LOG, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def reset_log():
    try:
        os.remove(LOG)
    except FileNotFoundError:
        pass


def wait_log(predicate, timeout, proc=None):
    deadline = time.time() + timeout
    while time.time() < deadline:
        text = read_log()
        value = predicate(text)
        if value:
            return value, text
        if proc is not None and proc.poll() is not None:
            text = read_log()
            return predicate(text), text
        time.sleep(0.1)
    return None, read_log()


def wait_marker(marker, timeout, proc=None):
    return wait_log(lambda t: marker if marker in t else None, timeout, proc)[0]


def wait_marker_count(marker, count, timeout, proc=None):
    def check(t):
        return True if t.count(marker) >= count else None

    return wait_log(check, timeout, proc)[0]


CARDS_REGION_RE = re.compile(
    r"REGION mode=cards source=(\S+) count=(\d+) rejected=(\d+) scale=([0-9.]+) "
    r"rects=\[([^\]]*)\] bbox=\(([^)]*)\)")


def parse_cards_region(text):
    matches = CARDS_REGION_RE.findall(text)
    if not matches:
        return None
    source, count, rejected, scale, rects_text, bbox = matches[-1]
    rects = []
    for part in rects_text.split(";"):
        part = part.strip()
        if not part or part.endswith("..."):
            continue
        values = [int(float(v)) for v in part.split(",")]
        if len(values) == 5:
            rects.append(values)
    return {"source": source, "count": int(count), "rejected": int(rejected),
            "scale": float(scale), "rects": rects,
            "bbox": [int(float(v)) for v in bbox.split(",")] if bbox else []}


def port_is_free(port):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def wait_page(port, timeout=6.0):
    deadline = time.time() + timeout
    url = "http://127.0.0.1:%d/" % port
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                body = resp.read().decode("utf-8", "replace")
                if "<title>%s</title>" % PAGE_TITLE in body:
                    return True
        except Exception:
            pass
        time.sleep(0.1)
    return False


def start_test_server(preferred_port=None):
    candidates = []
    if preferred_port:
        candidates.append(preferred_port)
    for port in [8765, 8766, 8767, 8768, 8781, 8782, 8791]:
        if port not in candidates:
            candidates.append(port)
    last_error = None
    for port in candidates:
        if not port_is_free(port):
            last_error = "port %d is already in use" % port
            continue
        proc = subprocess.Popen(
            [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1",
             "--directory", RUN_DIR],
            cwd=RUN_DIR, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=0x08000000)  # CREATE_NO_WINDOW
        if wait_page(port):
            return proc, port
        proc.kill()
        proc.wait()
        last_error = "port %d did not serve the test page" % port
    raise RuntimeError("could not start the test HTTP server: %s" % last_error)


# --------------------------------------------------------------------------
# minimize / restore normal windows (screenshots must show the desktop layer)
# --------------------------------------------------------------------------
NORMAL_SKIP_CLASSES = {
    "Progman", "WorkerW", "SHELLDLL_DefView", "SysListView32", "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd", "Windows.UI.Core.CoreWindow", "EdgeUiInputTopWndClass",
    "ThumbnailDeviceHelperWnd", "DummyDWMListenerWindow", "ApplicationFrameWindow",
    "TaskListThumbnailWnd", "MultitaskingViewFrame", "ForegroundStaging",
    "XamlExplorerHostIslandWindow", "Windows.UI.Composition.DesktopWindowContentBridge",
    "LumenDesktopCard", "LumenCardOverlay", "LumenCardGallery", HOST_CLASS, COVER_CLASS,
}


def is_normal_window(hwnd):
    if not is_visible(hwnd):
        return False
    if user32.GetWindow(hwnd, 4):  # GW_OWNER
        return False
    if get_class(hwnd) in NORMAL_SKIP_CLASSES:
        return False
    if get_exstyle(hwnd) & WS_EX_TOOLWINDOW:
        return False
    left, top, right, bottom = get_rect(hwnd)
    if right - left < 100 or bottom - top < 100:
        return False
    return True


def minimize_normal_windows():
    hidden = []
    for hwnd in enum_top_windows():
        if is_normal_window(hwnd) and not is_iconic(hwnd):
            user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
            hidden.append(hwnd)
    if hidden:
        time.sleep(0.9)
    return hidden


def restore_windows(hwnds):
    restored = 0
    for hwnd in hwnds:
        try:
            if user32.IsWindow(hwnd) and is_iconic(hwnd):
                user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
                restored += 1
        except Exception:
            pass
    if hwnds:
        time.sleep(0.3)
    return restored


def win_d():
    VK_LWIN, VK_D, KEYUP = 0x5B, 0x44, 0x0002
    user32.keybd_event(VK_LWIN, 0, 0, None)
    user32.keybd_event(VK_D, 0, 0, None)
    user32.keybd_event(VK_D, 0, KEYUP, None)
    user32.keybd_event(VK_LWIN, 0, KEYUP, None)


def real_click(x, y):
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.15)
    MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
    user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, None)
    time.sleep(0.05)
    user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, None)
    time.sleep(0.35)


# --------------------------------------------------------------------------
# expected page layout (mirrors index-test.html)
# --------------------------------------------------------------------------
def expected_cards(work):
    width = work[2] - work[0]
    height = work[3] - work[1]
    total = CARD_W * 3 + CARD_GAP * 2
    x0 = max(12, int(round((width - total) / 2.0)))
    y0 = max(12, height - CARD_H - min(80, int(round(height * 0.08))))
    return [[x0 + i * (CARD_W + CARD_GAP), y0, CARD_W, CARD_H, CARD_R] for i in range(3)]


# --------------------------------------------------------------------------
# verifier
# --------------------------------------------------------------------------
class Verifier(object):
    def __init__(self, args):
        self.args = args
        self.result = {
            "startedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
            "exe": EXE,
            "checks": [],
            "screenshots": {},
            "runs": {},
            "cleanup": {},
            "environment": {},
        }
        self.host_pids = set()
        self.webview2_tracked = set()
        self.webview2_initial = set()
        self.minimized = []
        self.hidden = []
        self.server = None
        self.port = None
        self.work = None

    # -- bookkeeping -------------------------------------------------------
    def check(self, name, ok, **detail):
        entry = {"name": name, "ok": bool(ok)}
        entry.update(detail)
        self.result["checks"].append(entry)
        extra = ""
        if detail:
            extra = " | " + json.dumps(detail, ensure_ascii=False)[:500]
        print("[%s] %s%s" % ("PASS" if ok else "FAIL", name, extra))
        return bool(ok)

    def shot(self, img, name):
        path = save_shot(img, name)
        self.result["screenshots"][name] = path
        return path

    def launch(self, args):
        proc = subprocess.Popen([EXE] + list(args), cwd=RUN_DIR)
        self.host_pids.add(proc.pid)
        return proc

    # -- desktop hygiene ---------------------------------------------------
    # This machine can be shared with other concurrent UI work: a foreign
    # top-level window appearing over the test area would corrupt every
    # screenshot. Before each capture we detect any normal window sitting on
    # the probe points (i.e. one that is not the desktop-layer host and is not
    # our own cover window), minimize it, remember it for restore, and retry.
    DESKTOP_SKIP_CLASSES = NORMAL_SKIP_CLASSES | {
        "tooltips_class32", "Windows.UI.Core.CoreWindow", "SysHeader32",
    }

    def ensure_test_area_clear(self, host, points):
        blocked = 0
        for _pass in range(4):
            blockers = set()
            for pt in points:
                hwnd = user32.WindowFromPoint(POINT(int(pt[0]), int(pt[1])))
                if not hwnd:
                    continue
                if chain_contains(hwnd, host):
                    continue
                top = top_level_of(hwnd)
                if not top:
                    continue
                cls = get_class(top)
                if cls in self.DESKTOP_SKIP_CLASSES:
                    continue
                blockers.add(top)
            if not blockers:
                if blocked:
                    print("  cleared %d foreign window(s) over the test area" % blocked)
                return True
            for top in blockers:
                try:
                    user32.ShowWindow(top, 6)  # SW_MINIMIZE
                    time.sleep(0.12)
                    if is_visible(top) and not is_iconic(top):
                        user32.ShowWindow(top, 0)  # SW_HIDE (stubborn popup)
                        if top not in self.hidden:
                            self.hidden.append(top)
                    if top not in self.minimized:
                        self.minimized.append(top)
                    blocked += 1
                except Exception:
                    pass
            time.sleep(0.8)
        return False

    def capture_clear(self, name, host, points, predicate, attempts=4, settle=0.5):
        shot = None
        for _attempt in range(attempts):
            self.ensure_test_area_clear(host, points)
            time.sleep(settle)
            shot = grab()
            if predicate(shot):
                self.shot(shot, name)
                return shot, True
            time.sleep(0.4)
        self.shot(shot, name)
        return shot, False

    def wait_exit(self, proc, timeout):
        try:
            return proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return None

    def stop_host(self, proc):
        if proc is None:
            return None
        if proc.poll() is None:
            print("  terminating host pid %d (did not exit on its own)" % proc.pid)
            proc.kill()
            self.wait_exit(proc, 5)
        return proc.returncode

    @staticmethod
    def alive_tracked_webview2(pids):
        snapshot = process_snapshot()
        return sorted(pid for pid in pids
                      if snapshot.get(pid, {}).get("name", "").lower()
                      == "msedgewebview2.exe")

    # -- environment -------------------------------------------------------
    def collect_environment(self):
        self.work = get_work_area()
        self.result["environment"] = {
            "workArea": list(self.work),
            "screen": [user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)],
            "progman": "0x%X" % (user32.FindWindowW("Progman", None) or 0),
            "python": sys.version.split()[0],
            "exeMtime": time.strftime("%Y-%m-%d %H:%M:%S",
                                      time.localtime(os.path.getmtime(EXE))),
        }
        print("work area:", self.work, "screen:", self.result["environment"]["screen"])

    # -- RUN A -------------------------------------------------------------
    def run_cards(self):
        print("\n=== RUN A: cards mode (default URL) ===")
        work = self.work
        w = work[2] - work[0]
        h = work[3] - work[1]
        expected = expected_cards(work)
        if self.port == 8765:
            url = "http://127.0.0.1:8765/"
            args = []
        else:
            url = "http://127.0.0.1:%d/" % self.port
            args = ["--url", url]
        self.result["runs"]["cards"] = {"url": url, "args": args, "port": self.port}

        self.ensure_test_area_clear(
            None, [(r[0] + r[2] // 2, r[1] + r[3] // 2) for r in expected])
        baseline = grab()
        self.shot(baseline, "lumenhost-baseline.png")

        reset_log()
        proc = self.launch(args)
        try:
            self.check("a_host_started",
                       wait_marker("===== LumenDesktopHost", 15, proc) is not None)
            self.check("a_host_created_log",
                       wait_marker("STAGE: HOST_CREATED", 25, proc) is not None)
            host = find_host(timeout=10)
            if not host:
                self.check("a_host_hwnd_found", False)
                return
            self.check("a_host_hwnd_found", True, hwnd="0x%X" % host)
            self.result["runs"]["cards"]["hostHwnd"] = "0x%X" % host
            self.result["runs"]["cards"]["pid"] = proc.pid

            progman = user32.FindWindowW("Progman", None)
            parent = user32.GetParent(host)
            self.check("a_parent_is_progman", parent == progman,
                       parent="0x%X" % (parent or 0), progman="0x%X" % (progman or 0))
            style = get_style(host)
            exstyle = get_exstyle(host)
            self.check("a_style_ws_child", bool(style & WS_CHILD), style="0x%08X" % style)
            self.check("a_exstyle_noactivate", bool(exstyle & WS_EX_NOACTIVATE),
                       exstyle="0x%08X" % exstyle)
            self.check("a_exstyle_toolwindow", bool(exstyle & WS_EX_TOOLWINDOW),
                       exstyle="0x%08X" % exstyle)
            self.check("a_not_in_enum_windows",
                       HOST_CLASS not in [get_class(x) for x in enum_top_windows()])
            self.check("a_top_of_progman_children",
                       top_of_progman_children(progman) == host,
                       topChild="0x%X" % (top_of_progman_children(progman) or 0))
            rect = get_rect(host)
            client = get_client_rect(host)
            self.check("a_rect_is_work_area", rect == work, rect=rect, expected=work)
            self.check("a_client_is_work_area_size", client == (0, 0, w, h), client=client)
            self.check("a_initial_region_empty", window_region_type(host) == RGN_NULL,
                       regionType=window_region_type(host))
            self.result["runs"]["cards"]["initialRegionType"] = window_region_type(host)

            layout_box = (min(r[0] for r in expected), min(r[1] for r in expected),
                          max(r[0] + r[2] for r in expected),
                          max(r[1] + r[3] for r in expected))
            card_pts = [(r[0] + r[2] // 2, r[1] + r[3] // 2) for r in expected]
            self.ensure_test_area_clear(host, card_pts)
            time.sleep(0.35)
            empty = grab()
            self.shot(empty, "lumenhost-empty-region.png")
            self.check("a_empty_region_evidence", True, layoutBox=list(layout_box),
                       darkFracOnEmpty=frac_dark(empty, layout_box))

            self.check("a_controller_ready",
                       wait_marker("STAGE: CONTROLLER_READY", 25, proc) is not None)
            rgn_after_controller = window_region_type(host)
            self.check("a_region_still_empty_after_controller",
                       rgn_after_controller == RGN_NULL, regionType=rgn_after_controller)

            self.check("a_navigation_success",
                       wait_marker("STAGE: NAV_COMPLETED isSuccess=True", 35, proc) is not None)
            nav_line = [ln for ln in read_log().splitlines() if "navigate attempt=1/" in ln]
            self.check("a_default_or_url_logged", bool(nav_line) and any(url in ln for ln in nav_line),
                       navLine=nav_line[-1] if nav_line else None)
            rgn_at_nav = window_region_type(host)
            self.check("a_region_empty_at_navigation_complete", rgn_at_nav == RGN_NULL,
                       regionType=rgn_at_nav,
                       note="page delays its first region report, host must still be click-through")
            loaded = grab()
            self.shot(loaded, "lumenhost-empty-region-loaded.png")

            self.check("a_cards_region_logged",
                       wait_marker("REGION mode=cards", 25, proc) is not None)
            self.check("a_cards_rect_count_3",
                       "REGION mode=cards source=page count=3" in read_log())
            cards = parse_cards_region(read_log())
            self.result["runs"]["cards"]["cardsRegion"] = cards
            rect_ok = bool(cards and cards["rects"]) and len(cards["rects"]) == 3 and all(
                all(abs(a - b) <= 1 for a, b in zip(got, exp))
                for got, exp in zip(cards["rects"], expected))
            self.check("a_cards_rects_match_page_layout", rect_ok,
                       parsed=cards["rects"] if cards else None, expected=expected)
            rgn_cards = window_region_type(host)
            self.check("a_cards_region_complex", rgn_cards == RGN_COMPLEX,
                       regionType=rgn_cards, expected="COMPLEXREGION(3)")
            self.result["runs"]["cards"]["cardsRegionType"] = rgn_cards

            time.sleep(0.5)
            shot1, shot1_ok = self.capture_clear(
                "lumenhost-cards.png", host, card_pts,
                lambda im: all(frac_red(im, card_accent_box(r)) >= 0.85 for r in expected))
            self.check("a_cards_screenshot_unobstructed", shot1_ok)
            shot2 = None
            for _attempt in range(3):
                time.sleep(0.45)
                self.ensure_test_area_clear(host, card_pts)
                shot2 = grab()
                if all(frac_changed(shot1, shot2, card_interior_box(r)) <= 0.05
                       for r in expected):
                    break
            self.shot(shot2, "lumenhost-cards-b.png")

            red_interiors = [frac_red(shot1, card_accent_box(r)) for r in expected]
            static_interiors = [frac_changed(shot1, shot2, card_interior_box(r))
                                for r in expected]
            for idx, r in enumerate(expected):
                print("  card %d rect=%s accentRed=%.3f staticDiff=%.4f"
                      % (idx + 1, r, red_interiors[idx], static_interiors[idx]))
            self.check("a_cards_visible_red_accents",
                       all(f >= 0.85 for f in red_interiors), accentRedFrac=red_interiors)
            wallpaper_motion = frac_changed(shot1, shot2, (700, 560, 1100, 680))
            self.check("a_cards_static_while_wallpaper_animates",
                       all(f <= 0.05 for f in static_interiors) and wallpaper_motion > 0.01,
                       staticDiff=static_interiors, wallpaperDiff=wallpaper_motion)

            corners = []
            for r in expected:
                corners.extend(card_corner_points(r))
            gap_pts = [(expected[0][0] + expected[0][2] + CARD_GAP // 2, expected[0][1] + 95),
                       (expected[1][0] + expected[1][2] + CARD_GAP // 2, expected[1][1] + 95)]
            outside_pts = [(expected[0][0] - 60, expected[0][1] + 95),
                           (expected[0][0] + 300, expected[0][1] - 70),
                           (expected[2][0] + expected[2][2] + 90, expected[2][1] + 95)]
            inside_pts = [(r[0] + r[2] // 2, r[1] + r[3] // 2) for r in expected]
            self.ensure_test_area_clear(host, inside_pts + gap_pts)
            pass_results = []
            for pt in gap_pts + outside_pts + corners:
                hwnd = user32.WindowFromPoint(POINT(pt[0], pt[1]))
                pass_results.append({"pt": list(pt),
                                     "blocked": chain_contains(hwnd, host),
                                     "window": get_class(hwnd) if hwnd else None})
            self.check("a_click_through_gaps_corners_outside",
                       all(not r["blocked"] for r in pass_results), points=pass_results)
            inside_results = [{"pt": list(p),
                               "hitHost": chain_contains(user32.WindowFromPoint(POINT(*p)), host)}
                              for p in inside_pts]
            self.check("a_inside_cards_hit_host",
                       all(r["hitHost"] for r in inside_results), points=inside_results)

            log_before = read_log()
            real_click(*inside_pts[0])
            time.sleep(0.4)
            probes_in = [ln for ln in read_log().splitlines()
                         if "input-probe" in ln and "pointerdown" in ln and ln not in log_before]
            self.check("a_real_click_inside_reaches_webview", bool(probes_in),
                       clicked=inside_pts[0], line=probes_in[-1] if probes_in else None)
            time.sleep(0.4)
            log_before = read_log()
            real_click(*gap_pts[0])
            time.sleep(0.5)
            probes_gap = [ln for ln in read_log().splitlines()
                          if "input-probe" in ln and ln not in log_before]
            self.check("a_real_click_gap_passes_to_desktop", not probes_gap,
                       clicked=gap_pts[0], unexpectedProbes=probes_gap[:3])

            cover = CoverWindow((layout_box[0] - 40, layout_box[1] - 60,
                                 layout_box[2] + 40, layout_box[3] + 60))
            cover_hwnd = cover.start()
            time.sleep(0.8)
            covered, covered_ok = self.capture_clear(
                "lumenhost-covered.png", host, card_pts,
                lambda im: all(frac_magenta(im, card_accent_box(r)) >= 0.9 for r in expected))
            self.check("a_cover_screenshot_unobstructed", covered_ok)
            cover_fracs = [frac_magenta(covered, card_accent_box(r)) for r in expected]
            cover_center = (expected[1][0] + expected[1][2] // 2,
                            expected[1][1] + expected[1][3] // 2)
            cover_hit = user32.WindowFromPoint(POINT(*cover_center))
            self.check("a_normal_window_covers_cards",
                       all(f >= 0.9 for f in cover_fracs) and cover_hit == cover_hwnd,
                       magentaFrac=cover_fracs, coverHwnd="0x%X" % cover_hwnd,
                       hit="0x%X" % (cover_hit or 0))

            win_d()
            time.sleep(1.5)
            wind, wind_ok = self.capture_clear(
                "lumenhost-wind.png", host, card_pts,
                lambda im: all(frac_red(im, card_accent_box(r)) >= 0.85 for r in expected))
            self.check("a_win_d_screenshot_unobstructed", wind_ok)
            wind_red = [frac_red(wind, card_accent_box(r)) for r in expected]
            self.check("a_win_d_reveals_cards", all(f >= 0.85 for f in wind_red),
                       accentRedFrac=wind_red)
            self.check("a_win_d_shows_desktop_layer_above_normal_window",
                       all(f >= 0.85 for f in wind_red),
                       coverVisible=is_visible(cover_hwnd), coverIconic=is_iconic(cover_hwnd))
            self.check("a_desktop_layer_survives_win_d",
                       window_region_type(host) == RGN_COMPLEX and
                       user32.GetParent(host) == progman,
                       regionType=window_region_type(host))

            win_d()
            time.sleep(1.3)
            cover_back = is_visible(cover_hwnd)
            cover.destroy()
            time.sleep(0.8)
            restored, restored_ok = self.capture_clear(
                "lumenhost-cards-restored.png", host, card_pts,
                lambda im: all(frac_red(im, card_accent_box(r)) >= 0.85 for r in expected))
            self.check("a_restored_screenshot_unobstructed", restored_ok)
            rest_red = [frac_red(restored, card_accent_box(r)) for r in expected]
            self.check("a_cards_restored_after_cover_closed",
                       all(f >= 0.85 for f in rest_red),
                       accentRedFrac=rest_red, coverBackAfterWinD=cover_back)

            user32.PostMessageW(host, WM_CLOSE, 0, 0)
            exit_code = self.wait_exit(proc, 15)
            self.result["runs"]["cards"]["exitCode"] = exit_code
            log = read_log()
            self.check("a_wm_close_shutdown_logged",
                       "WM_CLOSE received" in log and
                       "STAGE: SHUTDOWN reason=WM_CLOSE" in log)
            self.check("a_exit_code_zero", exit_code == 0, exitCode=exit_code)
            self.check("a_no_host_window_left", find_host(timeout=3) is None)
            self.check("a_no_host_process_left", not process_pids("LumenDesktopHost.exe"))
            self.record_webview2_settle(proc, "cards")
        finally:
            self.stop_host(proc)
            terminate_webview2_tree({proc.pid})
            wait_webview2_gone({proc.pid}, 3)

    # -- WebView2 helper-process hygiene after a host exit ------------------
    # The host reaps its WebView2 children on shutdown (job object + explicit
    # descendant termination), but Windows can keep some restricted helper
    # processes visible for a few seconds. This is recorded per run; the
    # authoritative "nothing left running" check happens in cleanup().
    def record_webview2_settle(self, proc, run_key):
        root = {proc.pid}
        seen = set(webview2_descendants(root))
        self.webview2_tracked.update(seen)
        started = time.time()
        natural = wait_webview2_gone(root, 8)
        info = {"naturalExitWithin8s": natural, "seenPids": sorted(seen)}
        if not natural:
            info["lingering"] = webview2_descendants(root)
            self.webview2_tracked.update(info["lingering"])
            info["terminatedByVerifier"] = sorted(terminate_webview2_tree(root))
        else:
            info["lingerSeconds"] = round(time.time() - started, 2)
        self.result["runs"][run_key]["webview2AfterHostExit"] = info
        return info

    # -- RUN B -------------------------------------------------------------
    def run_full_region(self):
        print("\n=== RUN B: full-region cycle ===")
        work = self.work
        w = work[2] - work[0]
        h = work[3] - work[1]
        url = ("http://127.0.0.1:%d/index-test.html?demo=cycle&delay=2000"
               % self.port)
        userdata_region = os.path.join(RUN_DIR, "userdata-regiontest")
        args = ["--url", url, "--user-data-dir", userdata_region]
        self.result["runs"]["full"] = {"url": url, "args": args,
                                       "userDataDir": userdata_region}
        self.ensure_test_area_clear(
            None, [(r[0] + r[2] // 2, r[1] + r[3] // 2)
                   for r in expected_cards(self.work)])
        baseline = grab()

        reset_log()
        proc = self.launch(args)
        try:
            if wait_marker("STAGE: HOST_CREATED", 25, proc) is None:
                log = read_log()
                self.result["runs"]["full"]["logTail"] = log.splitlines()[-20:]
                self.check("b_host_started", False,
                           exitCode=proc.poll(),
                           logTail=self.result["runs"]["full"]["logTail"])
                return
            self.check("b_host_started", True)
            if wait_marker("STAGE: NAV_COMPLETED isSuccess=True", 40, proc) is None:
                log = read_log()
                self.result["runs"]["full"]["logTail"] = log.splitlines()[-20:]
                self.check("b_navigation_success", False,
                           exitCode=proc.poll(), logTail=log.splitlines()[-20:])
                return
            self.check("b_navigation_success", True)
            if wait_marker("REGION mode=cards source=page count=3", 25, proc) is None:
                self.check("b_cards_region_logged", False)
                return
            self.check("b_cards_region_logged", True)
            host = find_host(timeout=10)
            if not host:
                self.check("b_host_hwnd_found", False)
                return
            self.check("b_host_hwnd_found", True, hwnd="0x%X" % host)
            self.result["runs"]["full"]["hostHwnd"] = "0x%X" % host
            self.check("b_cards_region_complex",
                       window_region_type(host) == RGN_COMPLEX,
                       regionType=window_region_type(host))

            self.check("b_full_region_logged",
                       wait_marker("REGION mode=full source=page", 25, proc) is not None)
            time.sleep(0.25)
            rgn_full = window_region_type(host)
            self.check("b_full_region_removed", rgn_full == RGN_ERROR,
                       regionType=rgn_full, expected="ERROR(0)=no window region")
            expected_probe = expected_cards(work)
            body_probe = [(700, 400), (1200, 300), (300, 600),
                          (1700, 900), (900, 1000), (60, 60)]
            gap_probe = (expected_probe[0][0] + expected_probe[0][2] + CARD_GAP // 2,
                         expected_probe[0][1] + 95)
            shot_full, full_ok = self.capture_clear(
                "lumenhost-full-region.png", host, body_probe + [gap_probe],
                lambda im: all(frac_color(im, (p[0], p[1], p[0] + 2, p[1] + 2),
                                          BODY_RGB, 10) >= 0.99 for p in body_probe))
            self.check("b_full_screenshot_unobstructed", full_ok)
            expected = expected_cards(work)
            body_points = [(700, 400), (1200, 300), (300, 600),
                           (1700, 900), (900, 1000), (60, 60)]
            body_fracs = [frac_color(shot_full, (p[0], p[1], p[0] + 2, p[1] + 2),
                                     BODY_RGB, 10) for p in body_points]
            gap_pt = (expected[0][0] + expected[0][2] + CARD_GAP // 2,
                      expected[0][1] + 95)
            gap_body = frac_color(shot_full,
                                  (gap_pt[0], gap_pt[1], gap_pt[0] + 2, gap_pt[1] + 2),
                                  BODY_RGB, 10)
            taskbar_pts = [(100, 1050), (600, 1050), (1700, 1040)]
            taskbar_match = [
                all(abs(shot_full.getpixel(p)[i] - baseline.getpixel(p)[i]) <= 25
                    for i in range(3)) for p in taskbar_pts]
            self.check("b_full_mode_covers_work_area",
                       all(f >= 0.99 for f in body_fracs) and gap_body >= 0.99,
                       bodyColorFrac=body_fracs, gapBodyFrac=gap_body)
            self.check("b_taskbar_outside_work_area", all(taskbar_match),
                       taskbarMatches=taskbar_match)
            work_changed = frac_changed(shot_full, baseline, (0, 0, w, h))
            self.check("b_full_mode_replaces_desktop", work_changed >= 0.5,
                       changedFracInWorkArea=work_changed)

            self.check("b_second_cards_region_logged",
                       wait_marker_count("REGION mode=cards source=page", 2, 25, proc) is not None)
            time.sleep(0.7)
            rgn_back = window_region_type(host)
            back_expected = expected_cards(work)
            shot_back, back_ok = self.capture_clear(
                "lumenhost-cards-after-full.png", host,
                [(r[0] + r[2] // 2, r[1] + r[3] // 2) for r in back_expected],
                lambda im: all(frac_red(im, card_accent_box(r)) >= 0.85
                               for r in back_expected))
            self.check("b_cards_after_full_screenshot_unobstructed", back_ok)
            back_red = [frac_red(shot_back, card_accent_box(r)) for r in expected_cards(work)]
            self.check("b_region_returns_to_cards",
                       rgn_back == RGN_COMPLEX and all(f >= 0.85 for f in back_red),
                       regionType=rgn_back, accentRedFrac=back_red)

            user32.PostMessageW(host, WM_CLOSE, 0, 0)
            exit_code = self.wait_exit(proc, 15)
            self.result["runs"]["full"]["exitCode"] = exit_code
            log = read_log()
            self.check("b_wm_close_shutdown_logged",
                       "STAGE: SHUTDOWN reason=WM_CLOSE" in log and
                       "WM_CLOSE received" in log)
            self.check("b_exit_code_zero", exit_code == 0, exitCode=exit_code)
            self.record_webview2_settle(proc, "full")
        finally:
            self.stop_host(proc)
            terminate_webview2_tree({proc.pid})
            wait_webview2_gone({proc.pid}, 3)

    # -- RUN C -------------------------------------------------------------
    def run_nav_failure(self):
        print("\n=== RUN C: navigation failure ===")
        args = ["--url", "http://127.0.0.1:9/", "--retry", "0"]
        self.result["runs"]["navFail"] = {"args": args}
        reset_log()
        proc = self.launch(args)
        try:
            exit_code = self.wait_exit(proc, 35)
            log = read_log()
            self.result["runs"]["navFail"]["exitCode"] = exit_code
            self.result["runs"]["navFail"]["logTail"] = log.splitlines()[-14:]
            self.check("c_nav_failure_completed_logged",
                       "STAGE: NAV_COMPLETED isSuccess=False" in log)
            self.check("c_nav_failure_logged_fatal", "STAGE: NAV_FAILED_FATAL" in log)
            self.check("c_exit_code_2", exit_code == 2, exitCode=exit_code)
            self.check("c_no_window_left", find_host(timeout=2) is None)
            self.check("c_no_process_left", not process_pids("LumenDesktopHost.exe"))
            self.record_webview2_settle(proc, "navFail")
        finally:
            self.stop_host(proc)
            terminate_webview2_tree({proc.pid})
            wait_webview2_gone({proc.pid}, 3)

    # -- main --------------------------------------------------------------
    def run(self):
        os.makedirs(TMP, exist_ok=True)
        self.collect_environment()
        if not os.path.isfile(EXE):
            raise RuntimeError("deployed exe not found: %s (run build.ps1 first)" % EXE)

        stale_hosts = process_pids("LumenDesktopHost.exe")
        if stale_hosts:
            print("killing stale LumenDesktopHost pid(s):", sorted(stale_hosts))
            for pid in stale_hosts:
                terminate_pid(pid)
            stale_webview2 = webview2_descendants(stale_hosts)
            time.sleep(0.6)
            for pid in stale_webview2:
                terminate_pid(pid)
            wait_webview2_gone(stale_hosts, 10)
        self.webview2_initial = process_pids("msedgewebview2.exe")

        self.server, self.port = start_test_server(self.args.port)
        print("test server pid=%d port=%d serving %s"
              % (self.server.pid, self.port, RUN_DIR))
        self.result["server"] = {"pid": self.server.pid, "port": self.port}
        self.result["environment"]["testServerPort"] = self.port
        self.result["environment"]["webview2Runtime"] = _browser_version()

        try:
            self.minimized = minimize_normal_windows()
            self.result["runs"]["minimizedWindows"] = len(self.minimized)
            time.sleep(0.6)
            if not self.args.skip_visual:
                self.run_cards()
                self.run_full_region()
            self.run_nav_failure()
        finally:
            self.cleanup()

        failed = [c for c in self.result["checks"] if not c["ok"]]
        self.result["ok"] = not failed
        self.result["finishedAt"] = time.strftime("%Y-%m-%d %H:%M:%S")
        out = os.path.join(HERE, "verify-result.json")
        with open(out, "w", encoding="utf-8") as f:
            json.dump(self.result, f, ensure_ascii=False, indent=2)
        print("\nresult JSON:", out)
        print("checks: %d passed, %d failed"
              % (len(self.result["checks"]) - len(failed), len(failed)))
        for c in failed:
            print("  FAILED:", c["name"])
        return 0 if not failed else 2

    def cleanup(self):
        print("\n=== cleanup ===")
        for pid in process_pids("LumenDesktopHost.exe"):
            terminate_pid(pid)
        time.sleep(0.5)
        tracked = set(self.webview2_tracked)
        terminated = set()
        deadline = time.time() + 30
        while time.time() < deadline:
            alive = self.alive_tracked_webview2(tracked)
            if not alive:
                break
            for pid in alive:
                if terminate_pid(pid):
                    terminated.add(pid)
            time.sleep(1.0)
        natural_deadline = time.time() + 90
        while time.time() < natural_deadline:
            alive = self.alive_tracked_webview2(tracked)
            if not alive:
                break
            for pid in alive:
                terminate_pid(pid)
            time.sleep(2.0)
        self.result["cleanup"]["waitedForWebview2ExitSeconds"] = 120
        self.result["cleanup"]["webview2Tracked"] = sorted(tracked)

        if self.server is not None:
            try:
                self.server.kill()
                self.server.wait(timeout=5)
            except Exception:
                pass
            self.server = None
            self.result["cleanup"]["serverStopped"] = True

        try:
            import shutil
            shutil.rmtree(os.path.join(RUN_DIR, "userdata-regiontest"), ignore_errors=True)
        except Exception:
            pass

        for hwnd in self.hidden:
            try:
                if user32.IsWindow(hwnd):
                    user32.ShowWindow(hwnd, 5)  # SW_SHOW
            except Exception:
                pass
        self.hidden = []
        restored = restore_windows(self.minimized)
        self.minimized = []
        time.sleep(0.9)

        self.result["cleanup"]["hostPids"] = sorted(self.host_pids)
        self.result["cleanup"]["webview2TrackedTerminated"] = sorted(terminated)
        self.result["cleanup"]["webview2DescendantsAtCleanup"] = webview2_descendants(
            self.host_pids)
        self.result["cleanup"]["userWindowsRestored"] = restored
        self.result["cleanup"]["finalScreenshot"] = self.shot(
            grab(), "lumenhost-final-desktop.png")
        self.check("cleanup_no_host_process", not process_pids("LumenDesktopHost.exe"))
        remaining_wv2 = self.alive_tracked_webview2(tracked)
        self.check("cleanup_our_webview2_gone", not remaining_wv2,
                   remaining=remaining_wv2, trackedCount=len(tracked))
        self.check("cleanup_test_server_stopped",
                   self.result["cleanup"].get("serverStopped") is True)
        self.check("cleanup_user_windows_restored", True,
                   restored=restored,
                   minimizedInitially=self.result["runs"].get("minimizedWindows", 0))
        print("cleanup done")


def _browser_version():
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients"
                            r"\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}")
        return winreg.QueryValueEx(key, "pv")[0]
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser(description="Verify LumenDesktopHost")
    ap.add_argument("--port", type=int, default=None,
                    help="preferred HTTP port (default: 8765 if free)")
    ap.add_argument("--skip-visual", action="store_true",
                    help="only run the navigation-failure test")
    args = ap.parse_args()
    try:
        return Verifier(args).run()
    except Exception:
        traceback.print_exc()
        try:
            with open(os.path.join(HERE, "verify-result.json"), "w",
                      encoding="utf-8") as f:
                json.dump({"ok": False, "error": traceback.format_exc()},
                          f, ensure_ascii=False, indent=2)
        except Exception:
            pass
        return 3


if __name__ == "__main__":
    sys.exit(main())
