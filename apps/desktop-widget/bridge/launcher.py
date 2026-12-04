#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""可选启动器：先起 bridge/server.py，再拉起 WebView2 宿主 exe。

宿主 exe 默认从 ``C:\\Users\\Public\\LumenDesktopHost`` 找（目录或 exe 本体均可），
找不到就只保留 bridge 继续运行，便于先用浏览器调前端。

用法::

    python bridge/launcher.py                     # bridge + 宿主（若存在）
    python bridge/launcher.py --no-host           # 只起 bridge
    python bridge/launcher.py --host-path "D:\\LumenDesktopHost\\LumenDesktopHost.exe"
    python bridge/launcher.py --port 8766

也可以先用 ``python bridge/server.py`` 单独起服务，再用宿主 exe 连
``http://127.0.0.1:8765/``。
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

from server import APP_NAME, DEFAULT_HOST, DEFAULT_PORT, SERVER_VERSION, Bridge, BridgeHTTPServer, BridgeHandler, log, resolve_host_exe

DEFAULT_HOST_PATH = os.environ.get("LUMEN_HOST_PATH") or r"C:\Users\Public\LumenDesktopHost"


def wait_health(base_url: str, timeout: float = 20.0) -> bool:
    """等 bridge 真的能回 /health 再启动宿主，避免宿主先加载出 404。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(base_url + "/health", timeout=1.5) as response:
                if response.status == 200:
                    return True
        except (urllib.error.URLError, OSError, TimeoutError):
            pass
        time.sleep(0.2)
    return False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="启动 Lumen bridge（可选同时拉起 WebView2 宿主 exe）",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--host", default=os.environ.get("LUMEN_BRIDGE_HOST") or DEFAULT_HOST,
                        help="bridge 监听地址")
    parser.add_argument("--port", type=int,
                        default=int(os.environ.get("LUMEN_BRIDGE_PORT") or DEFAULT_PORT),
                        help="bridge 监听端口")
    parser.add_argument("--host-path", default=DEFAULT_HOST_PATH,
                        help="WebView2 宿主 exe 或其所在目录")
    parser.add_argument("--no-host", action="store_true", help="只起 bridge，不启动宿主")
    parser.add_argument("--web-dir", default=None, help="前端静态目录（默认 <workspace>/web）")
    parser.add_argument("--widget-dir", default=None, help="desktop-widget 目录")
    parser.add_argument("--layout", default=None, help="版面文件路径")
    parser.add_argument("--no-data", action="store_true", help="不加载数据层（只调前端用）")
    parser.add_argument("--print-only", action="store_true",
                        help="只打印将要执行的命令，不真正启动（调试）")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    host_exe = None if args.no_host else resolve_host_exe(args.host_path)
    base_url = f"http://{args.host}:{args.port}"

    server_cmd = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "server.py"),
                  "--host", args.host, "--port", str(args.port)]
    if args.web_dir:
        server_cmd += ["--web-dir", args.web_dir]
    if args.widget_dir:
        server_cmd += ["--widget-dir", args.widget_dir]
    if args.layout:
        server_cmd += ["--layout", args.layout]
    if args.no_data:
        server_cmd += ["--no-data"]

    log(f"{APP_NAME} v{SERVER_VERSION} launcher")
    log(f"bridge 命令：{' '.join(server_cmd)}")
    if args.no_host:
        log("宿主：--no-host，只启动 bridge")
    elif host_exe:
        log(f"宿主 exe：{host_exe}")
    else:
        log(f"宿主 exe 未找到（{args.host_path}），只启动 bridge —— 可先用浏览器打开 {base_url}")

    if args.print_only:
        return 0

    bridge = Bridge(
        widget_dir=args.widget_dir,
        web_dir=args.web_dir,
        layout_path=args.layout,
        enable_upstream=not args.no_data,
    )
    try:
        httpd = BridgeHTTPServer((args.host, args.port), BridgeHandler, bridge)
    except OSError as exc:
        log(f"监听 {args.host}:{args.port} 失败：{exc}（端口可能已被占用）")
        bridge.shutdown()
        return 1
    bridge.host, bridge.port = args.host, httpd.server_address[1]
    base_url = f"http://{bridge.host}:{bridge.port}"
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.25},
                              name="lumen-bridge-http", daemon=True)
    thread.start()

    host_proc = None
    exit_code = 0
    try:
        if not wait_health(base_url, timeout=20.0):
            log("bridge 在 20s 内没有通过 /health 自检，放弃启动宿主")
            return 1
        log(f"bridge 已就绪：{base_url}/health")

        if host_exe:
            creationflags = 0x08000000  # CREATE_NO_WINDOW：宿主自己会开窗口
            log(f"启动宿主：{host_exe}")
            host_proc = subprocess.Popen([host_exe], cwd=os.path.dirname(host_exe),
                                         creationflags=creationflags)
            log(f"宿主 PID={host_proc.pid}；关闭宿主窗口后 bridge 会自动退出")
            exit_code = host_proc.wait()
            log(f"宿主已退出（code={exit_code}）")
        else:
            log(f"没有宿主可启动，bridge 继续运行：浏览器打开 {base_url}")
            while thread.is_alive():
                time.sleep(0.25)
    except KeyboardInterrupt:
        log("收到 Ctrl+C，准备退出")
    finally:
        if host_proc is not None and host_proc.poll() is None:
            host_proc.terminate()
            try:
                host_proc.wait(timeout=5)
            except Exception:
                host_proc.kill()
        try:
            httpd.shutdown()
        except Exception:
            pass
        try:
            httpd.server_close()
        except Exception:
            pass
        bridge.shutdown()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
