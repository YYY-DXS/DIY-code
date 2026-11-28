# 桌面小组件 · WebView2 真桌面层

七张暗色桌面卡片，真正贴在 Windows 桌面层（Progman 子窗口），普通窗口会盖住它们，`Win+D` 回桌面时仍在。

![暗色桌面卡片](preview-webview.png)

## 架构

```text
web/                       HTML/CSS/JS 卡片 UI（暗色、拖动、吸附、缩放）
  index.html
  style.css
  app.js
        │  GET /state  /layout        POST /action  /layout
        ▼
bridge/server.py           Python 数据桥（127.0.0.1:8765）
        │
        ├─ widget.DataHub   天气 / DeepSeek 余额
        ├─ widget.SysStats  CPU / 内存 / 磁盘
        └─ cards.ExtraHub   音量 / 音乐 / 电量 / 日历
        ▲
        │ region / full 消息
native/LumenDesktopHost/   C# WebView2 宿主（WS_CHILD of Progman）
```

关键点：

- WebView2 走 Chromium 的 DirectComposition/D3D 路径，能在 Progman 子窗口里正常绘制；纯 GDI 子窗口会只剩空白。
- 宿主是全屏 Progman 子窗口，窗口区域（`SetWindowRgn`）只覆盖卡片；卡片之间的间隙/桌面图标照常点击。
- 拖动开始时区域临时变为全屏，保证指针能跨卡片拖动；松手后恢复卡片区域。
- 普通窗口天然盖在 Progman 子窗口上；`Win+D` 不会影响它。

## 启动

桌面快捷方式「桌面小组件」现在直接启动：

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
- **添加/隐藏**：右下角 `＋` 打开面板，逐张显示/隐藏；面板含“重置布局”“整理对齐”和“退出组件”
- **数据**：天气、余额、系统、音量来自本机；音乐/电量/日历缺失时显示明确空状态，不伪造

## 运行依赖

- Windows 10/11 + WebView2 Runtime
- Python 3.10+，`Pillow`
- `assets/AudioBridge.exe`（音量）
- 可选：WinRT media 包（音乐）；没有时音乐卡显示空状态
- 前端 `web/vendor/interact.min.js`（MIT，已本地化，无需联网）

## 数据接口

```text
GET  /health
GET  /state
GET  /layout
POST /layout        # 含 mode 与 fixed/free 两套 layouts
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

## 拖动/判定线验证

```powershell
python tools\webview_drag.py --list
python tools\webview_drag.py --check-only
python tools\webview_drag.py --card balance --x 1160 --y 520
python tools\webview_drag.py --card weather --x 1200 --y 600 --alt
```

无头浏览器回归（双模式、判定线、自由缩放）：

```powershell
node _staging\lumen-web\qa-v7.mjs
```

脚本从 `C:\Users\Public\LumenDesktopHost\lumen-desktop-host.log` 读取最新卡片区域，用 SendInput 拖动并验证吸附/Alt 自由落点，默认拖回原位。

## 已知限制

- 只支持主屏、100% DPI 的当前实现；多屏/高 DPI 需要再验证
- Explorer 重启会销毁 Progman 子窗口；需要重启组件（后续可加自动重建）
- 卡片表面是不透明暗色，不支持逐像素透明/真实壁纸模糊
- 电量：经典蓝牙无通用电量 API，当前为空状态
- 音乐：需要 WinRT 依赖；没有时为空状态
- 旧的 `cards.py` layered 版本保留作 fallback，但桌面快捷方式已不再使用它
