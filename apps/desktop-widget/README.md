# 桌面小组件 · WebView2 真桌面层

七张暗色桌面卡片，真正贴在 Windows 桌面层（Progman 子窗口），普通窗口会盖住它们，`Win+D` 回桌面时仍在。

![暗色桌面卡片](preview-webview.png)

## 架构

```text
web/                       HTML/CSS/JS 卡片 UI（暗色、拖动、判定线、双尺寸模式、歌词）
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
- **暗色设计**：近黑卡面、1px 细边、蓝色强调、绿色只表示正常/在线
- **七张卡**：天气、余额、系统、音量、音乐、电量、日历
- **双尺寸模式**：
  - 固定尺寸：`1×1`、`1×2`、`2×1`，右下角 grip 循环切换
  - 自由尺寸：任意宽高，8 个方向缩放（Interact.js），有最小尺寸保护
- **智能判定线**：拖动/缩放时自动显示左/中/右、上/中/下对齐线；6px 内吸附，`Alt` 临时关闭
- **整理对齐**：面板内一键按网格（固定模式）或紧密货架（自由模式）重排
- **双布局保存**：固定/自由模式各保存一套位置和尺寸，互不覆盖
- **历史状态持久化**：位置、尺寸、显隐数量、添加磁贴开关、歌词开关和当前模式都会保存；版面存放在 `%APPDATA%\LumenDesktopCards\layout.json`（不随程序目录更新丢失），页面 `localStorage` 再兜底；旧版 `bridge\layout.json` 会自动迁移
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
{"type":"quit"}
```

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
- 卡片表面是不透明暗色，不支持逐像素透明/真实壁纸模糊
- 电量：经典蓝牙无通用电量 API，当前为空状态
- 歌词为在线查询；曲名/歌手匹配不上时显示“暂无歌词”，不会硬贴错误歌词
- 旧的 `cards.py` layered 版本保留作 fallback，但桌面快捷方式已不再使用它
