#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Lumen bridge — 桌面小组件的 Python 数据桥。

给 WebView2 前端（``<workspace>/web``）提供本地 HTTP 数据接口，数据全部来自
仓库里已有的 Python 数据层：

    widget.DataHub   -> 天气 + DeepSeek 余额（后台线程取数）
    widget.SysStats  -> CPU / 内存 / 磁盘（后台线程采样）
    cards.ExtraHub   -> 音量 / 音乐 / 电量 / 日历（后台线程取数）

这个进程 **不创建任何窗口**，也 **不实例化 CardApp**：只复用上面三个数据类，
所以它既可以和 WebView2 宿主一起跑，也可以单独起来调前端。

接口（只监听 127.0.0.1）：

    GET  /               -> web/index.html 及 web/ 下的静态文件
    GET  /health         -> 进程 / 数据源健康状态
    GET  /state          -> 前端需要的完整 JSON 快照
    GET  /layout         -> 读取 bridge/layout.json（不存在时返回默认版面）
    POST /layout         -> 保存版面（positions / spans / visible）
    POST /action         -> volume_step / volume_mute / volapp / media_* / refresh

用法::

    python bridge/server.py                     # 默认 127.0.0.1:8765
    python bridge/server.py --port 8766
    python bridge/server.py --no-data           # 只起静态服务，不加载数据层（调试）
    python bridge/server.py --web-dir D:\\temp\\web

依赖：本文件只用标准库；但 ``import widget`` 需要 Pillow（见 requirements.txt）。
音乐卡需要 WinRT 投影包，没装时 ``media.error`` 会给出一句说明，服务不崩。
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import types
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

from sim_service import SimService, unavailable_snapshot as sim_unavailable_snapshot

# ---------------------------------------------------------------------------
# 常量 / 路径
# ---------------------------------------------------------------------------

APP_NAME = "lumen-bridge"
SERVER_VERSION = "1.0.0"
STATE_SCHEMA = 1
LAYOUT_VERSION = 1

BRIDGE_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE = os.path.dirname(BRIDGE_DIR)
DEFAULT_WIDGET_DIR = os.path.join(WORKSPACE, "_github", "DIY-code", "apps", "desktop-widget")
DEFAULT_WEB_DIR = os.path.join(WORKSPACE, "web")
LAYOUT_FILENAME = "layout.json"
APP_DATA_DIR = os.path.join(
    os.environ.get("APPDATA") or os.path.expanduser("~"),
    "LumenDesktopCards",
)
DEFAULT_LAYOUT_PATH = os.path.join(APP_DATA_DIR, LAYOUT_FILENAME)
LEGACY_LAYOUT_PATH = os.path.join(BRIDGE_DIR, LAYOUT_FILENAME)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
DEFAULT_SAMPLE_SECONDS = 2.0
#: 前端 web/app.js 的 SCALE_DEFAULT（没有保存过版面时用的初始缩放）
DEFAULT_WEB_SCALE = 0.55
MAX_BODY_BYTES = 256 * 1024

#: 前端的七张卡片（和 cards.py 的 CARD_ORDER / TILE_SPANS 对齐）
CARD_KEYS = (
    "weather", "balance", "system", "volume", "music", "battery", "calendar",
    "sim", "mobile",
)

#: cards.py 导入失败时的兜底 span（1 = 1 格宽，2 = 2 格宽）
DEFAULT_SPANS = {
    "weather": [1, 1],
    "balance": [1, 1],
    "system": [2, 1],
    "volume": [1, 1],
    "music": [2, 1],
    "battery": [1, 1],
    "calendar": [1, 1],
    "sim": [1, 1],
    "mobile": [1, 1],
}

#: 扩展名 -> Content-Type（Windows 的 mimetypes 注册表偶发把 .js 认成 text/plain）
MIME_OVERRIDES = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".ico": "image/x-icon",
    ".bmp": "image/bmp",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".wasm": "application/wasm",
    ".txt": "text/plain; charset=utf-8",
    ".webmanifest": "application/manifest+json; charset=utf-8",
}

#: POST /action 支持的音乐控制别名 -> ExtraHub.media_action 的参数
MEDIA_ACTION_MAP = {
    "media_prev": "prev",
    "media_previous": "prev",
    "media_skip_prev": "prev",
    "prev": "prev",
    "previous": "prev",
    "media_next": "next",
    "media_skip_next": "next",
    "next": "next",
    "media_play": "play_pause",
    "media_pause": "play_pause",
    "media_play_pause": "play_pause",
    "media_toggle": "play_pause",
    "media_toggle_play_pause": "play_pause",
    "play": "play_pause",
    "pause": "play_pause",
    "toggle": "play_pause",
    "playpause": "play_pause",
    "play_pause": "play_pause",
}

STATUS_LABELS = {
    "Playing": "正在播放",
    "Paused": "已暂停",
    "Stopped": "已停止",
}


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def _configure_io() -> None:
    """控制台重定向/GBK 时也不能让一句 print 崩掉服务。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except Exception:
            pass


_configure_io()


def log(message: str) -> None:
    # pythonw 下 sys.stdout 是 None；launcher 用 pythonw 启动时会走到这里。
    if sys.stdout is None:
        return
    try:
        print(f"[bridge] {message}", flush=True)
    except Exception:
        pass


def json_bytes(payload) -> bytes:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def to_number(value, default=None):
    """把值转成 int/float（整数值的返回 int）；bool、空串、坏值回 default。"""
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value
    try:
        text = str(value).strip()
    except Exception:
        return default
    if not text:
        return default
    try:
        number = float(text)
    except (TypeError, ValueError):
        return default
    return int(number) if number.is_integer() else number


def to_float(value, default=None):
    number = to_number(value, None)
    return default if number is None else float(number)


def to_bool(value):
    """宽松布尔：None 表示「没给」。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("1", "true", "yes", "on", "up", "enable", "enabled"):
            return True
        if text in ("0", "false", "no", "off", "down", "disable", "disabled"):
            return False
    return None


def history(values, limit: int = 60):
    """把 deque/list 转成有限长度的数字数组，前端画 sparkline 用。"""
    result = []
    try:
        for value in values or []:
            number = to_number(value)
            if number is not None:
                result.append(number)
    except TypeError:
        return []
    return result[-limit:]


def resolve_host_exe(path: str):
    """可选启动器用：C:\\Users\\Public\\LumenDesktopHost 可能是目录，也可能是 exe 路径。"""
    try:
        path = os.path.abspath(os.path.expandvars(os.path.expanduser(str(path))))
    except Exception:
        return None
    if os.path.isfile(path):
        if path.lower().endswith(".exe"):
            return path
        if os.path.isfile(path + ".exe"):
            return path + ".exe"
        return None
    if os.path.isdir(path):
        for name in ("LumenDesktopHost.exe", "LumenWidgetHost.exe", "LumenHost.exe"):
            candidate = os.path.join(path, name)
            if os.path.isfile(candidate):
                return candidate
        try:
            exes = sorted(
                os.path.join(path, name)
                for name in os.listdir(path)
                if name.lower().endswith(".exe")
            )
        except OSError:
            return None
        for exe in exes:
            base = os.path.basename(exe).lower()
            if any(key in base for key in ("lumen", "host", "widget")):
                return exe
        return exes[0] if len(exes) == 1 else None
    return None


# ---------------------------------------------------------------------------
# Bridge：数据层 + 状态组装 + 动作 + 版面
# ---------------------------------------------------------------------------

class LyricsCache:
    """LRCLIB 歌词查询 + 短时缓存（开放 API，无需 key）。

    GET /lyrics?title=...&artist=...&duration=...
    返回同步歌词行 [{t:seconds,text:...}] 或纯文本行；歌词服务不可用时
    只返回 {ok:false,error:...}，不会影响 /state 和卡片本身。
    """

    BASE = "https://lrclib.net/api"
    UA = "LumenDesktopCards/1.0 (local desktop widget)"
    TTL = 6 * 3600
    MAX_CACHE = 120

    def __init__(self) -> None:
        self._cache = {}
        self._lock = threading.Lock()

    @staticmethod
    def _clean(value) -> str:
        return re.sub(r"\s+", " ", str(value or "")).strip()

    @staticmethod
    def _cjk_count(text: str) -> int:
        return len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]", text or ""))

    @classmethod
    def _prefers_cjk(cls, title: str, artist: str) -> bool:
        return bool(cls._cjk_count(title) or cls._cjk_count(artist))

    @staticmethod
    def _lyrics_cjk_ratio(lines) -> float:
        text = "".join(str(item.get("text") or "") for item in (lines or []))
        if not text:
            return 0.0
        cjk = len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]", text))
        letters = len(re.findall(r"[A-Za-z]", text))
        return cjk / float(max(1, cjk + letters))

    @classmethod
    def _title_match(cls, left, right) -> bool:
        left = cls._clean(left).lower()
        right = cls._clean(right).lower()
        if not left or not right:
            return False
        if left == right:
            return True
        # tolerate "(Live)", "- Remastered", feat. artists and CJK variants
        left = re.sub(r"[\s\-_/].*$", "", left)
        right = re.sub(r"[\s\-_/].*$", "", right)
        return bool(left and right and (left in right or right in left))

    @classmethod
    def _artist_match(cls, left, right) -> bool:
        left = cls._clean(left).lower()
        right = cls._clean(right).lower()
        if not left or not right:
            return False
        pieces = [part.strip() for part in re.split(r"[/,&、;]+", right) if part.strip()]
        return any(piece and (piece in left or left in piece) for piece in pieces)

    @classmethod
    def _http_json(cls, url: str):
        req = urllib.request.Request(url, headers={"User-Agent": cls.UA,
                                                   "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as response:
            return json.loads(response.read().decode("utf-8", "replace"))

    @staticmethod
    def _parse_lrc(text: str):
        lines = []
        tag = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
        for raw in (text or "").splitlines():
            matches = list(tag.finditer(raw))
            body = tag.sub("", raw).strip()
            if not matches or not body:
                continue
            if re.match(
                r"^(作词|作曲|编曲|制作人|监制|混音师?|母带(?:工程师)?|录音师?|录音棚|"
                r"和声|吉他|贝斯|键盘|鼓|弦乐|人声|配唱|音频编辑|助理|企划|统筹|"
                r"出品|发行|演唱|原唱|OP|SP|词|曲)\s*[:：]",
                body, re.I):
                continue
            for match in matches:
                minutes = int(match.group(1))
                seconds = int(match.group(2))
                frac = match.group(3) or "0"
                fraction = int(frac) / (10 ** len(frac))
                lines.append({"t": round(minutes * 60 + seconds + fraction, 2),
                              "text": body})
        lines.sort(key=lambda item: item["t"])
        # Drop exact duplicate timestamps that some providers emit.
        deduped = []
        for item in lines:
            if deduped and abs(deduped[-1]["t"] - item["t"]) < 0.01 and deduped[-1]["text"] == item["text"]:
                continue
            deduped.append(item)
        return deduped

    def _lookup(self, title: str, artist: str, duration):
        prefer_cjk = self._prefers_cjk(title, artist)
        netease_tried = False
        # LRCLIB often stores an English translation under the same title.
        # For Chinese songs, prefer the Chinese provider so the card shows the
        # song's original language.
        if prefer_cjk:
            netease_tried = True
            original = self._netease(title, artist, duration)
            if original.get("ok"):
                return original
        query = {"track_name": title, "artist_name": artist}
        if duration:
            try:
                query["duration"] = str(int(round(float(duration))))
            except (TypeError, ValueError):
                pass
        url = self.BASE + "/get?" + urllib.parse.urlencode(query)
        try:
            data = self._http_json(url)
        except urllib.error.HTTPError:
            data = None
        except Exception:
            data = None
        candidates = []
        if isinstance(data, dict):
            candidates.append(data)
        if not candidates:
            search = {"track_name": title, "artist_name": artist}
            try:
                found = self._http_json(self.BASE + "/search?" + urllib.parse.urlencode(search))
                if isinstance(found, list):
                    candidates.extend([item for item in found[:8] if isinstance(item, dict)])
            except Exception:
                candidates = []

        for item in candidates:
            matched_title = item.get("trackName") or ""
            matched_artist = item.get("artistName") or ""
            # Search results can include covers/unrelated songs; only accept a
            # plausible title AND artist match to avoid showing wrong lyrics.
            if candidates and not (self._title_match(matched_title, title) and
                                   self._artist_match(matched_artist, artist)):
                continue
            synced_raw = item.get("syncedLyrics") or ""
            plain_raw = item.get("plainLyrics") or ""
            synced = self._parse_lrc(synced_raw)
            if synced:
                if prefer_cjk and self._lyrics_cjk_ratio(synced) < 0.05:
                    continue
                return {
                    "ok": True,
                    "source": "lrclib",
                    "synced": True,
                    "lines": synced,
                    "plain": None,
                    "matched_title": item.get("trackName") or title,
                    "matched_artist": item.get("artistName") or artist,
                }
            if plain_raw.strip():
                plain_lines = [{"t": None, "text": line.strip()}
                               for line in plain_raw.splitlines() if line.strip()]
                if prefer_cjk and self._lyrics_cjk_ratio(plain_lines) < 0.05:
                    continue
                return {
                    "ok": True,
                    "source": "lrclib",
                    "synced": False,
                    "lines": plain_lines,
                    "plain": plain_raw,
                    "matched_title": item.get("trackName") or title,
                    "matched_artist": item.get("artistName") or artist,
                }
        if netease_tried:
            return {"ok": False, "error": "未找到原语言歌词", "lines": [], "synced": False}
        return self._netease(title, artist, duration)

    @classmethod
    def _netease_json(cls, url: str):
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) LumenDesktopCards/1.0",
            "Referer": "https://music.163.com/",
            "Accept": "application/json",
        })
        with urllib.request.urlopen(req, timeout=5) as response:
            return json.loads(response.read().decode("utf-8", "replace"))

    def _netease(self, title: str, artist: str, duration=None) -> dict:
        """LRCLIB 没收录时的中文曲库兜底（网易云公开搜索/歌词接口）。"""
        query = (title + " " + artist).strip()
        try:
            search_url = "https://music.163.com/api/search/get/web?" + urllib.parse.urlencode({
                "s": query, "type": 1, "offset": 0, "total": "true", "limit": 5,
            })
            found = self._netease_json(search_url)
            songs = ((found.get("result") or {}).get("songs") or [])
        except Exception:
            songs = []
        if not isinstance(songs, list):
            songs = []

        def lower(value):
            return self._clean(value).lower()

        target_title = lower(title)
        target_artist = lower(artist)
        ranked = []
        for index, song in enumerate(songs):
            if not isinstance(song, dict) or song.get("id") is None:
                continue
            names = [lower(item.get("name")) for item in (song.get("artists") or [])
                     if isinstance(item, dict)]
            if not self._artist_match(" ".join(names), artist):
                continue
            score = 0
            if self._title_match(song.get("name"), title):
                score += 4
            if target_artist and any(target_artist in name or name in target_artist for name in names):
                score += 3
            score -= index * 0.05
            ranked.append((score, song))
        ranked.sort(key=lambda item: item[0], reverse=True)

        for _, song in ranked[:3]:
            try:
                lyric_url = "https://music.163.com/api/song/lyric?" + urllib.parse.urlencode({
                    "id": song.get("id"), "lv": -1, "kv": -1, "tv": -1,
                })
                payload = self._netease_json(lyric_url)
                raw = ((payload.get("lrc") or {}).get("lyric") or "")
                lines = self._parse_lrc(raw)
                if lines:
                    names = [item.get("name") for item in (song.get("artists") or [])
                             if isinstance(item, dict)]
                    return {
                        "ok": True,
                        "source": "netease",
                        "synced": True,
                        "lines": lines,
                        "plain": None,
                        "matched_title": song.get("name") or title,
                        "matched_artist": " / ".join([name for name in names if name]) or artist,
                    }
            except Exception:
                continue
        return {"ok": False, "error": "未找到歌词", "lines": [], "synced": False}

    def get(self, title: str, artist: str, duration=None) -> dict:
        title = self._clean(title)
        artist = self._clean(artist)
        if not title:
            return {"ok": False, "error": "没有正在播放的曲目", "lines": [], "synced": False}
        key = (title.lower(), artist.lower())
        now = time.time()
        with self._lock:
            hit = self._cache.get(key)
            if hit and now - hit[0] < self.TTL:
                return hit[1]
        result = self._lookup(title, artist, duration)
        with self._lock:
            if len(self._cache) >= self.MAX_CACHE:
                oldest = min(self._cache.items(), key=lambda item: item[1][0])[0]
                self._cache.pop(oldest, None)
            self._cache[key] = (now, result)
        return result


class Bridge:
    """把 widget.DataHub / widget.SysStats / cards.ExtraHub 收成一个 HTTP 可用的对象。

    生命周期：构造时加载数据层（失败则进入 degraded 模式，但服务照常启动），
    退出时 :meth:`shutdown` 负责停线程、关子进程。
    """

    def __init__(
        self,
        widget_dir: str | None = None,
        web_dir: str | None = None,
        layout_path: str | None = None,
        enable_upstream: bool = True,
    ):
        self.widget_dir = os.path.abspath(
            widget_dir or os.environ.get("LUMEN_WIDGET_DIR") or DEFAULT_WIDGET_DIR
        )
        self.web_dir = os.path.abspath(
            web_dir or os.environ.get("LUMEN_WEB_DIR") or DEFAULT_WEB_DIR
        )
        self.layout_path = os.path.abspath(
            layout_path or os.environ.get("LUMEN_LAYOUT_PATH") or DEFAULT_LAYOUT_PATH
        )
        # Users upgrading from the in-app bridge/layout.json should keep their
        # existing widget layout. Prefer the stable %APPDATA% location from now on.
        try:
            if not os.path.exists(self.layout_path) and os.path.isfile(LEGACY_LAYOUT_PATH):
                os.makedirs(os.path.dirname(self.layout_path), exist_ok=True)
                shutil.copy2(LEGACY_LAYOUT_PATH, self.layout_path)
                log(f"迁移旧版面：{LEGACY_LAYOUT_PATH} -> {self.layout_path}")
        except Exception as exc:
            log(f"版面迁移失败（继续使用默认/新路径）：{exc!r}")
        self.host = DEFAULT_HOST
        self.port = DEFAULT_PORT
        #: True 时把前端每秒一次的 GET /state 也打进日志（默认静音，避免刷屏）
        self.verbose = False
        self.lyrics = LyricsCache()

        self.started_at = time.time()
        self._stop = threading.Event()
        self._lock = threading.RLock()
        self._layout_lock = threading.Lock()
        self._refresh_running = False
        # 前端刷新按钮需要知道“何时结束、成功还是失败”，而不只是拿到
        # “线程已启动”。这些字段很小，随 /state 快照一起返回，避免再开接口。
        self._refresh_seq = 0
        self._refresh_started_at = None
        self._refresh_finished_at = None
        self._refresh_ok = None
        self._refresh_message = ""
        self._sampler_thread = None

        # 数据层
        self.W = None                 # widget 模块
        self.cards = None             # cards 模块
        self.cfg: dict = {}
        self.hub = None               # widget.DataHub
        self.sys = None               # widget.SysStats
        self.extra = None             # cards.ExtraHub
        self.sim = None               # bridge.sim_service.SimService
        self.fake_app = None

        self.upstream_error: str | None = None
        self.winrt_ok = False
        self._default_spans = self._base_spans()

        if enable_upstream:
            self._load_upstream()
        else:
            self.upstream_error = "数据层未加载（--no-data）"
            log(self.upstream_error)
        self._detect_winrt()

    # -- 初始化 -----------------------------------------------------------

    def _base_spans(self) -> dict:
        spans = {key: list(value) for key, value in DEFAULT_SPANS.items()}
        return spans

    def _load_upstream(self) -> None:
        try:
            if not os.path.isdir(self.widget_dir):
                raise RuntimeError(f"widget 目录不存在：{self.widget_dir}")
            if self.widget_dir not in sys.path:
                sys.path.insert(0, self.widget_dir)
            import widget as W          # noqa: PLC0415  （故意延迟导入：失败不能拖垮服务）
            import cards as C           # noqa: PLC0415

            self.W = W
            self.cards = C
            self.cfg = W.load_config()

            # 天气 + 余额：DataHub 自己开后台线程，on_change 传空函数（前端轮询 /state）
            self.hub = W.DataHub(self.cfg)
            try:
                self.hub.start(lambda: None)
            except Exception as exc:                  # 线程起不来也要能读快照
                log(f"DataHub.start 失败（继续用快照）：{exc!r}")

            # 系统资源：先采一次基准，再起和 Widget._start_sampler 等价的采样线程
            resources = self.cfg.get("resources")
            if not isinstance(resources, dict):
                resources = {}
            self.sys = W.SysStats(resources.get("disk") or "C:",
                                  resources.get("cpu_history") or 60)
            try:
                self.sys.sample()
            except Exception as exc:
                log(f"SysStats.sample 首次采样失败：{exc!r}")
            self._start_sampler(resources)

            # 音量 / 音乐 / 电量 / 日历：ExtraHub 只用到 app.cfg，所以给个假 app
            self.fake_app = types.SimpleNamespace(cfg=self.cfg)
            self.extra = C.ExtraHub(self.fake_app)
            self.extra.start(lambda: None)

            # SIM：ZTE USB 网关的本机管理页 + 运营商短信查询。
            self.sim = SimService(self.cfg, logger=log)
            self.sim.start()

            self._default_spans = self._read_default_spans()
            log(f"数据层就绪：{self.widget_dir}")
        except Exception as exc:
            self.upstream_error = f"{type(exc).__name__}: {exc}"
            log(f"数据层加载失败，进入 degraded 模式：{self.upstream_error}")
            log(traceback.format_exc(limit=4))

    def _read_default_spans(self) -> dict:
        spans = self._base_spans()
        try:
            tile_spans = getattr(self.cards, "TILE_SPANS", None)
            if isinstance(tile_spans, dict):
                for key, value in tile_spans.items():
                    try:
                        width, height = int(value[0]), int(value[1])
                    except (TypeError, ValueError, IndexError):
                        continue
                    spans[str(key)] = [max(1, width), max(1, height)]
        except Exception:
            pass
        return spans

    def _start_sampler(self, resources: dict) -> None:
        interval = to_float(resources.get("sample_seconds"), DEFAULT_SAMPLE_SECONDS)
        interval = max(0.5, interval if interval is not None else DEFAULT_SAMPLE_SECONDS)
        sys_stats = self.sys

        def loop() -> None:
            while not self._stop.wait(interval):
                try:
                    sys_stats.sample()
                except Exception as exc:
                    log(f"SysStats.sample 失败：{exc!r}")

        self._sampler_thread = threading.Thread(target=loop, name="lumen-sys-sampler", daemon=True)
        self._sampler_thread.start()
        log(f"系统采样线程已启动：每 {interval:g}s")

    def _detect_winrt(self) -> None:
        try:
            import winrt.windows.media.control  # noqa: F401, PLC0415
            self.winrt_ok = True
        except Exception:
            self.winrt_ok = False

    def shutdown(self) -> None:
        """停采样线程、关 AudioBridge 子进程。进程被强杀时子进程会因 stdin EOF 自行退出。"""
        self._stop.set()
        if self.sim is not None:
            try:
                self.sim.close()
            except Exception:
                pass
        extra = self.extra
        if extra is not None:
            for attr in ("_stop",):
                evt = getattr(extra, attr, None)
                try:
                    if evt is not None:
                        evt.set()
                except Exception:
                    pass
            for name in ("_stop_volume_bridge", "_stop_media_bridge"):
                fn = getattr(extra, name, None)
                if callable(fn):
                    try:
                        fn()
                    except Exception:
                        pass
        hub = self.hub
        if hub is not None:
            evt = getattr(hub, "_stop", None)
            try:
                if evt is not None:
                    evt.set()
            except Exception:
                pass
        log("已停止后台线程 / 子进程")

    # -- 快照 -------------------------------------------------------------

    def _hub_snapshot(self) -> dict:
        hub = self.hub
        if hub is None:
            return {}
        try:
            snapshot = hub.snapshot()
            return snapshot if isinstance(snapshot, dict) else {}
        except Exception as exc:
            log(f"DataHub.snapshot 失败：{exc!r}")
            return {}

    def _sys_snapshot(self) -> dict:
        sys_stats = self.sys
        if sys_stats is None:
            return {}
        try:
            snapshot = sys_stats.snapshot()
            return snapshot if isinstance(snapshot, dict) else {}
        except Exception as exc:
            log(f"SysStats.snapshot 失败：{exc!r}")
            return {}

    def _extra_snapshot(self) -> tuple[dict, dict, list, dict]:
        """音量/音乐/电量/日历的快照。ExtraHub 的属性是整体赋值，再拷贝一次就够稳。"""
        extra = self.extra
        if extra is None:
            return {}, {}, [], {}
        volume: dict = {}
        media: dict = {}
        battery: list = []
        calendar: dict = {}
        try:
            lock = getattr(extra, "_volume_lock", None)
            if lock is not None:
                with lock:
                    volume = dict(getattr(extra, "volume", None) or {})
            else:
                volume = dict(getattr(extra, "volume", None) or {})
        except Exception:
            volume = {}
        try:
            raw_media = getattr(extra, "media", None)
            media = dict(raw_media) if isinstance(raw_media, dict) else {}
        except Exception:
            media = {}
        try:
            raw_battery = getattr(extra, "battery", None)
            battery = list(raw_battery) if isinstance(raw_battery, (list, tuple)) else []
        except Exception:
            battery = []
        try:
            raw_calendar = getattr(extra, "calendar", None)
            calendar = dict(raw_calendar) if isinstance(raw_calendar, dict) else {}
        except Exception:
            calendar = {}
        return volume, media, battery, calendar

    def _snapshot_weather(self, hub: dict) -> dict:
        kind = hub.get("kind")
        if not kind and hub.get("code") is not None and self.W is not None:
            try:
                kind = self.W.weather_kind(int(hub["code"]))
            except Exception:
                kind = None
        city = hub.get("city") or self.cfg.get("city") or "杭州"
        source = str(hub.get("weather_source") or hub.get("source") or "")
        return {
            "city": str(city),
            "temp": to_number(hub.get("temp")),
            "desc": str(hub.get("desc") or ""),
            "aqi": to_number(hub.get("aqi")),
            "temp_max": to_number(hub.get("temp_max")),
            "temp_min": to_number(hub.get("temp_min")),
            "feels": to_number(hub.get("feels")),
            "humidity": to_number(hub.get("humidity")),
            "wind": to_number(hub.get("wind")),
            "rain_prob": to_number(hub.get("rain_prob")),
            "kind": str(kind or ""),
            "code": to_number(hub.get("code")),
            # 附加字段：前端显示「更新于 / 数据源」用（web/app.js: weather_source）
            "updated": str(hub.get("updated") or ""),
            "weather_source": source,
            "source": source,
            "obs_time": str(hub.get("obs_time") or ""),
            "offline": bool(hub.get("offline")),
        }

    def _snapshot_balance(self, hub: dict) -> dict:
        return {
            "balance_total": to_number(hub.get("balance_total")),
            "balance_delta": to_number(hub.get("balance_delta")),
            "balance_available": hub.get("balance_available") if isinstance(hub.get("balance_available"), bool) else None,
            "balance_currency": str(hub.get("balance_currency") or "CNY"),
            "balance_updated": str(hub.get("balance_updated") or ""),
            "balance_topped": to_number(hub.get("balance_topped")),
            "balance_granted": to_number(hub.get("balance_granted")),
            "balance_note": str(hub.get("balance_note") or ""),
            "balance_interval": to_number(hub.get("balance_interval")),
            # 附加字段：区分「读取中 / 不可用 / 可用」
            "balance_ok": hub.get("balance_ok") if isinstance(hub.get("balance_ok"), bool) else None,
        }

    def _snapshot_system(self, sys_snapshot: dict) -> dict:
        return {
            "cpu": to_number(sys_snapshot.get("cpu"), 0),
            "cpu_history": history(sys_snapshot.get("cpu_history")),
            "mem_pct": to_number(sys_snapshot.get("mem_pct"), 0),
            "mem_history": history(sys_snapshot.get("mem_history")),
            "disk_pct": to_number(sys_snapshot.get("disk_pct"), 0),
            "disk_history": history(sys_snapshot.get("disk_history")),
            "disk_name": str(sys_snapshot.get("disk_name") or "C:"),
            # 附加字段：卡片上「已用/总量」的数字
            "mem_used_gb": to_number(sys_snapshot.get("mem_used_gb"), 0),
            "mem_total_gb": to_number(sys_snapshot.get("mem_total_gb"), 0),
            "disk_used_gb": to_number(sys_snapshot.get("disk_used_gb"), 0),
            "disk_total_gb": to_number(sys_snapshot.get("disk_total_gb"), 0),
        }

    def _snapshot_volume(self, raw: dict) -> dict:
        sessions = []
        raw_sessions = raw.get("sessions")
        if isinstance(raw_sessions, (list, tuple)):
            for row in raw_sessions:
                if not isinstance(row, dict):
                    continue
                sessions.append({
                    "pid": to_number(row.get("pid")),
                    "name": str(row.get("name") or ""),
                    "volume": to_number(row.get("volume")),
                })
        muted = raw.get("muted")
        if muted is None:
            muted = raw.get("masterMuted")
        muted = bool(muted) if muted is not None else False
        result = {
            "device": str(raw.get("device") or ""),
            "master": to_number(raw.get("master")),
            "muted": muted,
            # 前端同时兼容 muted / masterMuted 两种叫法
            "masterMuted": muted,
            "sessions": sessions,
        }
        if raw.get("error"):
            result["error"] = str(raw["error"])
        return result

    def _snapshot_media(self, raw: dict) -> dict:
        status = str(raw.get("status") or "")
        result = {
            "title": str(raw.get("title") or ""),
            "artist": str(raw.get("artist") or ""),
            "status": status,
            "error": str(raw.get("error") or ""),
        }
        if status:
            result["status_label"] = STATUS_LABELS.get(status, status)
        for key in ("album", "app", "lyric"):
            if raw.get(key):
                result[key] = str(raw[key])
        for key in ("position", "duration", "position_updated"):
            if raw.get(key) is not None:
                result[key] = to_number(raw[key])
        if self.extra is not None and not self.winrt_ok and not result["error"]:
            result["error"] = "未安装 winrt 依赖，媒体信息不可用"
        return result

    def _snapshot_battery(self, raw_items: list) -> list:
        result = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            name = item.get("name") or item.get("device") or ""
            entry = {
                "name": str(name),
                "percent": to_number(item.get("percent")),
            }
            # 设备如果有左右耳 / 续航字段就透传（MediaBridge.ps1 的格式）
            for key in ("left", "right", "estimate"):
                if item.get(key) is not None:
                    entry[key] = item[key] if key == "estimate" else to_number(item[key])
            result.append(entry)
        return result

    def _snapshot_calendar(self, raw: dict) -> dict:
        events = []
        raw_events = raw.get("events")
        if isinstance(raw_events, (list, tuple)):
            for event in raw_events:
                if not isinstance(event, dict):
                    continue
                events.append({
                    "when": str(event.get("when") or ""),
                    "title": str(event.get("title") or ""),
                })
        name = raw.get("name")
        if not name:
            calendar_cfg = self.cfg.get("calendar") if isinstance(self.cfg, dict) else None
            if isinstance(calendar_cfg, dict):
                name = calendar_cfg.get("name")
        return {
            "today": str(raw.get("today") or time.strftime("%m月%d日")),
            "events": events,
            "error": str(raw.get("error") or ""),
            "name": str(name or "我的日历"),
        }

    def snapshot(self) -> dict:
        """GET /state 的返回体：七块数据 + 元信息。"""
        hub = self._hub_snapshot()
        sys_snapshot = self._sys_snapshot()
        volume_raw, media_raw, battery_raw, calendar_raw = self._extra_snapshot()
        sim_snapshot = (
            self.sim.snapshot() if self.sim is not None
            else sim_unavailable_snapshot("数据层未加载")
        )
        return {
            "ok": self.upstream_error is None,
            "schema": STATE_SCHEMA,
            "ts": round(time.time(), 3),
            "upstream": {
                "ok": self.upstream_error is None,
                "error": self.upstream_error,
            },
            "weather": self._snapshot_weather(hub),
            "balance": self._snapshot_balance(hub),
            "system": self._snapshot_system(sys_snapshot),
            "volume": self._snapshot_volume(volume_raw),
            "media": self._snapshot_media(media_raw),
            "battery": self._snapshot_battery(battery_raw),
            "calendar": self._snapshot_calendar(calendar_raw),
            "sim": sim_snapshot,
            "refresh": {
                "running": bool(self._refresh_running),
                "seq": int(self._refresh_seq),
                "started_at": self._refresh_started_at,
                "finished_at": self._refresh_finished_at,
                "ok": self._refresh_ok,
                "message": str(self._refresh_message or ""),
            },
        }

    def health(self) -> dict:
        """GET /health：任何数据源故障都只体现在字段里，接口本身永远 200。"""
        volume = {}
        try:
            volume, _, _, _ = self._extra_snapshot()
        except Exception:
            pass
        index_path = os.path.join(self.web_dir, "index.html")
        sampler_alive = bool(self._sampler_thread and self._sampler_thread.is_alive())
        return {
            "ok": True,
            "status": "ok" if self.upstream_error is None else "degraded",
            "name": APP_NAME,
            "version": SERVER_VERSION,
            "schema": STATE_SCHEMA,
            "pid": os.getpid(),
            "uptime": round(time.time() - self.started_at, 1),
            "time": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
            "url": f"http://{self.host}:{self.port}/",
            "upstream": {
                "ok": self.upstream_error is None,
                "error": self.upstream_error,
                "widget_dir": self.widget_dir,
                "widget_loaded": self.W is not None,
                "cards_loaded": self.cards is not None,
                "hub": self.hub is not None,
                "sys_stats": self.sys is not None,
                "extra_hub": self.extra is not None,
                "sampler_alive": sampler_alive,
                "sim_monitor_alive": bool(self.sim and self.sim.alive()),
            },
            "features": {
                "volume_bridge": volume.get("master") is not None,
                "winrt_media": self.winrt_ok,
                "sys_sampler": sampler_alive,
                "sim_monitor": bool(self.sim and self.sim.alive()),
            },
            "web": {
                "dir": self.web_dir,
                "ready": os.path.isfile(index_path),
                "index": index_path,
            },
            "layout": {
                "file": self.layout_path,
                "saved": self.layout_saved(),
            },
        }

    # -- 动作 -------------------------------------------------------------

    @staticmethod
    def _ok(action: str, **extra) -> dict:
        payload = {"ok": True, "action": action, "ts": round(time.time(), 3)}
        payload.update(extra)
        return payload

    @staticmethod
    def _fail(action: str, message: str, **extra) -> dict:
        payload = {"ok": False, "action": action, "error": message, "ts": round(time.time(), 3)}
        payload.update(extra)
        return payload

    def _current_volume(self) -> dict:
        volume, _, _, _ = self._extra_snapshot()
        return volume

    def _do_volume_step(self, data: dict) -> dict:
        extra = self.extra
        if extra is None:
            return self._fail("volume_step", "数据层未加载")
        volume = self._current_volume()
        target = str(data.get("target") or "master").strip().lower()
        pid = data.get("pid")
        if pid is None and target not in ("", "master", "main"):
            pid = target if str(target).lstrip("-").isdigit() else None
            target = "app" if pid is not None else "master"

        delta = to_float(data.get("delta"))
        direction = str(data.get("direction") or data.get("dir") or "").strip().lower()
        if delta is None:
            delta = to_float(data.get("step"), 0.05)
        delta = delta if delta is not None else 0.05
        if direction in ("up", "+", "increase", "louder", "raise"):
            delta = abs(delta)
        elif direction in ("down", "-", "decrease", "quieter", "lower"):
            delta = -abs(delta)
        delta = max(-1.0, min(1.0, delta))

        # 应用级（volapp / pid）
        if target in ("app", "application", "session", "pid") or pid is not None:
            try:
                pid_int = int(pid if pid is not None else target)
            except (TypeError, ValueError):
                return self._fail("volume_step", "volapp 需要整数 pid")
            sessions = {}
            for row in volume.get("sessions") or []:
                row_pid = to_number(row.get("pid")) if isinstance(row, dict) else None
                if row_pid is not None:
                    sessions[int(row_pid)] = row
            row = sessions.get(pid_int)
            if row is None:
                return self._fail("volume_step", f"没有 pid={pid_int} 的音频会话", pid=pid_int)
            current = to_float(row.get("volume"), 0.0) or 0.0
            value = max(0.0, min(1.0, current + delta))
            try:
                extra.volume_step(delta, "app", pid_int)
            except Exception as exc:
                return self._fail("volume_step", f"调用 ExtraHub.volume_step 失败：{exc!r}")
            return self._ok("volume_step", target="app", pid=pid_int, delta=delta,
                            volume=round(value, 3))

        # 主音量
        if volume.get("master") is None:
            return self._fail("volume_step", "音量桥不可用（缺少 AudioBridge.exe 或没有默认输出设备）")
        current = to_float(volume.get("master"), 0.0) or 0.0
        value = max(0.0, min(1.0, current + delta))
        try:
            extra.volume_step(delta, "master")
        except Exception as exc:
            return self._fail("volume_step", f"调用 ExtraHub.volume_step 失败：{exc!r}")
        return self._ok("volume_step", target="master", delta=delta, volume=round(value, 3))

    def _do_volume_mute(self, data: dict) -> dict:
        extra = self.extra
        if extra is None:
            return self._fail("volume_mute", "数据层未加载")
        volume = self._current_volume()
        if volume.get("master") is None and not volume.get("sessions"):
            return self._fail("volume_mute", "音量桥不可用（缺少 AudioBridge.exe 或没有默认输出设备）")
        muted = bool(volume.get("muted") or volume.get("masterMuted"))
        wanted = None
        if "muted" in data:
            wanted = to_bool(data.get("muted"))
        elif "state" in data:
            wanted = to_bool(data.get("state"))
        if wanted is not None and wanted == muted:
            return self._ok("volume_mute", muted=muted, changed=False)
        try:
            extra.volume_mute()
        except Exception as exc:
            return self._fail("volume_mute", f"调用 ExtraHub.volume_mute 失败：{exc!r}")
        return self._ok("volume_mute", muted=not muted, changed=True)

    def _do_media_action(self, data: dict, action: str, raw_value=None) -> dict:
        value = raw_value
        if value is None:
            value = (data.get("media_action") or data.get("command")
                     or data.get("value") or data.get("name"))
        mapped = MEDIA_ACTION_MAP.get(str(value or "").strip().lower())
        if mapped is None and action in MEDIA_ACTION_MAP:
            mapped = MEDIA_ACTION_MAP[action]
        if mapped is None:
            return self._fail(action, "不支持的音乐控制，可用：prev / play_pause / next")
        if not self.winrt_ok:
            return self._fail(
                action,
                "未安装 winrt 依赖，媒体控制不可用（pip install winrt-Windows.Media.Control "
                "winrt-Windows.Foundation winrt-Windows.Foundation.Collections）",
                reason="winrt_missing",
            )
        extra = self.extra
        if extra is None:
            return self._fail(action, "数据层未加载")
        try:
            extra.media_action(mapped)
        except Exception as exc:
            return self._fail(action, f"调用 ExtraHub.media_action 失败：{exc!r}")
        return self._ok(action, media_action=mapped)

    def _do_refresh(self, action: str = "refresh") -> dict:
        hub = self.hub
        if hub is None:
            return self._fail(action, "数据层未加载")
        with self._lock:
            if self._refresh_running:
                return self._ok(action, already_running=True, seq=self._refresh_seq)
            self._refresh_running = True
            self._refresh_seq += 1
            seq = self._refresh_seq
            self._refresh_started_at = round(time.time(), 3)
            self._refresh_finished_at = None
            self._refresh_ok = None
            self._refresh_message = "正在刷新"

        def run() -> None:
            ok = True
            message = "已刷新"
            try:
                hub.refresh_now()
            except Exception as exc:
                ok = False
                message = f"刷新调度失败：{exc!r}"
                log(message)
            for name in ("_fetch_weather", "_fetch_balance"):
                fn = getattr(hub, name, None)
                if callable(fn):
                    try:
                        fn()
                    except Exception as exc:
                        ok = False
                        message = f"{name} 失败"
                        log(f"{name} 失败：{exc!r}")
            try:
                snapshot = hub.snapshot()
                if isinstance(snapshot, dict) and snapshot.get("balance_ok") is False:
                    ok = False
                    message = str(snapshot.get("balance_note") or "余额刷新失败")
            except Exception:
                pass
            with self._lock:
                self._refresh_running = False
                self._refresh_finished_at = round(time.time(), 3)
                self._refresh_ok = ok
                self._refresh_message = message

        try:
            threading.Thread(target=run, name="lumen-refresh", daemon=True).start()
        except Exception as exc:
            with self._lock:
                self._refresh_running = False
                self._refresh_finished_at = round(time.time(), 3)
                self._refresh_ok = False
                self._refresh_message = "刷新线程启动失败"
            return self._fail(action, f"刷新线程启动失败：{exc!r}")
        return self._ok(action, started=True, seq=seq)

    def _do_sim_refresh(self, action: str = "sim_refresh") -> dict:
        service = self.sim
        if service is None:
            return self._fail(action, "SIM 查询服务未加载")
        result = service.query_async()
        if not result.get("ok"):
            return self._fail(action, str(result.get("error") or "SIM 查询启动失败"))
        extra = {key: value for key, value in result.items() if key != "ok"}
        return self._ok(action, **extra)

    def perform_action(self, data) -> tuple[int, dict]:
        """POST /action 的核心。返回 (HTTP 状态码, JSON 体)。"""
        if not isinstance(data, dict):
            return 400, {"ok": False, "error": "请求体必须是 JSON 对象"}
        raw_action = (data.get("action") or data.get("type")
                      or data.get("command") or data.get("name") or "")
        action = str(raw_action).strip().lower().replace("-", "_")
        if not action:
            return 400, {"ok": False, "error": "缺少 action 字段",
                         "known": sorted({"volume_step", "volume_mute", "volapp", "refresh",
                                          "sim_refresh",
                                          *MEDIA_ACTION_MAP})}
        target = str(data.get("target") or "").strip().lower().replace("-", "_")
        try:
            if action in ("volume_step", "volume"):
                return 200, self._do_volume_step(data)
            if action in ("volume_mute", "mute", "vol_mute"):
                return 200, self._do_volume_mute(data)
            if action in ("volapp", "volume_app", "app_volume", "session_volume"):
                return 200, self._do_volume_step(dict(data, target="app"))
            if action in ("media", "music", "media_action"):
                return 200, self._do_media_action(data, action)
            if action in MEDIA_ACTION_MAP:
                return 200, self._do_media_action(data, action, raw_value=action)
            if action in ("sim_refresh", "sim_query", "carrier_query"):
                return 200, self._do_sim_refresh(action)
            if action in ("refresh", "reload", "refresh_data"):
                if target in ("sim", "mobile", "carrier", "phone"):
                    return 200, self._do_sim_refresh(action)
                return 200, self._do_refresh(action)
            if action in ("quit", "exit", "shutdown"):
                try:
                    subprocess.Popen(
                        ["taskkill", "/F", "/IM", "LumenDesktopHost.exe"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        creationflags=0x08000000,
                    )
                except Exception as exc:
                    log(f"quit: taskkill failed: {exc!r}")
                threading.Timer(1.0, lambda: os._exit(0)).start()
                return 200, self._ok(action, note="WebView2 host shutdown requested")
            return 400, {"ok": False, "error": f"未知 action：{action}",
                         "known": sorted({"volume_step", "volume_mute", "volapp", "refresh",
                                          "sim_refresh",
                                          *MEDIA_ACTION_MAP})}
        except Exception as exc:
            log(f"/action {action} 异常：{exc!r}")
            log(traceback.format_exc(limit=3))
            return 500, {"ok": False, "action": action, "error": f"{type(exc).__name__}: {exc}"}

    # -- 版面（layout.json）----------------------------------------------

    def default_layout(self) -> dict:
        spans = {key: list(value) for key, value in self._default_spans.items()}
        return {
            "version": LAYOUT_VERSION,
            "saved": False,
            "updated": None,
            # 前端 web/app.js 需要至少一个有效字段才会锁定版面；给默认缩放即可，
            # 卡片位置由前端按自己的 6 列网格算（viewport 只有前端知道）。
            "scale": DEFAULT_WEB_SCALE,
            "positions": {},
            "spans": spans,
            "visible": {key: True for key in spans},
            "hidden": [],
        }

    def layout_saved(self) -> bool:
        try:
            return os.path.isfile(self.layout_path)
        except Exception:
            return False

    def get_layout(self) -> dict:
        with self._layout_lock:
            try:
                if os.path.isfile(self.layout_path):
                    with open(self.layout_path, "r", encoding="utf-8") as handle:
                        data = json.load(handle)
                    if isinstance(data, dict):
                        return data
                    log("layout.json 不是 JSON 对象，返回默认版面")
            except Exception as exc:
                log(f"读取 layout.json 失败，返回默认版面：{exc!r}")
            return self.default_layout()

    @staticmethod
    def _clean_positions(value) -> dict:
        if not isinstance(value, dict):
            raise ValueError("positions 必须是对象：{card: [x, y]}")
        cleaned = {}
        for key, position in value.items():
            if not isinstance(key, str):
                continue
            if position is None:
                cleaned[key] = None
                continue
            if (not isinstance(position, (list, tuple)) or len(position) != 2
                    or not all(isinstance(n, (int, float)) and not isinstance(n, bool)
                               for n in position)):
                raise ValueError(f"positions[{key}] 必须是 [x, y]")
            # 整数坐标存成整数（40 而不是 40.0），前端 parse 出来的 JSON 更干净
            cleaned[key] = [to_number(round(float(position[0]), 2)),
                            to_number(round(float(position[1]), 2))]
        return cleaned

    @staticmethod
    def _clean_spans(value) -> dict:
        if not isinstance(value, dict):
            raise ValueError("spans 必须是对象：{card: [宽, 高]}")
        cleaned = {}
        for key, span in value.items():
            if not isinstance(key, str):
                continue
            if not isinstance(span, (list, tuple)) or len(span) != 2:
                raise ValueError(f"spans[{key}] 必须是 [宽, 高]")
            try:
                width, height = int(span[0]), int(span[1])
            except (TypeError, ValueError):
                raise ValueError(f"spans[{key}] 必须是整数")
            cleaned[key] = [max(1, min(9, width)), max(1, min(9, height))]
        return cleaned

    def reset_layout(self) -> dict:
        """删掉保存的版面，回到默认（前端下次打开会重新布局）。"""
        with self._layout_lock:
            try:
                if os.path.isfile(self.layout_path):
                    os.remove(self.layout_path)
                    log("版面已重置（layout.json 已删除）")
            except Exception as exc:
                log(f"重置版面失败：{exc!r}")
            return self.default_layout()

    def save_layout(self, body) -> dict:
        """校验 + 合并 + 原子写 bridge/layout.json，返回保存后的版面。"""
        if not isinstance(body, dict):
            raise ValueError("请求体必须是 JSON 对象")
        if not body:
            raise ValueError("版面不能是空对象")

        with self._layout_lock:
            base = self.default_layout()
            try:
                if os.path.isfile(self.layout_path):
                    with open(self.layout_path, "r", encoding="utf-8") as handle:
                        saved = json.load(handle)
                    if isinstance(saved, dict):
                        base.update(saved)
            except Exception:
                pass

            clean_positions = self._clean_positions(body["positions"]) if "positions" in body else None
            clean_spans = self._clean_spans(body["spans"]) if "spans" in body else None
            visible_body = body.get("visible")
            hidden_body = body.get("hidden")

            visible = None
            if isinstance(visible_body, dict):
                visible = {str(key): bool(to_bool(value)) for key, value in visible_body.items()}
            elif isinstance(visible_body, (list, tuple)):
                visible = {str(key): True for key in visible_body if isinstance(key, str)}
            elif visible_body is not None:
                raise ValueError("visible 必须是对象 {card: true/false} 或卡片名数组")

            hidden = None
            if isinstance(hidden_body, (list, tuple)):
                hidden = [str(key) for key in hidden_body if isinstance(key, str)]
            elif hidden_body is not None:
                raise ValueError("hidden 必须是卡片名数组")

            layout = dict(base)
            if isinstance(layout.get("positions"), dict):
                positions = dict(layout["positions"])
            else:
                positions = {}
            spans = dict(layout.get("spans") or {})
            if not spans:
                spans = {key: list(value) for key, value in self._default_spans.items()}
            if isinstance(layout.get("visible"), dict):
                visible_map = dict(layout["visible"])
            else:
                visible_map = {key: True for key in spans}
            if isinstance(layout.get("hidden"), list):
                hidden_list = list(layout["hidden"])
            else:
                hidden_list = []

            if clean_positions is not None:
                positions.update(clean_positions)
            if clean_spans is not None:
                for key, span in clean_spans.items():
                    spans[key] = span
                    visible_map.setdefault(key, True)
            if visible is not None:
                visible_map.update(visible)
                hidden_list = [key for key, is_visible in visible_map.items() if not is_visible]
            if hidden is not None:
                hidden_list = hidden
                for key in hidden_list:
                    visible_map[key] = False

            # 内置的七张卡总是有 span / visible，避免前端拿到半套版面
            for key in self._default_spans:
                spans.setdefault(key, list(self._default_spans[key]))
                visible_map.setdefault(key, True)
                if key in hidden_list:
                    visible_map[key] = False
            hidden_list = [key for key, is_visible in visible_map.items() if not is_visible]

            layout.update({
                "version": LAYOUT_VERSION,
                "saved": True,
                "updated": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                "positions": positions,
                "spans": spans,
                "visible": visible_map,
                "hidden": hidden_list,
            })
            # 允许前端带自定义字段（主题、网格尺寸……）一并存下来
            for key, value in body.items():
                if key not in ("version", "saved", "updated", "positions", "spans",
                               "visible", "hidden"):
                    layout[key] = value

            directory = os.path.dirname(self.layout_path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            tmp_path = self.layout_path + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as handle:
                json.dump(layout, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
            os.replace(tmp_path, self.layout_path)
            log(f"版面已保存：{self.layout_path}")
            return layout


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

class BadRequest(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class BridgeHandler(BaseHTTPRequestHandler):
    server_version = "LumenBridge/" + SERVER_VERSION
    protocol_version = "HTTP/1.1"

    # -- 基础输出 ---------------------------------------------------------

    def _cors_headers(self) -> None:
        # 前端通常和 bridge 同源（WebView2 直接导航到 127.0.0.1:8765）；
        # 开发时用 file:// 打开 web/index.html 也能跨域调接口。
        self.send_header("Access-Control-Allow-Origin", "*")

    def _send_json(self, status: int, payload) -> None:
        body = json_bytes(payload)
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self._cors_headers()
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass

    def _send_bytes(self, status: int, body: bytes, content_type: str) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self._cors_headers()
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass

    def _send_text(self, status: int, text: str, content_type="text/plain; charset=utf-8") -> None:
        self._send_bytes(status, text.encode("utf-8"), content_type)

    def _send_error_json(self, status: int, message: str, **extra) -> None:
        payload = {"ok": False, "error": message}
        payload.update(extra)
        self._send_json(status, payload)

    def log_message(self, fmt: str, *args) -> None:
        try:
            bridge = getattr(self.server, "bridge", None)
            verbose = bool(getattr(bridge, "verbose", False))
            message = fmt % args
            # 前端每秒轮询一次 /state，正常运行时不刷日志
            if not verbose and " /state " in message:
                return
            log(f"{self.address_string()} {message}")
        except Exception:
            pass

    # -- 请求体 -----------------------------------------------------------

    def _read_body(self) -> bytes:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            return b""
        try:
            length = int(raw_length)
        except (TypeError, ValueError):
            raise BadRequest("Content-Length 无效")
        if length < 0:
            raise BadRequest("Content-Length 无效")
        if length == 0:
            return b""
        if length > MAX_BODY_BYTES:
            raise BadRequest(f"请求体过大（上限 {MAX_BODY_BYTES} 字节）", status=413)
        data = self.rfile.read(length)
        if len(data) != length:
            raise BadRequest("请求体不完整")
        return data

    def _read_json(self):
        raw = self._read_body()
        if not raw.strip():
            return {}
        charset = "utf-8"
        content_type = (self.headers.get("Content-Type") or "").lower()
        if "charset=" in content_type:
            charset = content_type.split("charset=", 1)[1].split(";")[0].strip() or "utf-8"
        try:
            text = raw.decode(charset, "replace")
        except LookupError:
            text = raw.decode("utf-8", "replace")
        if "application/x-www-form-urlencoded" in content_type:
            fields = parse_qs(text, keep_blank_values=True)
            return {key: values[0] for key, values in fields.items() if values}
        try:
            return json.loads(text)
        except Exception as exc:
            raise BadRequest(f"JSON 解析失败：{exc}")

    # -- 静态文件 ---------------------------------------------------------

    def _serve_static(self, relative: str) -> None:
        bridge: Bridge = self.server.bridge
        root = bridge.web_dir
        if not os.path.isdir(root):
            self._send_text(
                503,
                f"前端目录不存在：{root}\n\n"
                "把 web/index.html 放到该目录后刷新即可；bridge 本身已正常运行。\n"
                f"接口自检：GET http://{bridge.host}:{bridge.port}/health\n",
            )
            return

        relative = (relative or "").replace("\\", "/").strip("/")
        if not relative:
            relative = "index.html"
        parts = [part for part in relative.split("/") if part not in ("", ".")]
        if any(part == ".." for part in parts) or "\x00" in relative:
            self._send_error_json(403, "非法路径")
            return
        full_path = os.path.abspath(os.path.join(root, *parts))
        try:
            inside = os.path.commonpath([root, full_path]) == root
        except ValueError:
            inside = False
        if not inside:
            self._send_error_json(403, "非法路径")
            return
        if os.path.isdir(full_path):
            full_path = os.path.join(full_path, "index.html")
        if not os.path.isfile(full_path):
            if relative in ("index.html", ""):
                self._send_text(
                    503,
                    "web/index.html 还没就绪。\n\n"
                    f"目录：{root}\n"
                    "前端文件放进去后刷新即可，无需重启 bridge。\n",
                )
            else:
                self._send_text(404, f"Not found: /{relative}")
            return
        content_type = MIME_OVERRIDES.get(os.path.splitext(full_path)[1].lower())
        if content_type is None:
            guessed = mimetypes.guess_type(full_path)[0] or "application/octet-stream"
            if guessed.startswith("text/"):
                guessed += "; charset=utf-8"
            content_type = guessed
        try:
            with open(full_path, "rb") as handle:
                data = handle.read()
        except OSError as exc:
            self._send_error_json(500, f"读取文件失败：{exc}")
            return
        self._send_bytes(200, data, content_type)

    # -- 路由 -------------------------------------------------------------

    def do_OPTIONS(self) -> None:
        try:
            self.send_response(204)
            self._cors_headers()
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Max-Age", "86400")
            self.send_header("Content-Length", "0")
            self.end_headers()
        except (BrokenPipeError, ConnectionAbortedError):
            pass

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        bridge: Bridge = self.server.bridge
        try:
            parsed = urlsplit(self.path)
            path = unquote(parsed.path or "/")
            query = parse_qs(parsed.query)

            if path in ("/health", "/healthz", "/api/health"):
                self._send_json(200, bridge.health())
                return
            if path in ("/state", "/api/state"):
                self._send_json(200, bridge.snapshot())
                return
            if path in ("/layout", "/api/layout"):
                if query.get("reset", ["0"])[0] in ("1", "true", "yes"):
                    self._send_json(200, bridge.reset_layout())
                    return
                self._send_json(200, bridge.get_layout())
                return
            if path in ("/lyrics", "/api/lyrics"):
                title = (query.get("title") or [""])[0]
                artist = (query.get("artist") or [""])[0]
                duration = (query.get("duration") or [None])[0]
                try:
                    payload = bridge.lyrics.get(title, artist, duration)
                except Exception as exc:
                    log(f"/lyrics 异常：{exc!r}")
                    payload = {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                               "lines": [], "synced": False}
                self._send_json(200, payload)
                return
            if path.startswith("/api/"):
                self._send_error_json(404, f"未知接口：{path}",
                                      endpoints=["/health", "/state", "/layout", "/action"])
                return
            if path in ("/", ""):
                self._serve_static("index.html")
                return
            self._serve_static(path.lstrip("/"))
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass
        except Exception as exc:
            log(f"GET {self.path} 异常：{exc!r}")
            log(traceback.format_exc(limit=3))
            self._send_error_json(500, f"{type(exc).__name__}: {exc}")

    def do_POST(self) -> None:
        bridge: Bridge = self.server.bridge
        try:
            parsed = urlsplit(self.path)
            path = unquote(parsed.path or "/")
            if path in ("/action", "/api/action"):
                try:
                    data = self._read_json()
                except BadRequest as exc:
                    self._send_error_json(exc.status, str(exc))
                    return
                status, payload = bridge.perform_action(data)
                self._send_json(status, payload)
                return
            if path in ("/layout", "/api/layout"):
                try:
                    data = self._read_json()
                except BadRequest as exc:
                    self._send_error_json(exc.status, str(exc))
                    return
                try:
                    layout = bridge.save_layout(data)
                except ValueError as exc:
                    self._send_error_json(400, str(exc))
                    return
                except Exception as exc:
                    log(f"保存版面异常：{exc!r}")
                    self._send_error_json(500, f"保存版面失败：{exc}")
                    return
                self._send_json(200, {"ok": True, "layout": layout})
                return
            if path in ("/refresh", "/api/refresh"):
                status, payload = 200, bridge._do_refresh("refresh")
                self._send_json(status, payload)
                return
            self._send_error_json(404, f"未知接口：{path}",
                                  endpoints=["/action", "/layout"])
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass
        except Exception as exc:
            log(f"POST {self.path} 异常：{exc!r}")
            log(traceback.format_exc(limit=3))
            self._send_error_json(500, f"{type(exc).__name__}: {exc}")


class BridgeHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    # 注意：Windows 的 SO_REUSEADDR 允许两个进程同时 bind 同一端口，请求会
    # 悄悄落到其中一个；所以 Windows 上关掉，端口被占时启动直接失败报错，
    # 而不是两个服务各回一半请求。POSIX 上保留以便快速重启。
    allow_reuse_address = os.name != "nt"

    def __init__(self, server_address, handler_class, bridge: Bridge):
        self.bridge = bridge
        super().__init__(server_address, handler_class)

    def handle_error(self, request, client_address):
        """浏览器/WebView 刷新时断开连接很常见，不要往 stderr 刷长 traceback。"""
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return
        log(f"连接 {client_address} 处理异常：{exc!r}")
        log(traceback.format_exc(limit=3))


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def create_server(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
                  bridge: Bridge | None = None, **bridge_kwargs) -> BridgeHTTPServer:
    """建好（但不启动）HTTP 服务；launcher / 测试脚本可直接复用。"""
    bridge = bridge or Bridge(**bridge_kwargs)
    bridge.host = host
    bridge.port = port
    httpd = BridgeHTTPServer((host, int(port)), BridgeHandler, bridge)
    return httpd


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Lumen 桌面小组件 Python 数据桥（仅监听本机回环地址）",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--host", default=os.environ.get("LUMEN_BRIDGE_HOST") or DEFAULT_HOST,
                        help="监听地址（不要改成 0.0.0.0，本服务没有鉴权）")
    parser.add_argument("--port", type=int,
                        default=int(os.environ.get("LUMEN_BRIDGE_PORT") or DEFAULT_PORT),
                        help="监听端口")
    parser.add_argument("--web-dir", default=None, help="前端静态目录（默认 <workspace>/web）")
    parser.add_argument("--widget-dir", default=None,
                        help="desktop-widget 目录（widget.py / cards.py 所在处）")
    parser.add_argument("--layout", default=None, help="版面文件路径（默认 bridge/layout.json）")
    parser.add_argument("--no-data", action="store_true",
                        help="不加载 widget/cards 数据层，只提供静态文件与 /health（调试前端用）")
    parser.add_argument("--verbose", action="store_true",
                        help="把前端每秒一次的 GET /state 也打进日志（默认不打印）")
    return parser


def main(argv=None) -> int:
    args = build_arg_parser().parse_args(argv)
    log(f"{APP_NAME} v{SERVER_VERSION}：加载数据层（{args.widget_dir or DEFAULT_WIDGET_DIR}）")
    bridge = Bridge(
        widget_dir=args.widget_dir,
        web_dir=args.web_dir,
        layout_path=args.layout,
        enable_upstream=not args.no_data,
    )
    bridge.verbose = bool(args.verbose)
    try:
        httpd = BridgeHTTPServer((args.host, args.port), BridgeHandler, bridge)
    except OSError as exc:
        log(f"监听 {args.host}:{args.port} 失败：{exc}")
        log("端口可能已被占用；换一个端口：python bridge/server.py --port 8766")
        bridge.shutdown()
        return 1
    bridge.host, bridge.port = args.host, httpd.server_address[1]
    url = f"http://{bridge.host}:{bridge.port}/"
    print("=" * 64, flush=True)
    print(f" Lumen bridge v{SERVER_VERSION}", flush=True)
    print(f" web     : {bridge.web_dir}", flush=True)
    print(f" widget  : {bridge.widget_dir}", flush=True)
    print(f" layout  : {bridge.layout_path}", flush=True)
    print(f" data    : {'ready' if bridge.upstream_error is None else 'DEGRADED — ' + bridge.upstream_error}", flush=True)
    print(f" serving : {url}", flush=True)
    print(f" API     : GET /health /state /layout   POST /action /layout", flush=True)
    print("=" * 64, flush=True)
    try:
        httpd.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        log("收到 Ctrl+C，准备退出")
    finally:
        try:
            httpd.server_close()
        except Exception:
            pass
        bridge.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
