#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ZTE USB MiFi / SIM 流量与话费查询服务。

只用 Python 标准库，直接读取 ZTE USB 网关的本机管理接口：

* /reqproc/proc_get  套餐流量、信号、运营商、月统计
* /reqproc/proc_post 向运营商服务号码发送官方查询短信

余额和套餐余量来自运营商回复短信；不会伪造数额，也不会把整条短信暴露给前端。
"""

from __future__ import annotations

import copy
import base64
import datetime as _dt
import http.cookiejar
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


DEFAULT_DEVICE_URL = "http://192.168.0.1"
DEFAULT_QUERY_TIMEOUT = 18.0
DEFAULT_QUERY_COOLDOWN = 120.0

# 短信营业厅的公开查询指令。结果以运营商实际回复为准，地方菜单可能不同。
CARRIER_PROFILES = {
    "telecom": {
        "label": "中国电信", "number": "10001",
        "balance_code": "102", "usage_code": "108",
    },
    "mobile": {
        "label": "中国移动", "number": "10086",
        "balance_code": "101", "usage_code": "CXLL",
    },
    "unicom": {
        "label": "中国联通", "number": "10010",
        "balance_code": "102", "usage_code": "CXLL",
    },
    "broadnet": {
        "label": "中国广电", "number": "10099",
        "balance_code": "", "usage_code": "",
    },
}

_STATUS_KEYS = (
    "modem_main_state,pin_status,network_provider,network_type,"
    "sub_network_type,signalbar,rssi,rscp,lte_rsrp,ppp_status,simcard_roam,"
    "realtime_tx_bytes,realtime_rx_bytes,realtime_time,realtime_tx_thrpt,"
    "realtime_rx_thrpt,monthly_rx_bytes,monthly_tx_bytes,monthly_time,"
    "date_month,data_volume_limit_switch,data_volume_limit_unit,"
    "data_volume_limit_size,data_volume_alert_percent"
)


def _number(value):
    """把网关返回的字符串安全转成数字；空串保留 None。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        text = str(value).strip()
        if not text:
            return None
        number = float(text)
        return int(number) if number.is_integer() else number
    except (TypeError, ValueError):
        return None


def _carrier_key(name: str) -> str:
    text = str(name or "").strip().lower().replace(" ", "")
    if "telecom" in text or "中国电信" in text or text in ("ct", "ctcc", "chinatelecom"):
        return "telecom"
    if "mobile" in text or "中国移动" in text or "cmcc" in text:
        return "mobile"
    if "unicom" in text or "中国联通" in text or "cucc" in text:
        return "unicom"
    if "broadnet" in text or "广电" in text:
        return "broadnet"
    return ""


def _carrier_label(key: str, raw: str = "") -> str:
    if key in CARRIER_PROFILES:
        return CARRIER_PROFILES[key]["label"]
    return str(raw or "").strip() or "蜂窝网络"


def _decode_sms_hex(content) -> str:
    """ZTE 短信内容通常为 UTF-16BE 的十六进制串；也兼容已是明文的响应。"""
    text = str(content or "")
    compact = re.sub(r"\s+", "", text)
    if not compact or len(compact) % 4 or not re.fullmatch(r"[0-9A-Fa-f]+", compact):
        return text.strip()
    chars = []
    try:
        for index in range(0, len(compact), 4):
            code = int(compact[index:index + 4], 16)
            if code not in (0, 9):
                chars.append(chr(code))
    except (ValueError, OverflowError):
        return text.strip()
    return "".join(chars).strip()


def _to_gb(value, unit: str):
    amount = _number(value)
    if amount is None:
        return None
    factor = {"MB": 1.0 / 1024.0, "GB": 1.0, "TB": 1024.0}.get(unit.upper())
    return round(float(amount) * factor, 4) if factor else None


def parse_carrier_message(text: str) -> dict:
    """从运营商短信中只提取余额、消费和套餐流量，不保留无关内容。"""
    normalized = str(text or "").replace("：", ":").replace("，", ",")
    normalized = re.sub(r"[ \t\r\f\v]+", "", normalized)
    num = r"([0-9]+(?:\.[0-9]+)?)"
    signed = r"(-?[0-9]+(?:\.[0-9]+)?)"
    unit = r"(TB|GB|MB)"
    out = {}

    patterns = (
        rf"(?:可用余额|账户余额|当前余额|话费余额|余额)[^0-9-]{{0,10}}{signed}(?:元|￥|¥)",
        rf"(?:余额)[^0-9-]{{0,10}}{signed}(?:元|￥|¥)",
    )
    for pattern in patterns:
        match = re.search(pattern, normalized, re.I)
        if match:
            out["balance_amount"] = round(float(match.group(1)), 2)
            break

    spend = re.search(
        rf"(?:本月消费|当月消费|本月已消费|实时话费|当月话费)[^0-9]{{0,10}}{num}(?:元|￥|¥)",
        normalized,
        re.I,
    )
    if spend:
        out["monthly_spend"] = round(float(spend.group(1)), 2)

    total = (
        re.search(
            rf"(?:本月共有|本月总共有|套餐内共有|套餐内每月共有)(?:通用|国内|定向)?流量{num}{unit}",
            normalized,
            re.I,
        )
        or re.search(
            rf"(?:套餐总流量|本月总流量|流量总量)[^0-9]{{0,8}}{num}{unit}",
            normalized,
            re.I,
        )
    )
    if total:
        out["plan_total_gb"] = _to_gb(total.group(1), total.group(2))

    remaining = re.search(
        rf"(?:剩余(?:通用|国内)?(?:流量)?|流量剩余|剩余流量|流量余额)[^0-9]{{0,8}}{num}{unit}",
        normalized,
        re.I,
    )
    if remaining:
        out["plan_remaining_gb"] = _to_gb(remaining.group(1), remaining.group(2))
    return {key: value for key, value in out.items() if value is not None}


def unavailable_snapshot(message: str = "未检测到可查询的 SIM 设备") -> dict:
    return {
        "enabled": False,
        "available": False,
        "connected": False,
        "device_url": "",
        "device_name": "SIM 查询未启用",
        "carrier": "",
        "carrier_key": "",
        "network_type": "",
        "sub_network_type": "",
        "signal_bars": None,
        "signal_max": 5,
        "rsrp": None,
        "rssi": None,
        "roaming": False,
        "sim_state": "",
        "monthly_rx_bytes": 0,
        "monthly_tx_bytes": 0,
        "monthly_total_bytes": 0,
        "monthly_used_gb": None,
        "session_rx_bytes": 0,
        "session_tx_bytes": 0,
        "session_seconds": 0,
        "download_bps": 0,
        "upload_bps": 0,
        "plan_total_gb": None,
        "plan_remaining_gb": None,
        "plan_used_gb": None,
        "plan_remaining_percent": None,
        "balance_amount": None,
        "monthly_spend": None,
        "balance_updated": "",
        "plan_updated": "",
        "updated_at": "",
        "stale": False,
        "error": message,
        "message": message,
        "query": {
            "running": False,
            "seq": 0,
            "started_at": None,
            "finished_at": None,
            "ok": None,
            "message": "",
        },
    }


class SimService:
    """后台维护 SIM 网关流量快照，并串行执行运营商短信查询。"""

    def __init__(self, cfg: dict, logger=None):
        raw = cfg.get("sim") if isinstance(cfg, dict) else None
        self.cfg = copy.deepcopy(raw) if isinstance(raw, dict) else {}
        self.log = logger or (lambda _message: None)
        self.enabled = self.cfg.get("enabled", True) is not False
        self.device_url = str(
            self.cfg.get("device_url") or DEFAULT_DEVICE_URL
        ).rstrip("/")
        self.poll_seconds = max(1.5, float(self.cfg.get("poll_seconds") or 2.0))
        self.message_poll_seconds = max(
            8.0, float(self.cfg.get("message_poll_seconds") or 15.0)
        )
        self.http_timeout = max(
            1.0, min(8.0, float(self.cfg.get("http_timeout_seconds") or 3.0))
        )
        self.query_timeout = max(
            8.0, min(45.0, float(self.cfg.get("query_timeout_seconds") or DEFAULT_QUERY_TIMEOUT))
        )
        self.query_cooldown = max(
            0.0, float(self.cfg.get("query_cooldown_seconds") or DEFAULT_QUERY_COOLDOWN)
        )
        self.send_retries = max(1, min(3, int(self.cfg.get("send_retries") or 1)))
        self.auto_query_on_start = bool(self.cfg.get("auto_query_on_start", False))
        self.admin_password = str(self.cfg.get("admin_password") or "admin")
        self.cache_path = str(
            self.cfg.get("cache_path")
            or os.path.join(
                os.environ.get("APPDATA") or os.path.expanduser("~"),
                "LumenDesktopCards",
                "sim-cache.json",
            )
        )

        self._lock = threading.RLock()
        self._http_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._query_thread = None
        self._query_running = False
        self._query_seq = 0
        self._last_query_finished = 0.0
        self._last_message_poll = 0.0
        self._last_cache_save = 0.0
        self._last_traffic_live = 0.0
        self._balance_message_id = 0
        self._plan_message_id = 0
        self._logged_in = False
        self._cookie_jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self._cookie_jar)
        )
        self._state = unavailable_snapshot(
            "正在连接 SIM 网关…" if self.enabled else "SIM 查询已关闭"
        )
        self._state["enabled"] = bool(self.enabled)
        self._state["device_url"] = self.device_url if self.enabled else ""
        self._state["device_name"] = "USB 移动宽带网关" if self.enabled else "SIM 查询未启用"
        self._load_cache()

    # -- HTTP -------------------------------------------------------------

    def _headers(self) -> dict:
        return {
            "User-Agent": "Mozilla/5.0 LumenDesktopCards/1.0",
            "Accept": "application/json,text/plain,*/*",
            "Referer": self.device_url + "/index.html",
        }

    def _get_json(self, path: str, query: dict | None = None, timeout=None):
        url = self.device_url + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        request = urllib.request.Request(url, headers=self._headers())
        with self._http_lock, self._opener.open(
            request, timeout=timeout or self.http_timeout
        ) as response:
            raw = response.read().decode("utf-8", "replace")
        return json.loads(raw) if raw.strip() else {}

    def _post_form(self, path: str, data: dict, timeout=None):
        encoded = urllib.parse.urlencode(data).encode("utf-8")
        headers = self._headers()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        request = urllib.request.Request(
            self.device_url + path, data=encoded, headers=headers, method="POST"
        )
        with self._http_lock, self._opener.open(
            request, timeout=timeout or self.http_timeout
        ) as response:
            raw = response.read().decode("utf-8", "replace")
        return json.loads(raw) if raw.strip() else {}

    def _ensure_login(self) -> bool:
        """ZTE 的短信发送/收件箱接口要求后台会话；普通状态接口不要求。"""
        if self._logged_in:
            return True
        current = self._get_json(
            "/reqproc/proc_get", {"cmd": "loginfo", "multi_data": 1}
        )
        if isinstance(current, dict) and current.get("loginfo") == "ok":
            self._logged_in = True
            return True
        encoded = base64.b64encode(self.admin_password.encode("utf-8")).decode("ascii")
        response = self._post_form(
            "/reqproc/proc_post", {"goformId": "LOGIN", "password": encoded}
        )
        if isinstance(response, dict) and str(response.get("result")) in ("0", "4"):
            self._logged_in = True
            self.log("SIM 网关后台会话已登录")
            return True
        self._logged_in = False
        raise RuntimeError("SIM 网关后台登录失败，请检查 sim.admin_password")

    # -- Lifecycle --------------------------------------------------------

    def start(self) -> None:
        if not self.enabled or (self._thread and self._thread.is_alive()):
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="lumen-sim-monitor", daemon=True
        )
        self._thread.start()
        if self.auto_query_on_start:
            self.query_async()

    def close(self) -> None:
        self._stop.set()
        for thread in (self._thread, self._query_thread):
            if thread and thread.is_alive() and thread is not threading.current_thread():
                thread.join(timeout=1.5)
        self._save_cache(force=True)

    # -- Small, non-identifying cache ------------------------------------

    _CACHE_FIELDS = (
        "carrier", "carrier_key", "carrier_label", "network_type",
        "sub_network_type", "signal_bars", "rsrp", "rssi",
        "monthly_rx_bytes", "monthly_tx_bytes", "monthly_total_bytes",
        "monthly_used_gb", "plan_total_gb", "plan_remaining_gb",
        "plan_used_gb", "plan_remaining_percent", "balance_amount",
        "monthly_spend", "balance_updated", "plan_updated",
    )

    def _load_cache(self) -> None:
        if not self.enabled:
            return
        try:
            with open(self.cache_path, "r", encoding="utf-8") as handle:
                cached = json.load(handle)
        except Exception:
            return
        if not isinstance(cached, dict):
            return
        with self._lock:
            for key in self._CACHE_FIELDS:
                if key in cached:
                    self._state[key] = cached[key]
            self._balance_message_id = int(_number(cached.get("balance_message_id")) or 0)
            self._plan_message_id = int(_number(cached.get("plan_message_id")) or 0)
            self._recalculate_plan()
            self._state["message"] = "正在读取 SIM 网关，先显示上次真实结果"

    def _save_cache(self, force: bool = False) -> None:
        now = time.time()
        if not self.enabled or (not force and now - self._last_cache_save < 20.0):
            return
        with self._lock:
            payload = {key: self._state.get(key) for key in self._CACHE_FIELDS}
            payload["balance_message_id"] = int(self._balance_message_id)
            payload["plan_message_id"] = int(self._plan_message_id)
        try:
            folder = os.path.dirname(self.cache_path)
            if folder:
                os.makedirs(folder, exist_ok=True)
            temp = self.cache_path + ".tmp"
            with open(temp, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
            os.replace(temp, self.cache_path)
            self._last_cache_save = now
        except Exception:
            pass

    def alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._poll_device()
                now = time.monotonic()
                if now - self._last_message_poll >= self.message_poll_seconds:
                    self._scan_messages(apply=True)
                    self._last_message_poll = now
            except Exception as exc:
                self._set_device_error(exc)
            self._stop.wait(self.poll_seconds)

    # -- Device polling ---------------------------------------------------

    def _poll_device(self) -> None:
        try:
            self._ensure_login()
        except Exception:
            # 状态接口通常是公开的；登录失败时仍继续读信号和流量。
            pass
        raw = self._get_json(
            "/reqproc/proc_get", {"cmd": _STATUS_KEYS, "multi_data": 1}
        )
        if not isinstance(raw, dict) or not raw:
            raise RuntimeError("SIM 网关返回空数据")
        with self._lock:
            state = self._state
            state.update({
                "enabled": True,
                "available": True,
                "connected": str(raw.get("ppp_status") or "") == "ppp_connected",
                "updated_at": _dt.datetime.now().strftime("%H:%M:%S"),
                "stale": False,
                "error": "",
                "message": "",
            })
            # 固件在连续轮询或切换基站时会间歇性地把部分键返回空串。
            # 空串是“本次没给”，不能当成“套餐归零/运营商消失”。
            def present(key):
                value = raw.get(key)
                return value is not None and str(value).strip() != ""

            if present("network_provider"):
                carrier_raw = str(raw.get("network_provider") or "")
                carrier_key = _carrier_key(carrier_raw)
                state["carrier"] = carrier_raw
                state["carrier_key"] = carrier_key
                state["carrier_label"] = _carrier_label(carrier_key, carrier_raw)
            if present("network_type"):
                state["network_type"] = str(raw.get("network_type") or "")
            if present("sub_network_type"):
                state["sub_network_type"] = str(raw.get("sub_network_type") or "")
            if present("signalbar"):
                state["signal_bars"] = int(_number(raw.get("signalbar")) or 0)
            if present("lte_rsrp"):
                state["rsrp"] = _number(raw.get("lte_rsrp"))
            if present("rssi"):
                state["rssi"] = _number(raw.get("rssi"))
            if present("simcard_roam"):
                state["roaming"] = str(raw.get("simcard_roam") or "").lower() in ("roaming", "r")
            if present("modem_main_state"):
                state["sim_state"] = str(raw.get("modem_main_state") or "")
            if present("monthly_rx_bytes") or present("monthly_tx_bytes"):
                rx = int(_number(raw.get("monthly_rx_bytes")) or 0)
                tx = int(_number(raw.get("monthly_tx_bytes")) or 0)
                total = rx + tx
                self._last_traffic_live = time.time()
                state["monthly_rx_bytes"] = rx
                state["monthly_tx_bytes"] = tx
                state["monthly_total_bytes"] = total
                state["monthly_used_gb"] = round(total / 1073741824.0, 4)
            if present("realtime_rx_bytes"):
                state["session_rx_bytes"] = int(_number(raw.get("realtime_rx_bytes")) or 0)
            if present("realtime_tx_bytes"):
                state["session_tx_bytes"] = int(_number(raw.get("realtime_tx_bytes")) or 0)
            if present("realtime_time"):
                state["session_seconds"] = int(_number(raw.get("realtime_time")) or 0)
            if present("realtime_rx_thrpt"):
                state["download_bps"] = int(_number(raw.get("realtime_rx_thrpt")) or 0)
            if present("realtime_tx_thrpt"):
                state["upload_bps"] = int(_number(raw.get("realtime_tx_thrpt")) or 0)
            self._recalculate_plan()
        self._save_cache()

    def _set_device_error(self, exc: Exception) -> None:
        with self._lock:
            self._state.update({
                "available": False,
                "connected": False,
                "stale": True,
                "error": f"无法连接 SIM 网关：{exc}",
                "message": "设备暂时离线，保留上次结果",
            })

    def _recalculate_plan(self) -> None:
        state = self._state
        total = state.get("plan_total_gb")
        remaining = state.get("plan_remaining_gb")
        if total is None or remaining is None:
            return
        total_f = float(total)
        remaining_f = max(0.0, min(float(remaining), total_f))
        state["plan_total_gb"] = round(total_f, 4)
        state["plan_remaining_gb"] = round(remaining_f, 4)
        state["plan_used_gb"] = round(max(0.0, total_f - remaining_f), 4)
        state["plan_remaining_percent"] = (
            round(remaining_f / total_f * 100.0, 1) if total_f > 0 else None
        )

    # -- Carrier SMS ------------------------------------------------------

    def _profile(self) -> dict:
        with self._lock:
            key = self._state.get("carrier_key") or ""
        profile = dict(CARRIER_PROFILES.get(key) or {})
        for field, config_key in (
            ("number", "query_number"),
            ("balance_code", "balance_code"),
            ("usage_code", "usage_code"),
        ):
            override = self.cfg.get(config_key)
            if override is not None and str(override).strip() != "":
                profile[field] = str(override).strip()
        return profile

    def _fetch_messages(self) -> list[dict]:
        self._ensure_login()
        query = {
            "cmd": "sms_data_total",
            "page": 0,
            "data_per_page": 500,
            "mem_store": 1,
            "tags": 10,
            "order_by": "order by id desc",
        }
        raw = self._get_json("/reqproc/proc_get", query)
        # 设备重启/会话超时后，旧 Cookie 不会报 401，而是静默返回空列表。
        if isinstance(raw, dict) and not raw.get("messages"):
            self._logged_in = False
            self._ensure_login()
            raw = self._get_json("/reqproc/proc_get", query)
        messages = raw.get("messages") if isinstance(raw, dict) else None
        return [row for row in (messages or []) if isinstance(row, dict)]

    @staticmethod
    def _message_id(row: dict) -> int:
        value = _number(row.get("id"))
        return int(value) if value is not None else -1

    def _sender_matches(self, row: dict, number: str) -> bool:
        actual = re.sub(r"\D", "", str(row.get("number") or ""))
        wanted = re.sub(r"\D", "", str(number or ""))
        return bool(actual and wanted and actual.endswith(wanted))

    @staticmethod
    def _message_hm(row: dict) -> str:
        date = str(row.get("date") or "")
        parts = re.split(r"[,;]", date)
        if len(parts) >= 6:
            return f"{parts[3].zfill(2)}:{parts[4].zfill(2)}"
        return _dt.datetime.now().strftime("%H:%M")

    def _scan_messages(self, apply: bool) -> list[tuple[int, str, dict]]:
        profile = self._profile()
        number = profile.get("number") or "10001"
        parsed_rows = []
        try:
            messages = self._fetch_messages()
        except Exception:
            return parsed_rows
        for row in sorted(messages, key=self._message_id):
            if str(row.get("tag") or "") != "1" or not self._sender_matches(row, number):
                continue
            text = _decode_sms_hex(row.get("content"))
            with self._lock:
                if not self._state.get("carrier_key"):
                    inferred = (
                        "telecom" if "中国电信" in text else
                        "mobile" if "中国移动" in text else
                        "unicom" if "中国联通" in text else
                        "broadnet" if "中国广电" in text else ""
                    )
                    if inferred:
                        self._state["carrier_key"] = inferred
                        self._state["carrier_label"] = _carrier_label(inferred)
            parsed = parse_carrier_message(text)
            if not parsed:
                continue
            parsed_rows.append((self._message_id(row), text, parsed))
            if apply:
                self._apply_parsed(parsed, self._message_hm(row), self._message_id(row))
        return parsed_rows

    def _apply_parsed(self, parsed: dict, hm: str, message_id: int | None = None) -> None:
        with self._lock:
            state = self._state
            newer_balance = message_id is None or message_id >= self._balance_message_id
            newer_plan = message_id is None or message_id >= self._plan_message_id
            if ("balance_amount" in parsed or "monthly_spend" in parsed) and newer_balance:
                if "balance_amount" in parsed:
                    state["balance_amount"] = parsed["balance_amount"]
                state["balance_updated"] = hm
                if "monthly_spend" in parsed:
                    state["monthly_spend"] = parsed["monthly_spend"]
                if message_id is not None:
                    self._balance_message_id = message_id
            if ("plan_total_gb" in parsed or "plan_remaining_gb" in parsed) and newer_plan:
                if "plan_total_gb" in parsed:
                    state["plan_total_gb"] = parsed["plan_total_gb"]
                if "plan_remaining_gb" in parsed:
                    state["plan_remaining_gb"] = parsed["plan_remaining_gb"]
                state["plan_updated"] = hm
                if message_id is not None:
                    self._plan_message_id = message_id
            self._recalculate_plan()
        self._save_cache(force=True)

    def _delete_failed_messages(self, ids: list[int]) -> None:
        """清掉本服务产生的 tag=3 失败记录，不碰用户的正常短信。"""
        clean = [str(int(value)) for value in ids if int(value) > 0]
        if not clean:
            return
        try:
            self._post_form(
                "/reqproc/proc_post",
                {
                    "goformId": "DELETE_SMS",
                    "msg_id": ";".join(clean) + ";",
                    "notCallback": "true",
                },
            )
        except Exception:
            pass

    def _send_query(self, number: str, code: str) -> tuple[bool, str, int]:
        self._ensure_login()
        messages = self._fetch_messages()
        baseline = max([self._message_id(row) for row in messages] or [0])
        now = _dt.datetime.now()
        sms_time = (
            f"{now.year % 100:02d};{now.month:02d};{now.day:02d};"
            f"{now.hour:02d};{now.minute:02d};{now.second:02d};+8"
        )
        hex_body = "".join(f"{ord(char):04X}" for char in code)
        form = {
            "goformId": "SEND_SMS",
            "notCallback": "true",
            "Number": str(number),
            "sms_time": sms_time,
            "MessageBody": hex_body,
            "ID": "-1",
            "encode_type": "GSM7_default",
        }
        response = self._post_form("/reqproc/proc_post", form)
        if not isinstance(response, dict) or response.get("result") != "success":
            # 会话过期时 POST 只返回 result!=success，不返回 401；重新登录一次。
            self._logged_in = False
            self._ensure_login()
            response = self._post_form("/reqproc/proc_post", form)
        if not isinstance(response, dict) or response.get("result") != "success":
            return False, "网关未接受短信查询", baseline
        # result=success only means queued. A rejected row is stored as tag=3.
        deadline = time.time() + 8.0
        while time.time() < deadline:
            try:
                rows = self._fetch_messages()
            except Exception:
                rows = []
            outgoing = [
                row for row in rows
                if self._message_id(row) > baseline
                and self._sender_matches(row, number)
                and str(row.get("tag") or "") in ("2", "3")
            ]
            if outgoing:
                newest = max(outgoing, key=self._message_id)
                if str(newest.get("tag") or "") == "2":
                    return True, "", baseline
                self._delete_failed_messages([self._message_id(newest)])
                return False, "运营商网关拒绝发送", baseline
            time.sleep(0.5)
        return False, "短信发送状态超时", baseline

    def _wait_reply(self, kind: str, number: str, baseline: int) -> dict | None:
        deadline = time.time() + self.query_timeout
        while time.time() < deadline and not self._stop.is_set():
            try:
                rows = self._fetch_messages()
            except Exception:
                rows = []
            new_rows = sorted(
                [
                    row for row in rows
                    if self._message_id(row) > baseline
                    and self._sender_matches(row, number)
                    and str(row.get("tag") or "") == "1"
                ],
                key=self._message_id,
            )
            for row in new_rows:
                parsed = parse_carrier_message(_decode_sms_hex(row.get("content")))
                relevant = (
                    ("balance_amount" in parsed or "monthly_spend" in parsed)
                    if kind == "balance" else
                    ("plan_total_gb" in parsed or "plan_remaining_gb" in parsed)
                )
                if relevant:
                    self._apply_parsed(parsed, self._message_hm(row), self._message_id(row))
                    return parsed
            time.sleep(0.8)
        return None

    def _request_kind(self, kind: str, code: str, number: str) -> tuple[bool, str]:
        if not code:
            return False, "未配置查询指令"
        last_error = ""
        for attempt in range(self.send_retries):
            try:
                sent, error, baseline = self._send_query(number, code)
            except Exception as exc:
                sent, error, baseline = False, f"短信查询失败：{exc}", 0
            if not sent:
                last_error = error
                if attempt + 1 < self.send_retries:
                    time.sleep(1.5)
                    continue
                return False, last_error
            reply = self._wait_reply(kind, number, baseline)
            if reply:
                return True, ""
            return False, "运营商回复超时"
        return False, last_error or "查询失败"

    def _query_worker(self, seq: int) -> None:
        # 先吸收收件箱里已有的官方回复，断网或运营商拒绝发送时仍有真实结果。
        self._scan_messages(apply=True)
        profile = self._profile()
        number = str(profile.get("number") or "")
        balance_code = str(profile.get("balance_code") or "")
        usage_code = str(profile.get("usage_code") or "")
        if not number or (not balance_code and not usage_code):
            self._finish_query(seq, False, "当前运营商没有可用的短信查询指令")
            return

        outcomes = []
        if balance_code:
            ok, error = self._request_kind("balance", balance_code, number)
            outcomes.append(("余额", ok, error))
            if not ok and ("拒绝发送" in error or "发送" in error or "网关" in error):
                usage_code = ""
        if usage_code:
            ok, error = self._request_kind("usage", usage_code, number)
            outcomes.append(("流量", ok, error))

        success = [label for label, ok, _error in outcomes if ok]
        failures = [f"{label}{error}" for label, ok, error in outcomes if not ok]
        if len(success) == len(outcomes) and outcomes:
            message = "余额和流量已更新" if len(outcomes) == 2 else f"{success[0]}已更新"
        elif success:
            message = f"{'、'.join(success)}已更新；{'；'.join(failures)}"
        else:
            message = "；".join(failures) or "运营商暂未返回结果"
        self._finish_query(seq, bool(success), message)

    def _finish_query(self, seq: int, ok: bool, message: str) -> None:
        finished = round(time.time(), 3)
        with self._lock:
            self._last_query_finished = time.time()
            self._state["query"] = {
                "running": False,
                "seq": seq,
                "started_at": self._state["query"].get("started_at"),
                "finished_at": finished,
                "ok": bool(ok),
                "message": str(message),
            }

    def query_async(self) -> dict:
        if not self.enabled:
            return {"ok": False, "started": False, "error": "SIM 查询已关闭"}
        with self._lock:
            if self._query_running:
                return {
                    "ok": True, "started": False, "already_running": True,
                    "seq": self._query_seq,
                }
            remaining = self.query_cooldown - (time.time() - self._last_query_finished)
            if self._last_query_finished and remaining > 0:
                return {
                    "ok": True, "started": False, "cooldown": round(remaining, 1),
                    "seq": self._query_seq,
                    "message": f"刚刚已查询，{int(remaining + 0.999)} 秒后再试",
                }
            self._query_running = True
            self._query_seq += 1
            seq = self._query_seq
            self._state["query"] = {
                "running": True,
                "seq": seq,
                "started_at": round(time.time(), 3),
                "finished_at": None,
                "ok": None,
                "message": "正在向运营商查询余额和流量…",
            }
            self._query_thread = threading.Thread(
                target=self._run_query_tracked,
                args=(seq,),
                name="lumen-sim-query",
                daemon=True,
            )
            try:
                self._query_thread.start()
            except Exception as exc:
                self._query_running = False
                self._state["query"]["running"] = False
                self._state["query"]["ok"] = False
                self._state["query"]["message"] = f"查询线程启动失败：{exc}"
                return {"ok": False, "started": False, "error": str(exc), "seq": seq}
        return {"ok": True, "started": True, "seq": seq}

    def _run_query_tracked(self, seq: int) -> None:
        try:
            self._query_worker(seq)
        except Exception as exc:
            self._finish_query(seq, False, f"查询异常：{exc}")
        finally:
            with self._lock:
                self._query_running = False

    # -- Snapshot ---------------------------------------------------------

    def snapshot(self) -> dict:
        with self._lock:
            state = copy.deepcopy(self._state)
        if state.get("available") and not self.enabled:
            state["available"] = False
        return state
