# 桌面小组件 · WebView2 真桌面层

九张暖白纸感桌面卡片，真正贴在 Windows 桌面层（Progman 子窗口），普通窗口会盖住它们，`Win+D` 回桌面时仍在。

![晨雾留白主题卡片](docs/daylight-preview.png)

## 架构

```text
web/                       HTML/CSS/JS 卡片 UI（暖白主题、拖动、判定线、双尺寸模式、歌词、2048、SIM）
  index.html
  style.css
  app.js
  vendor/interact.min.js   Interact.js 1.10.27（MIT，本地化）
        │  GET /state /layout /lyrics       POST /action /layout
        ▼
bridge/server.py           Python 数据桥（127.0.0.1:8765）
        │
        ├─ widget.DataHub   天气 / DeepSeek 余额
        ├─ widget.SysStats  CPU / 内存 / 磁盘
        ├─ cards.ExtraHub   音量 / 音乐 / 电量 / 日历
        ├─ sim_service      ZTE USB 网关流量 / 运营商短信回复解析
        └─ LyricsCache      LRCLIB + 网易云公开歌词接口
        ▲
        │ region / full 消息
native/LumenDesktopHost/   C# WebView2 宿主（WS_CHILD of Progman）
```

关键点：

- WebView2 走 Chromium 的 DirectComposition/D3D 路径，能在 Progman 子窗口里正常绘制；纯 GDI 子窗口会只剩空白。
- 宿主是全屏 Progman 子窗口，窗口区域（`SetWindowRgn`）只覆盖卡片；卡片之间的间隙/桌面图标照常点击。
- 拖动/缩放开始时区域临时变为全屏，保证指针能跨卡片；松手后恢复卡片区域。
- 普通窗口天然盖在 Progman 子窗口上；`Win+D` 不会影响它。

## 启动

桌面快捷方式「桌面小组件」直接启动：

```text
pythonw.exe bridge\launcher.py
  --widget-dir <app>
  --web-dir <app>\web
  --host-path C:\Users\Public\LumenDesktopHost
```

旧 `启动.bat` / `launch-cards.ps1` 仍保留为兼容入口。

**重要**：`LumenDesktopHost.exe` 必须从 **Medium IL** 路径运行，例如：

```text
C:\Users\Public\LumenDesktopHost\LumenDesktopHost.exe
%LOCALAPPDATA%\Programs\LumenDesktopHost\LumenDesktopHost.exe
```

不要从 DSH 工作区直接运行（工作区文件带 Low Mandatory Label，`SetParent(Progman)` 会 `ERROR_ACCESS_DENIED`）。

## 功能

- **真桌面层**：Progman 子窗口，窗口覆盖、`Win+D` 保留
- **晨雾留白设计**：暖白纸感渐变、墨色文字、低饱和玉青强调，每类卡片只带一点各自的主题色；绿色仍只表示正常/在线
- **九张卡**：天气、DeepSeek 余额、系统、音量、音乐、电量、日历、SIM 流量、话费余额
- **SIM 流量**：读取中兴 USB 网关本机管理接口，显示运营商、网络制式、信号格、套餐总量/剩余/已用、本机本月统计；运营商回复的套餐余量优先于设备计数，二者不混为一个数
- **话费余额查询**：两张新卡右上角均可手动查询。后端用官方免费短信营业厅指令（当前中国电信：`102` 查余额、`108` 查套餐流量，发往 `10001`），只解析 `可用余额 / 本月消费 / 套餐总量 / 剩余流量`，不向前端暴露完整短信或 IMSI/ICCID
- **真实状态与降级**：启动时先吸收收件箱里最近的真实官方回复；运营商限流、拒发或超时只影响新查询，旧值仍显示并明确标成“缓存 / 上次余额”，不会伪造新数据。无缓存且网关离线时显示“未检测到 SIM 网关”
- **本机小缓存**：`%APPDATA%\LumenDesktopCards\sim-cache.json` 只保存运营商名、流量数值、余额与更新时间，不保存短信正文、手机号、IMSI 或 ICCID；固件偶发返回空字段时不会把已有值清零
- **余额手动刷新**：余额卡右上角圆形刷新键；刷新时图标旋转、按钮锁定并显示“正在刷新…”，完成后反馈“已刷新”或“刷新失败”；重复点击会合并到同一后台请求
- **内置小游戏**：右下角 2048 入口，支持方向键、WASD、屏上方向键和棋盘滑动；本局/最佳分与重新开始均可用，最佳分只存本机 `localStorage`，不联网、不改卡片布局

![SIM 流量与话费余额卡片](docs/sim-preview.png)
- **双尺寸模式**：
  - 固定尺寸：`1×1`、`1×2`、`2×1`，右下角 grip 循环切换
  - 自由尺寸：任意宽高，8 个方向缩放（Interact.js），有最小尺寸保护
- **智能判定线**：拖动/缩放时自动显示左/中/右、上/中/下对齐线；6px 内吸附，`Alt` 临时关闭
- **整理对齐**：面板内一键按网格（固定模式）或紧密货架（自由模式）重排
- **双布局保存**：固定/自由模式各保存一套位置和尺寸，互不覆盖
- **历史状态持久化**：位置、尺寸、显隐数量、添加磁贴开关、歌词开关和当前模式都会保存；版面存放在 `%APPDATA%\LumenDesktopCards\layout.json`（不随程序目录更新丢失），页面 `localStorage` 再兜底；旧版 `bridge\layout.json` 会自动迁移
- **音量控制**：主音量、静音、每个应用独立音量；默认输出设备切换（耳机/蓝牙/扬声器）时自动重新绑定新设备；系统音量变化约 0.7 秒内同步到卡片
- **添加组件可隐藏**：面板里关闭“添加组件磁贴”后，右下角保留一个很淡的 `＋` 小入口，随时重新打开面板
- **歌词同步**：读取 SMTC 精确 `position` + 采样时间戳，前端用本地单调时钟插值；每 100ms 检查行切换，不再按 1s/2s 跳变\n- **音乐歌词**：音乐卡显示当前歌词行（1×2 三行、2×1/1×1 一行）；自由布局下歌词区自动占满剩余高度并按高度补齐多行；**中文/日韩歌曲优先取原语言歌词，避免 LRCLIB 的英文翻译版**；歌词来自 LRCLIB / 网易云公开接口，无结果时显示“暂无歌词”，面板可关闭

![音乐卡歌词](docs/lyrics.png)

自由布局时歌词自动占满剩余高度：

![自由布局歌词](docs/music-free-lyrics.png)
- **添加/隐藏卡片**：`＋` 打开面板，逐张显示/隐藏；面板含“重置布局”“整理对齐”“退出组件”
- **数据**：天气、余额、系统、音量来自本机；音乐/电量/日历缺失时显示明确空状态，不伪造

## 版面持久化

- 默认路径：`%APPDATA%\LumenDesktopCards\layout.json`
- 旧路径 `bridge\layout.json` 首次启动会自动迁移
- 每次拖动结束、缩放结束、切换模式、显隐卡片、隐藏添加磁贴都会保存
- 保存请求串行化，避免连续操作时旧请求覆盖新状态
- 页面同时写入 `localStorage`；桥接文件丢失/不可用时作为兜底恢复
- 关闭页面/切到后台时用 `sendBeacon` 再兜底保存一次

## 运行依赖

- Windows 10/11 + WebView2 Runtime
- Python 3.10+，`Pillow`
- `assets/AudioBridge.exe`（音量）
- 可选：WinRT media 包（音乐 position/duration 与播放控制）；没有时音乐卡显示空状态
- 歌词需要联网访问 LRCLIB / 网易云公开接口；失败只显示“暂无歌词”

## 数据接口

```text
GET  /health
GET  /state
GET  /layout
GET  /lyrics?title=...&artist=...&duration=...
POST /layout        # 含 mode、fixed/free 两套 layouts、add.visible、showLyrics
POST /action
```

`/action`：

```json
{"type":"volume_step","delta":0.05}
{"type":"volume_mute"}
{"type":"volapp","pid":1234,"direction":"up"}
{"type":"media","action":"play"}
{"type":"refresh","target":"balance"}
{"type":"sim_refresh"}
{"type":"quit"}
```

`{"type":"sim_refresh"}` 会异步向运营商查询余额和套餐流量，返回 `{started, seq}`；
进展写在 `GET /state` 的 `sim.query` 中（`running / seq / ok / message`）。默认 120 秒冷却，
防止连续点击触发运营商短信频控。

`GET /state` 的 `sim` 主要字段：

```text
available / connected / carrier / carrier_label / network_type / signal_bars
monthly_used_gb / plan_total_gb / plan_remaining_gb / plan_used_gb
balance_amount / monthly_spend / balance_updated / plan_updated
stale / error / query
```

### SIM 配置（可选）

不配置时默认连接 `http://192.168.0.1`，自动识别中国电信 / 移动 / 联通并轮询流量。
运营商地方短信菜单不同或网关地址改变时，可在 `config.json` 增加：

```json
{
  "sim": {
    "enabled": true,
    "device_url": "http://192.168.0.1",
    "admin_password": "设备后台登录密码（中兴出厂默认 admin）",
    "poll_seconds": 2,
    "message_poll_seconds": 15,
    "query_timeout_seconds": 18,
    "query_cooldown_seconds": 120,
    "send_retries": 1,
    "auto_query_on_start": false,
    "query_number": "10001",
    "balance_code": "102",
    "usage_code": "108"
  }
}
```

`auto_query_on_start` 默认关闭，只有手动点刷新才发送查询短信；`send_retries: 1`
可减少运营商限流时的重复短信。当前版本的本地管理接口已在 ZTE USB MiFi（固件日期
2022-02-17）上实测；其他型号若没有 `/reqproc/proc_get` / `/reqproc/proc_post`，会显示
明确的未连接/不兼容状态。

收件箱和短信发送接口必须使用设备后台登录会话；`admin_password` 未配置时按 ZTE
出厂默认 `admin` 登录，改过后台密码的机器请填自己的密码。密码只用于本机网关
`LOGIN`，不会写入缓存、`/state` 或日志。

`GET /state` 的 `refresh` 字段给出 `running / seq / started_at / finished_at / ok / message`，
前端据此把后台刷新收束为明确的成功或失败状态；`POST /action {"type":"refresh"}` 或
`POST /refresh` 都会触发同一套刷新流程。

`/lyrics` 返回：

```json
{"ok":true,"source":"lrclib","synced":true,
 "lines":[{"t":12.3,"text":"..."}]}
```

语言策略：曲名/歌手包含中日韩文字时，优先网易云原词；LRCLIB 返回的纯英文翻译会被拒绝，避免中文歌显示英文歌词。英文歌仍走 LRCLIB。

## 拖动/判定线验证

```powershell
python tools\webview_drag.py --list
python tools\webview_drag.py --check-only
python tools\webview_drag.py --card balance --x 1160 --y 520
python tools\webview_drag.py --card weather --x 1200 --y 600 --alt
```

无头浏览器回归（双模式、判定线、自由缩放、添加块隐藏、歌词）：

```powershell
node tools\qa-v7.mjs
```

## 已知限制

- 只支持主屏、100% DPI 的当前实现；多屏/高 DPI 需要再验证
- Explorer 重启会销毁 Progman 子窗口；需要重启组件（后续可加自动重建）
- 卡片表面是接近不透明的暖白纸感渐变，不支持逐像素透明或真实壁纸模糊
- 电量：经典蓝牙无通用电量 API，当前为空状态
- SIM：目前适配提供 `/reqproc` 管理接口的 ZTE USB MiFi；普通 Windows WWAN 网卡和手机 SIM 不能直接套用此通道
- 话费/套餐余量依赖运营商短信回复格式；不同省份或运营商菜单可能不同，可用 `sim` 配置覆盖查询号码与指令
- 歌词为在线查询；曲名/歌手匹配不上时显示“暂无歌词”，不会硬贴错误歌词
- 旧的 `cards.py` layered 版本保留作 fallback，但桌面快捷方式已不再使用它
