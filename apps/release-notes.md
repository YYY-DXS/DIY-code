# DIY 软件合集 v2.2.11

本次发布新增 AEP → EffectCraft 转写器，并把它做成 Windows 单文件 exe 附在 Release 附件里。

本次发行在 v2.2.5（AEP → EffectCraft 转写器）基础上，更新了科技脉冲的正文提取与双语显示。

## v2.2.11 修复

- **桌面快捷方式图标恢复显示**。Windows 资源管理器读不到仓库目录里的 `.ico`（中文路径、跨账户目录或图标缓存命失败）时，
  快捷方式会显示成白纸。`fix-shortcuts.ps1` 现在把图标统一复制到 `%LOCALAPPDATA%\\SelfMadeApps\\icons` 再引用，
  并已在本机清缓存后验证桌面图标全部恢复。

## v2.2.10 修复

- **修复 Windows PowerShell 5.1 下脚本无法解析**：`apps/fix-shortcuts.ps1` 与 `tools/aep2ecproj/build-exe.ps1`
  之前丢了 UTF-8 BOM，PowerShell 5.1 会把中文按 ANSI 解析导致「字符串缺少终止符」。已恢复 BOM，
  本机双击/命令行运行快捷方式修复脚本不再报错。

## v2.2.9 更新

- **补全自制软件图标**：
  - `aep2ecproj.exe` 现在带专属图标（紫蓝底 + 白色 A + 橙色箭头），构建脚本自动嵌入；
  - 政治思维导图补上包图标；
  - 桌面 / 开始菜单快捷方式统一使用各自图标：DSH 插件脉冲面板、DSH 插件安装面板、DeepSeek Hub 面板
    （PowerShell 面板也用 `app.ico`）、鲸鱼娘桌宠；
  - AEP 转写器在仓库里有构建产物时也会创建带图标的快捷方式；
  - 鲸鱼娘桌宠的开机启动快捷方式改用托盘图标。

## v2.2.8 修复

- **科技脉冲：正文双语真正可用了**。之前页面加载时就并发翻译 60+ 条，免费线路被限流
  （有道 411、MyMemory 429），失败后又不重试，正文永远没有译文。现在：
  - 优先复用本机 Lumen 译已配置的 AI Key（DeepSeek），批量翻译、无免费线路限流；
  - 只翻译进入视口的内容，展开正文/打开阅读器时高优先级插队；
  - 失败按 3s/8s/20s/45s/60s 退避自动重试，界面显示「译中…」进度；
  - 后台预翻译标题/摘要，正文展开时再补段落译文。

## v2.2.7 更新

- **科技脉冲：立即生成换一批**。手动点「立即生成」会跳过最近几期上过榜的条目，优先挑选没看过的新内容，
  生成后提示「已换一批：N 条新内容」；自动定时推送保持正常排序，不受影响。最近条目记录在
  `data/state.json` 的 `recentItemIds`。

## v2.2.6 更新

- **科技脉冲：正文摘录不再被截断**。正文提取改为四链路（JSON-LD / 常见正文容器 / 整页段落 / div+br 文本块），
  作者与来源从 JSON-LD、meta、RSS 补齐；界面按段落展示完整摘录（最多 8000 字），不再只给开头 1000 字。
- **科技脉冲：中英双语**。标题、摘要、正文摘录、作者、来源都保留原文并附中文译文；正文折叠时先不翻译，
  展开后按需翻译；顶栏开关改为「双语：开/关」。
- **科技脉冲：今日推荐主推标**。科技榜第一条标「今日推荐」，DIY 榜第一条标「今日主推」。
## v2.2.5 更新

- **新工具：aep2ecproj（AEP → EffectCraft 转写器）**。把 After Effects 工程转写成 EffectCraft 的 `.ecproj`，
  保留合成嵌套、3D、父子、轨道遮罩、关键帧/缓动、效果参数、蒙版、矢量形状和表达式。
  两段式转写（scene.json → build.jsx → ecproj），中间产物可读可改；`tools/aep2ecproj/` 是源码，
  Release 附件里的 `aep2ecproj.exe` 是免安装单文件版（需要本机已安装 EffectCraft）。
- 发布流程增加 `aep2ecproj.exe` 的自动构建与 SHA256。

## v2.2.4 发布说明

本次发行把仓库里所有可独立分发的软件打成 15 个 zip：8 个 Windows 桌面工具、4 个 DSH
宿主插件、1 个生成器、1 个工具集、1 个更新器。每个包解压即用（个别需要 Node / Python / DSH
运行时，见各包 README）。

## v2.2.4 修复

- **桌面小组件：音乐卡播放/暂停/切歌可用了**。QQMusic 这类播放器会忽略 Windows SMTC 的 TryPlay（返回成功但状态不变），
  现在优先发送系统媒体键，1 秒后确认状态变化，未生效才回退到 SMTC / PowerShell 桥接。
- 媒体控制请求改为在媒体轮询线程里串行执行，避免多个线程同时调 GSMTC 触发 RPC_E_CALL_CANCELED。

## v2.2.3 修复

- **桌面小组件：不再「粘一块」**。互换位置前会校验换完两张卡是否完全分开，避免只压到一半时换完仍重叠；
  任意两张卡横竖至少留 12px，位置和宽度都在 40px 网格上，布局更规整。

## v2.2.2 修复

- **桌面小组件：拖到另一张卡上改为「互换位置」**。以前拖过去预览显示的位置其实放不下，松手会被弹回原处；
  现在两张卡直接交换位置（尺寸不同也可以），拖到空位仍按 40px 网格吸附。预览位置和实际落点保持一致。

## v2.2.1 修复

- **桌面小组件：缩放尺寸也吸附网格**。拖右下角改大小时，卡片宽度按 40px 递增/递减，和拖位置用同一套网格；
  放大到会压住旁边的卡就停住，松手不会再突然跳到别处。
- 启动时把已有卡片的尺寸/位置统一对齐到 40px 网格（不会重叠），历史布局会被规整一次。

## v2.2.0 更新

- **桌面小组件：音乐卡加歌词**。按歌名 + 歌手从网易云取 LRC，按播放进度显示「当前一句 + 下一句」；
  切歌自动重取，同一首歌只请求一次，取不到时显示「暂无歌词」。
- **桌面小组件：卡片不再重叠**。拖动松手时如果会压到别的卡，自动滑到最近的空位；启动恢复旧布局、
  缩放卡片、重新显示隐藏卡时也会先摆开。
- **桌面小组件：系统资源卡精简**。去掉刷新/透明度/置顶/点击穿透/关闭这一排按钮（这些都在托盘菜单里），
  数据来源与实况时间移到天气卡；天气卡在精简尺寸下显示「晴 · 实况 HH:MM」，小卡也看得到。

## v2.1.0 更新

- **桌面小组件重做成七张独立卡片**：天气、DeepSeek 余额、系统资源、音量混音器（`AudioBridge.exe`，WASAPI）、
  音乐播放器（Windows GSMTC / `winrt`）、蓝牙电量、日历（ICS 订阅或本地 `.ics`）。
  每张卡独立窗口、独立缩放（0.6×–2.2×）、拖动吸附 40px 网格、对齐参考线与落点阴影、锁定布局；
  位置、缩放、显隐写进 `config.json` 的 `cards` 字段，重启恢复。
- **启动方式**：新的 `启动.bat` → `launch-cards.ps1`，自动找 Python 并检查 Pillow / winrt 依赖；
  旧的整块浮窗 `launch-widget.ps1`、`启动浮窗.bat` 移除，`widget.py` 保留 `--preview` 查看旧版外观。
- **托盘 / 右键菜单**：添加组件、隐藏单卡、重置单卡大小、重置布局、锁定布局；
  快捷键 `Ctrl+Alt+Shift+W` 重置、`Ctrl+Alt+Shift+Q` 退出。
- `fix-shortcuts.ps1` 同步指向新启动器。

## v2.0.8 新增

- **科技脉冲：英文实时翻译**。日报里的英文标题、摘要、whyItMatters 通过后端 `/api/translate`
  自动译成中文（有道公开线路，失败退 MyMemory），结果缓存在 `data/translate-cache.json`；
  顶栏「译英文」开关，点带虚线的译文可切回原文。
- **DSH 插件面板：英文描述实时翻译**。脉冲版详情按 `T` 或「译文」按钮切换，网页版右上角有总开关；
  插件库卡片的英文描述同样会译成中文，与脉冲版共用一份缓存。
- **科技脉冲打包改进**：构建脚本改用原生 esbuild（`esbuild-wasm` 在 Node 26 上会报
  "The service was stopped"），仍输出单文件 exe。

## v2.0.7 修复

- **更新器不再卡死**：网络连接被卡住时 `Invoke-WebRequest` 可能挂几分钟，窗口看起来像死机。
  改用带硬超时的 `HttpClient`（25 秒，失败自动重试一次），超时就报「下载不到」并继续下一个文件。

## v2.0.6 修复

- **`updater.zip` 补上 `VERSION` 与 `apps/README.md`**：拿不到 GitHub API 时更新器可以用
  VERSION 兜底确定版本；包内直接带更新说明，不用再回仓库找。
- **更新说明改正**：此前 README 只写「双击 `更新所有软件.cmd`」，没说这个文件在
  `updater.zip` 里。现在写清楚了：先解压 `updater.zip`，默认跟最新 Release tag，
  以及 `-Check` / `-Ref` / `-Root` 三个参数。

## v2.0.5 修复

- **更新器不再碰本机数据**：v2.0.4 的 `manifest.json` 误收了 `lumen-translate/data/`（配置与
  历史记录）和 `desktop-widget/balance_history.json`。已安装用户跑一次更新，自己填的 API Key
  会被覆盖成空。现已把这三项从清单移除、从仓库撤销跟踪并写进 `.gitignore`。
- **更新器加保护规则**：`check-update.ps1` 现在无条件跳过 `data/`、`logs/`、`.dev/`、
  `config.json`、`api.txt`、`balance_history.json`、`widget.log`，即使清单再出错也不会覆盖用户配置。
- v2.0.4 的更新器默认拉最新 Release，所以本版发布后它会自动拿到安全清单。

## v2.0.4 修复

- **新增 `updater.zip`**：包含 `apps/manifest.json`、`apps/check-update.ps1`、`apps/更新所有软件.cmd`。
  解压到各软件同一层后运行，下载用户终于拿得到更新器。
- **更新器不再跟随 main**：`check-update.ps1` 默认解析 GitHub 最新 Release tag，只拉已发布版本；
  需要指定版本时用 `-Ref vX.Y.Z`。同时兼容仓库布局与各 zip 解压到同一层的布局。

## v2.0.3 更新

- **电脑管家**：新增「深度垃圾」与「隐私痕迹」清理（参照火绒的清理分类、PrivaZer 的隐私痕迹思路）。
  - 深度垃圾：Windows/用户临时文件、错误报告、崩溃转储、CBS/DISM/更新日志、传递优化、缩略图/图标缓存、Windows.old；可选 Prefetch 等高级项。
  - 隐私痕迹：Edge/Chrome/Brave/Firefox 历史、Cookie、缓存、站点数据；Windows 最近记录、跳转列表、运行历史、搜索记录、DNS 缓存、剪贴板、PowerShell 命令历史。
  - 可选安全擦除（删除前随机覆写文件）和 `cipher /w` 空闲空间擦除；注册表痕迹先导出备份。
  - 图形界面新增「只扫描隐私痕迹」「擦除空闲空间」按钮；命令行新增 `DeepClean`、`PrivacyScan`、`PrivacyClean`、`WipeFree`。
- **快捷方式**：10 个自制软件快捷方式全部补齐品牌图标（桌面小组件、Codex 环境搬运、汉化工具之前使用 PowerShell/cmd 默认图标）；`fix-shortcuts.ps1` 同步支持 Lumen 译、汉化工具和开机启动项修复。
- **桌面小组件**：`config.json`（含 API Key、窗口位置）改为本机私有，不再进入仓库和 Release 包。

## v2.0.2 修复

- **汉化工具**：`tools/codex-zh-cn.ps1` 补回 UTF-8 BOM。少了 BOM 时 Windows PowerShell 5.1
  会把中文当 ANSI 解析，脚本直接报语法错误。
- 同步更新 `manifest.json`。

## v2.0.1 新增

- **Lumen 译**（`lumen-translate.zip`）：划词 / 截图翻译桌面工具。选中即译、全局快捷键、
  系统托盘、在线三线路自动降级、OpenAI 兼容 AI 引擎；纯标准库 + Tkinter，无需 pip 安装。
- **汉化工具**（`hanhua-kit.zip`）：通用软件汉化流水线，支持 JSON / PO / RESX / Android
  strings.xml，带占位符保护、翻译记忆与质量检查。
- 同步更新 `manifest.json`，两个新包可通过 `apps/更新所有软件.cmd` 自动补齐。

## v2.0.0 更新

- **科技脉冲**：补回 `public/index.html`（此前被 `.gitignore` 的 `*.html` 规则排除，源码包和 Release 打开 404）；`create-shortcuts.ps1` 在没有 `TechPulse.exe` 时自动改用 Node 启动；补齐 `build-exe` 依赖并在全新检出、没有 `data/` 的情况下也能打包。
- **桌面小组件**：修复 `widget.py` 启动段缩进错误导致的启动崩溃；`启动浮窗.bat` 自动检测并安装 Pillow，缺依赖时弹窗提示而不是闪退。
- **RAW 转 JPG**：删除 `contentSplit` 的重复声明，补回 `build/app.ico`，`build.ps1` 可直接编译。
- **电脑管家 / Codex 环境搬运 / 科技脉冲 / 插件面板**：所有 PowerShell 脚本补 UTF-8 BOM，修复 Windows PowerShell 5.1 下中文脚本被按 ANSI 解析导致的语法错误。
- **新增 DSH 插件**：DeepSeek Hub、Media Studio、Query Bridge、Codex History Bridge。
- **新增工具**：DSH 插件脉冲面板、高中政治思维导图生成器、完整工具集。
- 同步更新 `manifest.json` 哈希、隐私脱敏（去掉本机用户名与绝对路径）。

## 下载内容

| 文件 | 类型 | 用法 |
| --- | --- | --- |
| `pc-toolkit.zip` | 桌面工具 | 解压后双击 `启动.bat`，系统体检 / 环境修复 / 深度垃圾与隐私清理 / 文件整理 |
| `desktop-widget.zip` | 桌面工具 | 解压后双击 `启动浮窗.bat`，天气 / DeepSeek 余额 / CPU 内存浮窗 |
| `tech-pulse.zip` | 桌面工具 | 解压后双击 `start.cmd`，每日科技新闻 + DIY 项目聚合 |
| `codex-portable.zip` | 桌面工具 | 解压后运行 `codex-portable.cmd`，打包 / 还原 Codex 工作环境 |
| `raw-to-jpg.zip` | 桌面工具 | 解压后运行 `build.ps1` 编译出 `RAW转JPG.exe`，批量把 RAW 转 JPG |
| `dsh-plugin-pulse.zip` | 桌面工具 | 解压后双击 `启动脉冲面板.cmd`，安装 / 卸载 / 诊断 DSH 插件 |
| `lumen-translate.zip` | 桌面工具 | 解压后双击 `run.cmd`，划词 / 截图翻译，在线 + AI 双引擎 |
| `hanhua-kit.zip` | 桌面工具 | 解压后 `pip install -e .`，用 `python -m hanhua` 走汉化流水线 |
| `deepseek-hub.zip` | DSH 插件 | 同步 DeepSeek 网页会话到本地 Markdown，并提供 GitHub 发布入口 |
| `media-studio.zip` | DSH 插件 | 驱动本机 FilmCraft / EffectCraft / PhotoCraft / LightCraft |
| `query-bridge.zip` | DSH 插件 | 查询 GitHub 仓库状态、DeepSeek 余额、历史会话 |
| `codex-history-bridge.zip` | DSH 插件 | 把本机 Codex 历史导入工作区 |
| `political-mindmap.zip` | 生成器 | 高中政治必修 1–2 思维导图（A4 一框一页） |
| `tools.zip` | 工具集 | 同步、发布、隐私检查、Markdown 转换等配套脚本 |
| `updater.zip` | 更新器 | 解压到各软件同一层，运行 `apps\更新所有软件.cmd`，按最新 Release 增量更新 |
| `SHA256SUMS.txt` | 校验值 | 下载后可用 `certutil -hashfile 文件名 SHA256` 核对 |

## 自动更新

仓库里的 `apps/check-update.ps1` 会按 `apps/manifest.json` 的哈希逐文件比对，
只补不一致的文件。双击 `apps/更新所有软件.cmd` 即可。

## 说明

这批代码最初是从 Codex 会话记录里的补丁重放重建的，个别功能可能与最初版本有细微差别。
v2.0.4 已修复更新器分发与版本基准问题；v2.0.3 增强了清理/隐私功能与快捷方式图标。

