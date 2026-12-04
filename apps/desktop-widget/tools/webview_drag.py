#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""WebView2 真桌面层的拖动/吸附自动验证。

针对 LumenDesktopHost + web/ 新架构：
- 从 host 日志的最后一个 REGION 行读取 8 个卡片矩形（页面顺序）
- 用 SendInput 拖动指定卡片；新版使用智能判定线，脚本报告最终保存位置
- 按住 Alt 时不吸附
- 默认松手后再拖回原位（Alt 自由落点），不改变用户版面

用法：
  python tools\webview_drag.py --card balance --x 1160 --y 520
  python tools\webview_drag.py --card weather --x 1200 --y 600 --alt
  python tools\webview_drag.py --list
  python tools\webview_drag.py --check-only

只依赖 Python 标准库；不需要 Pillow。
"""
from __future__ import annotations

import argparse
import ctypes
import json
import re
import sys
import time
import urllib.request
from ctypes import wintypes as wt
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
HOST_LOG = Path(r"C:\Users\Public\LumenDesktopHost\lumen-desktop-host.log")
BRIDGE = "http://127.0.0.1:8765"
ORDER = ["weather", "balance", "system", "volume", "music", "battery", "calendar", "add"]
SPAN = {"weather": (1, 2), "balance": (1, 1), "system": (1, 2),
        "volume": (1, 2), "music": (2, 1), "battery": (1, 1), "calendar": (1, 1)}

u = ctypes.windll.user32
u.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
u.mouse_event.argtypes = [wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, ctypes.c_size_t]
u.keybd_event.argtypes = [wt.BYTE, wt.BYTE, wt.DWORD, ctypes.c_size_t]
u.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]


def _post_json(path: str, payload=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(BRIDGE + path, data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as response:
        return json.load(response)


def get_layout():
    return _post_json("/layout")


def post_layout(layout):
    payload = dict(layout)
    payload["saved"] = True
    _post_json("/layout", payload)


def read_rects():
    """返回 {key: (x,y,w,h)}，来自 host 日志最后一条 cards REGION。"""
    if not HOST_LOG.exists():
        raise SystemExit(f"找不到 host 日志：{HOST_LOG}")
    text = HOST_LOG.read_text(encoding="utf-8", errors="replace")
    matches = re.findall(r"REGION mode=cards[^\n]*rects=\[([^\]]*)\]", text)
    if not matches:
        raise SystemExit("host 日志里还没有 REGION cards 行；确认宿主与前端已启动。")
    parts = [p for p in matches[-1].split(";") if p.strip()]
    rects = []
    for part in parts:
        x, y, w, h, *_ = [int(v) for v in part.split(",")]
        rects.append((x, y, w, h))
    return {key: rect for key, rect in zip(ORDER, rects)}


def check_foreground(card_rect):
    """桌面被普通窗口盖住时拒绝操作，避免点到别的窗口。"""
    x, y, w, h = card_rect
    hit = u.WindowFromPoint(wt.POINT(x + w // 2, y + h // 2))
    if not hit:
        return False
    buf = ctypes.create_unicode_buffer(128)
    u.GetClassNameW(hit, buf, 128)
    allowed = {
        "Progman", "WorkerW", "SHELLDLL_DefView",
        "LumenDesktopHost", "Chrome_WidgetWin_0", "Chrome_WidgetWin_1",
        "Chrome_RenderWidgetHostHWND", "Intermediate D3D Window",
    }
    return buf.value not in allowed


def move(x, y, steps=1, delay=0.012):
    pt = wt.POINT()
    u.GetCursorPos(ctypes.byref(pt))
    sx, sy = pt.x, pt.y
    for i in range(1, steps + 1):
        u.SetCursorPos(int(sx + (x - sx) * i / steps),
                       int(sy + (y - sy) * i / steps))
        time.sleep(delay)


def drag(card, target, alt=False):
    rects = read_rects()
    if card not in rects:
        raise SystemExit(f"未知卡片：{card}")
    x, y, w, h = rects[card]
    if check_foreground(rects[card]):
        raise SystemExit("卡片被普通窗口覆盖；请先回到桌面再运行。")
    start = (x + w // 2, y + h // 2)
    u.SetCursorPos(*start)
    time.sleep(0.15)
    u.mouse_event(0x0002, 0, 0, 0, 0)  # down
    if alt:
        u.keybd_event(0x12, 0, 0, 0)
    time.sleep(0.12)
    move(target[0], target[1], steps=24)
    time.sleep(0.15)
    u.mouse_event(0x0004, 0, 0, 0, 0)  # up
    if alt:
        u.keybd_event(0x12, 0, 2, 0)
    time.sleep(0.8)
    return start


def snap_value(value, span):
    # Kept for callers importing the old helper; the current UI uses smart
    # alignment guides instead of a fixed 40/20px step.
    step = 40 if span == (1, 1) else 20
    return round(value / step) * step


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--card", default="balance", choices=[k for k in ORDER if k != "add"])
    parser.add_argument("--x", type=int, default=None)
    parser.add_argument("--y", type=int, default=None)
    parser.add_argument("--alt", action="store_true", help="按住 Alt，自由落点")
    parser.add_argument("--no-restore", action="store_true", help="不要拖回原位")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args(argv)

    if args.list:
        for key, rect in read_rects().items():
            print(f"{key:9s} x={rect[0]:4d} y={rect[1]:4d} w={rect[2]:3d} h={rect[3]:3d}")
        return 0
    if args.check_only:
        ok = True
        for key, rect in read_rects().items():
            covered = check_foreground(rect)
            print(f"{key:9s} covered={covered}")
            ok = ok and not covered
        return 0 if ok else 3

    before = get_layout()
    rects = read_rects()
    x, y, w, h = rects[args.card]
    target = (args.x if args.x is not None else x + w // 2,
              args.y if args.y is not None else y + h // 2)
    print(f"drag {args.card}: center=({x + w // 2},{y + h // 2}) -> {target} alt={args.alt}")
    start = drag(args.card, target, alt=args.alt)

    after = get_layout()
    pos = (after.get("positions") or {}).get(args.card)
    print("saved position:", pos)
    if pos:
        print("alignment: smart guides active; positions are the final rendered values")

    if not args.no_restore:
        time.sleep(0.3)
        drag(args.card, start, alt=True)
        restored = (get_layout().get("positions") or {}).get(args.card)
        print("restored:", restored)
        # 尽力恢复布局文件中的原始值
        try:
            post_layout(before)
        except Exception as exc:
            print("layout restore warning:", exc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
