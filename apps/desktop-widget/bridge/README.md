# Lumen bridge — Python 数据桥

给 WebView2 桌面小组件前端（`../web/`）提供本地 HTTP 数据接口。
数据全部来自仓库里已有的 Python 数据层，**不新建窗口、不实例化 CardApp**：

```
web/index.html + app.js + style.css          (WebView2 渲染，Agent E 负责)
        │  fetch /state /layout /action
        ▼
bridge/server.py  (127.0.0.1:8765，本文件)
        │
        ├── widget.DataHub   → 天气（中国气象局/和风/Open-Meteo 多源）+ DeepSeek 余额
        ├── widget.SysStats  → CPU / 内存 / 磁盘（后台线程采样，2s）
        └── cards.ExtraHub   → 音量（AudioBridge.exe 管道）/ 音乐（WinRT）/ 电量 / 日历
```

`widget.py` / `cards.py` / `config.json` / 原 README **没有做任何修改**，bridge 只 import 它们。
服务只监听回环地址，没有鉴权，不要绑到 `0.0.0.0`。

---

## 1. 快速开始

```powershell
# 依赖：import widget.py 需要 Pillow（本机已装）；bridge 自身只用标准库
python -m pip install -r bridge\requirements.txt

# 在仓库根目录启动（推荐）
python bridge\server.py

# 或者指定端口 / 只跑静态文件调前端
python bridge\server.py --port 8766
python bridge\server.py --no-data
```

启动后：

```
http://127.0.0.1:8765/          前端页面（web/index.html）
http://127.0.0.1:8765/health    健康检查
http://127.0.0.1:8765/state     数据快照（前端每秒轮询）
```

可选启动器（bridge + WebView2 宿主 exe）：

```powershell
python bridge\launcher.py                 # 宿主在 C:\Users\Public\LumenDesktopHost 时一起拉起
python bridge\launcher.py --no-host       # 只起 bridge
python bridge\launcher.py --print-only    # 只打印将要执行的命令
```

宿主默认查找路径 `C:\Users\Public\LumenDesktopHost`（目录或 exe 均可，可用
`--host-path` 或环境变量 `LUMEN_HOST_PATH` 覆盖）。找不到宿主时 launcher 只保留
bridge 继续运行，方便先用浏览器调前端。页面 URL 固定为 `http://127.0.0.1:<port>/`。

> 部署提示：WebView2 宿主 exe 必须放在 **Medium 完整性**路径（如
> `C:\Users\Public\LumenDesktopHost`），否则它无法把窗口挂到 explorer 的 Progman
> 下面（工作区里的文件带 Low integrity 标签，会被 UIPI 拒绝）。bridge 是 Python
> 脚本、不创建窗口，放在哪里都能跑。

---

## 2. 启动输出 / 运行产物

```
================================================================
 Lumen bridge v1.0.0
 web     : C:\Users\yyy18\Desktop\harness\web
 widget  : C:\Users\yyy18\Desktop\harness\_github\DIY-code\apps\desktop-widget
 layout  : C:\Users\yyy18\Desktop\harness\bridge\layout.json
 data    : ready
 serving : http://127.0.0.1:8765/
 API     : GET /health /state /layout   POST /action /layout
================================================================
```

- `layout.json`：第一次 `POST /layout` 时自动创建；`GET /layout?reset=1` 会删掉它回到默认版面。
- 前端每秒轮询 `/state`，这类请求默认不写日志；加 `--verbose` 可看到全部请求。
- 收到 Ctrl+C 时会停采样线程、给 AudioBridge 发 `quit`；进程被强杀时 AudioBridge 因
  stdin EOF 自行退出，不会残留。

---

## 3. HTTP 接口

所有响应都是 UTF-8 JSON（静态文件除外），带 `Cache-Control: no-store` 和宽松 CORS
（方便用 `file://` 直接打开 `web/index.html` 调试）。

### `GET /health`

永远返回 200，数据源故障只体现在字段里。示例（精简）：

```json
{
  "ok": true,
  "status": "ok",
  "name": "lumen-bridge",
  "version": "1.0.0",
  "schema": 1,
  "pid": 20964,
  "uptime": 69.3,
  "time": "2026-11-22T11:09:32",
  "url": "http://127.0.0.1:8765/",
  "upstream": {
    "ok": true, "error": null,
    "widget_loaded": true, "cards_loaded": true,
    "hub": true, "sys_stats": true, "extra_hub": true, "sampler_alive": true
  },
  "features": { "volume_bridge": true, "winrt_media": false, "sys_sampler": true },
  "web":    { "dir": "...\\web", "ready": true,  "index": "...\\web\\index.html" },
  "layout": { "file": "...\\bridge\\layout.json", "saved": false }
}
```

`status` 只会是 `ok` 或 `degraded`（例如缺少 Pillow / 数据层 import 失败 / `--no-data`）。

### `GET /state`

前端每秒拉一次，返回七块数据。契约字段（`web/app.js` 的 `SECTIONS` 也兼容下列键）：

| 区块 | 必需字段 |
|---|---|
| `weather` | `city, temp, desc, aqi, temp_max, temp_min, feels, humidity, wind, rain_prob, kind`（另带 `updated, weather_source, code, obs_time, offline`） |
| `balance` | `balance_total, balance_delta, balance_available, balance_currency, balance_updated, balance_topped, balance_granted, balance_note`（另带 `balance_ok, balance_interval`） |
| `system` | `cpu, cpu_history, mem_pct, mem_history, disk_pct, disk_history, disk_name`（另带 `mem_used_gb, mem_total_gb, disk_used_gb, disk_total_gb`） |
| `volume` | `device, master, muted, sessions[{pid,name,volume}]`（另带 `masterMuted` 别名） |
| `media` | `title, artist, status, error`（有数据时另带 `album, app, position, duration`） |
| `battery` | `[{name, percent}]`（有数据时另带 `left, right, estimate`） |
| `calendar` | `today, events[{when,title}], error, name` |

完整样例（本机真实运行输出，历史数组截短为 6 点；正常每项最多 60 点）：

```json
{
  "ok": true,
  "schema": 1,
  "ts": 1795317581.155,
  "upstream": { "ok": true, "error": null },
  "weather": {
    "city": "杭州", "temp": 15, "desc": "晴", "aqi": 42,
    "temp_max": null, "temp_min": null, "feels": null,
    "humidity": 45, "wind": 1.7, "rain_prob": null, "kind": "sun",
    "code": null, "updated": "11:19", "weather_source": "中国气象局",
    "source": "中国气象局", "obs_time": "11:05", "offline": false
  },
  "balance": {
    "balance_total": null, "balance_delta": null, "balance_available": null,
    "balance_currency": "CNY", "balance_updated": "", "balance_topped": null,
    "balance_granted": null, "balance_note": "未配置 API Key",
    "balance_interval": 5, "balance_ok": false
  },
  "system": {
    "cpu": 100, "cpu_history": [100, 100, 100, 100],
    "mem_pct": 89.50033101677843, "mem_history": [90.1, 90.1, 89.9, 89.6, 89.5],
    "disk_pct": 77.35418606532954, "disk_history": [77.4, 77.4, 77.4, 77.4, 77.4],
    "disk_name": "C:",
    "mem_used_gb": 7.080684661865234, "mem_total_gb": 7.911350250244141,
    "disk_used_gb": 182.59189987182617, "disk_total_gb": 236.04656600952148
  },
  "volume": {
    "device": "扬声器 (Realtek High Definition Audio)",
    "master": 0.401, "muted": false, "masterMuted": false,
    "sessions": [
      { "pid": 6472, "name": "QQ音乐", "volume": 1 },
      { "pid": 0, "name": "系统声音", "volume": 0.5 }
    ]
  },
  "media": {
    "title": "", "artist": "", "status": "",
    "error": "未安装 winrt 依赖（运行 launch-cards.ps1 自动安装）"
  },
  "battery": [],
  "calendar": {
    "today": "11月22日", "events": [],
    "error": "未配置 calendar.ics", "name": "我的日历"
  }
}
```

说明：

- `weather.city` 等字段在数据源还没返回时给默认值 / `null`，前端有「读取中」态。
- `weather.kind` 是从 WMO code / 天气文字推出的图标种类（`sun / suncloud / cloud / fog /
  drizzle / rain / snow / thunder`），`cards.py` 同款。
- `balance.note` 会说明为什么没有余额（未配置 Key / 网络不可用 / Key 失效……）。
- `media.error` 在没装 WinRT 包时给出安装提示，其它卡片完全不受影响。
- `battery` 通常是 `[]`：经典蓝牙没有通用电量接口，`cards.py` 的 `_refresh_battery()` 也
  固定返回空数组。有 BLE 数据源时按 `{name,percent}` 输出。

### `POST /action`

请求体 JSON，必须带 `action`（`type`/`command` 也认，兼容 `web/app.js` 的 `{type:...}` 写法）。
返回值 `200 {"ok":true,...}`；能力缺失时 `200 {"ok":false,"reason":...}`（不抛 5xx）；
未知 action / 坏 JSON 返回 `400`。

| action | 请求体示例 | 底层调用 |
|---|---|---|
| `volume_step` | `{"action":"volume_step","delta":-0.05}` / `{"type":"volume_step","delta":0.05}` | `extra.volume_step(delta, "master")` |
| `volapp` | `{"action":"volapp","pid":6472,"direction":"up"}` / `{"action":"volapp","pid":6472,"delta":-0.05}` | `extra.volume_step(±0.05, "app", pid)` |
| `volume_mute` | `{"action":"volume_mute"}` 切换 / `{"action":"volume_mute","muted":true}` 指定状态 | `extra.volume_mute()` |
| `media` | `{"type":"media","action":"prev"}`、`{"action":"media","media_action":"next"}`、`{"action":"media_play"}` | `extra.media_action("prev"/"play_pause"/"next")` |
| `refresh` | `{"action":"refresh"}` | 后台线程重跑 `DataHub._fetch_weather/_fetch_balance`（本文件附加的便捷动作） |

```powershell
# PowerShell 推荐（单引号 JSON 不会被吞引号）
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8765/action `
  -ContentType 'application/json' -Body '{"action":"volume_step","delta":-0.05}'

# cmd / git-bash 用 curl；PowerShell 里 curl 的 -d "{\"...\"}" 会被去引号，用 --data-binary @文件
curl.exe -s -X POST -H "Content-Type: application/json" `
  --data-binary "@C:\temp\action.json" http://127.0.0.1:8765/action
```

返回示例：

```json
{"ok":true,"action":"volume_step","target":"master","delta":-0.05,"volume":0.351}
{"ok":true,"action":"volapp","target":"app","pid":6472,"delta":0.05,"volume":1.0}
{"ok":false,"action":"media_play","reason":"winrt_missing","error":"未安装 winrt 依赖，媒体控制不可用（...）"}
```

前端按钮用的正是这些 payload：`{type:'volume_step', delta}`、`{type:'volume_mute'}`、
`{type:'volapp', pid, direction}`、`{type:'media', action:'prev'|'play'|'next'}`，全部已实测可用。

### `GET /layout` / `POST /layout`

版面持久化在 `bridge/layout.json`（**运行时产物**，不是源码）。`web/app.js` 第一次加载读
`GET /layout`（只读一次），拖拽/改尺寸/隐藏卡片后 `POST /layout`。

- `GET /layout`：文件存在时原样返回；不存在时返回默认版面 —— 关键字段 `scale: 0.55`
  让前端立即锁定默认布局（否则它会重试 8 次）。`?reset=1` 删除 `layout.json` 并返回默认版面。
- `POST /layout`：请求体 JSON 对象，校验并合并后原子写入（`.tmp` + `os.replace`）。
  接受的键：`positions{key:[x,y]}`、`spans{key:[w,h]}`、`hidden:[key]`（或 `visible{key:bool}`）、
  `scale`、以及前端自己的 `cards / add / viewport` 等自定义字段（原样保存，回读时还给前端）。

默认版面（无 `layout.json` 时）：

```json
{
  "version": 1,
  "saved": false,
  "updated": null,
  "scale": 0.55,
  "positions": {},
  "spans": { "weather": [1, 1], "balance": [1, 1], "system": [2, 1], "volume": [1, 1],
             "music": [2, 1], "battery": [1, 1], "calendar": [1, 1] },
  "visible": { "weather": true, "balance": true, "system": true, "volume": true,
               "music": true, "battery": true, "calendar": true },
  "hidden": []
}
```

`web/app.js` 实际 POST 的载荷（`layoutSnapshot()`）大致是：

```json
{
  "scale": 0.55,
  "viewport": { "w": 1920, "h": 1080 },
  "cards":      { "weather": { "x": 1480, "y": 20, "span": [1, 2], "visible": true }, "...": {} },
  "positions":  { "weather": [1480, 20], "balance": [1736, 20], "...": [] },
  "spans":      { "weather": [1, 2], "balance": [1, 1], "...": [] },
  "hidden":     ["battery"],
  "add":        { "x": 1736, "y": 668, "span": [1, 1], "visible": true }
}
```

这些字段 bridge 全部原样保留并回显（已用真实载荷跑过往返测试，`cards/add/scale/hidden`
都保持一致），所以前端第二次启动能恢复上次的布局。

### `GET /` 和静态文件

- `GET /` → `web/index.html`；其它路径从 `web/` 下取（`app.js`、`style.css`、图标……）。
- `web/` 或 `index.html` 不存在时返回 **503 + 一段解释文本**（不是崩溃），前端文件放进去后
  刷新即可，无需重启 bridge。
- 路径穿越（`/../bridge/server.py`、`%2e%2e/...`）返回 403；只读文件，不做任何写入。
- MIME 显式覆盖 `.html/.js/.css/.svg/.woff2/...`（Windows 注册表偶发把 `.js` 认成
  `text/plain`，会导致 WebView2 拒绝执行）。

---

## 4. 环境变量与命令行参数

| 命令行 | 环境变量 | 默认值 | 说明 |
|---|---|---|---|
| `--host` | `LUMEN_BRIDGE_HOST` | `127.0.0.1` | 监听地址（别改 0.0.0.0） |
| `--port` | `LUMEN_BRIDGE_PORT` | `8765` | 监听端口 |
| `--web-dir` | `LUMEN_WEB_DIR` | `<仓库>/web` | 前端静态目录 |
| `--widget-dir` | `LUMEN_WIDGET_DIR` | `<仓库>/_github/DIY-code/apps/desktop-widget` | `widget.py`/`cards.py` 所在目录 |
| `--layout` | `LUMEN_LAYOUT_PATH` | `bridge/layout.json` | 版面文件 |
| `--no-data` | — | 关 | 不 import widget/cards，只提供静态文件和 `/health`（调前端用） |
| `--verbose` | — | 关 | 把每秒的 `GET /state` 也打进日志 |
| `launcher.py --host-path` | `LUMEN_HOST_PATH` | `C:\Users\Public\LumenDesktopHost` | WebView2 宿主 exe |

---

## 5. 数据层实例化（与任务约定一致）

```python
import types
import widget
import cards

cfg   = widget.load_config()
hub   = widget.DataHub(cfg);            hub.start(lambda: None)
sysst = widget.SysStats(cfg["resources"]["disk"], cfg["resources"]["cpu_history"])
sysst.sample()                          # 第一帧只能当 CPU 基准
# + 本文件自己的采样线程（每 resources.sample_seconds 秒 sysst.sample()）
fake_app = types.SimpleNamespace(cfg=cfg)   # ExtraHub 只用到 app.cfg
extra = cards.ExtraHub(fake_app);       extra.start(lambda: None)
```

- 不 import/运行 `CardApp`，不创建任何窗口、托盘、热键。
- 退出时 `Bridge.shutdown()` 设置各 hub 的 `_stop`、调用 `extra._stop_volume_bridge()` /
  `_stop_media_bridge()`。
- 多个网络/子进程线程都是 daemon，主线程只跑 HTTP 服务。

---

## 6. 降级行为（缺东西也不会崩服务）

| 缺失/异常 | 表现 | 影响 |
|---|---|---|
| Pillow 没装（`import widget` 失败） | `/health` → `status:"degraded"`；`/state` → 全默认值 + `upstream.error` | 前端显示演示/占位，按钮 400/空，不崩 |
| `AudioBridge.exe` 缺失 / 无输出设备 | `volume.master = null`、`volume.error` 有说明；`/health.features.volume_bridge=false` | 音量卡显示 `--`，volapp/volume_step 返回 `ok:false` |
| WinRT 包没装 | `media.error` 给安装提示；媒体按钮返回 `ok:false, reason:"winrt_missing"` | 音乐卡空状态，其它正常 |
| `calendar.ics` 未配置 | `calendar.error:"未配置 calendar.ics"`，`events:[]` | 日历卡空状态 |
| 蓝牙电量读不到 | `battery: []` | 电量卡「暂无可读电量」（经典蓝牙本来就没有通用 API） |
| `web/` 不存在 | `GET /` → 503 + 说明 | 接口照常，前端文件放进去即生效 |
| 端口被占用 | 启动打印 `监听 127.0.0.1:8765 失败：[WinError 10048]` 并退出码 1 | 换 `--port` 即可（Windows 上故意关掉 `SO_REUSEADDR`，避免两个进程同时 bind、请求被悄悄分走） |
| 客户端中途断开 | socketserver 的 ConnectionReset 被静默 | 不会刷 traceback |

> 注：`assets/MediaBridge.ps1` 的 PnP/WinRT 初始化在本机会卡住 20s+（`cards.py` 里也注释了
> 同样的 PnP 卡死问题），所以 bridge **不会**自动启动它；音乐数据走 `ExtraHub` 的 winrt
> Python 路径（需要 `pip install winrt-Windows.Media.Control winrt-Windows.Foundation
> winrt-Windows.Foundation.Collections`，本机 Python 3.14 暂无 wheel）。

---

## 7. 自检记录（本机实测，2026-11-22）

用子进程启动服务、curl 全部接口（不使用 WebView 宿主）。默认端口 8765 实测输出：

```
$ python bridge\server.py            # 默认 127.0.0.1:8765；端口被占会明确报错退出，不会抢 bind
GET  /health  -> 200  {"ok":true,"status":"ok",...,"volume_bridge":true,...}
GET  /state   -> 200  1612 bytes，七块数据齐全、必需键 0 缺失（见 §3 样例）
GET  /layout  -> 200  {"version":1,"saved":false,"scale":0.55,...}
GET  /        -> 200  text/html; charset=utf-8  2371 bytes（web/index.html）
GET  /app.js  -> 200  text/javascript; charset=utf-8  72440 bytes
GET  /style.css -> 200 text/css; charset=utf-8  30717 bytes
POST /action  {"action":"volume_step","delta":0} -> 200 {"ok":true,...,"volume":0.401}
POST /action  {"action":"volapp","pid":6472,"delta":0} -> 200 {"ok":true,...}
POST /action  {"action":"volume_mute","muted":false}   -> 200 {"ok":true,"changed":false}
POST /action  {"action":"media_play"}                  -> 200 {"ok":false,"reason":"winrt_missing"}
POST /action  {"action":"nope"}                        -> 400 {"ok":false,"error":"未知 action：nope"}
POST /layout  <web/app.js layoutSnapshot 载荷>          -> 200 {"ok":true,"layout":{...,"scale":0.55,...}}
GET  /layout  -> 200 保存后的版面（cards/add/scale/hidden 往返一致）
GET  /layout?reset=1 -> 200 默认版面，layout.json 被删除
停服务后：端口释放、AudioBridge 子进程数从 2 回到 1（没有残留）；stderr 为空
```

另外在备用端口（8770/8772，避开宿主探针占用的 8765）单测过：`--no-data` 降级模式、
临时静态目录（`/app.js` 正确 `text/javascript`）、路径穿越 403、坏 JSON 400、HEAD 请求、
CORS 预检、端口被占时启动失败且不残留子进程、停止后立即重启正常。

---

## 8. 文件说明

| 文件 | 说明 |
|---|---|
| `server.py` | 全部服务逻辑（HTTP + 数据层 + 动作 + 版面），只用标准库 |
| `launcher.py` | 可选：一起启动 bridge 和 `LumenDesktopHost` 宿主 exe |
| `requirements.txt` | import `widget.py` 需要的 Pillow（+ 可选 WinRT 包注释） |
| `layout.json` | **运行时生成**的版面，可删（删掉即回默认布局） |
| `__pycache__/` | Python 自动生成，可删 |

相关但**未修改**的文件：`../_github/DIY-code/apps/desktop-widget/widget.py`、
`cards.py`、`config.json`、`README.md`。
