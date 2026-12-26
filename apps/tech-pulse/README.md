# 科技脉冲 Tech Pulse

一个运行在本机的每日科技新闻与 DIY 项目雷达。它会在你设置的时间抓取多个来源，按影响力重新排序，并生成一份保存到本机的日报。

## 直接开始

1. 安装 Node.js 20 或更高版本。
2. 双击 `start.cmd`，浏览器会打开 <http://127.0.0.1:4173>。
3. 点击“立即生成”完成第一份日报。
4. 打开“设置”，把每日推送时间改成你希望的时间。

关闭服务可双击 `stop.cmd`。日报和设置保存在本机 `data/`。默认只显示 Windows
本地通知；只有在你主动配置 Webhook 或 Server酱后，日报内容才会推送给你指定的服务。

## 中英双语与正文摘录

顶栏的「双语」默认开启：英文的**标题、摘要、正文摘录、作者、来源**都会在原文下方（或后面）
补上中文译文，原文始终保留。

- 译文优先复用本机 **Lumen 译**里已经配置好的 AI 线路（DeepSeek / OpenAI 兼容，读取其
  i_base_url / i_key），批量翻译、速度快；没配 Key 时才退回有道 / MyMemory 免费线路；
- 免费线路有限流（有道约 6 次后返回 411、MyMemory 约 25 次后 429），所以只翻译**进入视口**
  的内容，展开正文/打开阅读器时用高优先级插队；
- 翻译失败会按 3s / 8s / 20s / 45s / 60s 退避自动重试，顶栏按钮会显示「译中…」；
- 正文摘录默认折叠，**展开时才翻译**里面的段落；
- 结果缓存在 data/translate-cache.json，同一句话只请求一次；
- 关掉「双语」只隐藏译文，原文不受影响；纯中文内容不会被送去翻译。
## 网页摘录怎么取

正文按四条链路依次尝试，取完整度最高的一个：

1. **JSON-LD**：新闻站常见的 rticleBody 结构化数据；
2. **正文容器**：rticle / main / .article-body / .post-content / .entry-content /
   .story-body 等常见 class、id；
3. **整页段落**：容器都没命中时扫描全页 <p>；
4. **文本块**：对不用 <p> 的站点，按 div / r 切块提取。

作者与来源优先取 JSON-LD 的 uthor / publisher，其次取 <meta name="author">、
og:site_name、RSS 的 uthor/dc:creator；正文最多保留 8000 字，按段落展示。

## 今日推荐

科技榜第一条带「★ 今日推荐」主推标，DIY 榜第一条带「今日主推」标记，方便一眼看到
今天最值得读的一条。
## 立即生成会换一批

手动点「立即生成」时会跳过最近几期已经上过榜的条目，优先挑选没看过的新内容，生成后提示
「已换一批：N 条新内容」；自动定时推送保持正常排序，不受影响。最近出现过的条目记录在
data/state.json 的 ecentItemIds。
## 定时推送什么时候生效

定时器在本地服务运行时工作。电脑关机或服务退出后，它不会凭空运行。

如果希望登录 Windows 后自动启动服务，在 PowerShell 中运行：

```powershell
cd "本工具目录"
powershell -ExecutionPolicy Bypass -File .\install-autostart.ps1
```

移除自动启动：

```powershell
powershell -ExecutionPolicy Bypass -File .\remove-autostart.ps1
```

如果使用源码包（没有 `TechPulse.exe`），可以运行 `create-shortcuts.ps1` 生成桌面与
开机启动快捷方式。脚本会自动判断：有 `TechPulse.exe` 就用它，没有就改用 Node 启动
`server.mjs`，因此不再要求先编译 exe。

```powershell
powershell -ExecutionPolicy Bypass -File .\create-shortcuts.ps1
```

## 内容来源

- 科技媒体 RSS：默认包含 IT之家、少数派、Ars Technica、The Verge、TechCrunch、IEEE Spectrum，可在设置中增删。
- Hacker News：读取热门条目、点数和讨论数。
- B站：按可编辑搜索词读取近期视频，使用播放、弹幕和收藏数据。
- GitHub：轮换扫描最多四个高优先级 topics，读取近期创建项目的 stars、forks 和描述。

“影响力”不是单一阅读量。日报按以下维度加权：

- 30% 时间新鲜度
- 24% 与你关键词的匹配度
- 24% 来源内的互动热度
- 12% 来源质量
- 10% 跨来源相似主题共振

## 通知

设置中可以启用：

- Windows 系统 Toast
- 页面打开时的浏览器通知
- 通用 JSON Webhook
- Server酱 SendKey

Webhook 会收到 `title`、`text`、`markdown`、`url` 和完整 `report` 字段。

## 可选环境变量

不设置也能使用。设置后可提高稳定性或请求额度：

```powershell
$env:GITHUB_TOKEN = "github_pat_xxx"
$env:BILIBILI_COOKIE = "SESSDATA=xxx; bili_jct=xxx"
```

请在启动服务的同一个终端里设置，或通过 Windows 系统环境变量配置。不要把这些值写进 RSS 地址或 Webhook。

## 常用命令

```powershell
npm install          # 安装依赖（也支持 pnpm install）
npm start            # 以源码方式启动
npm test             # 跑单元测试
npm run dev          # 改代码时自动重启
npm run build:exe    # 打包成 TechPulse.exe（需要 Node 在 PATH 里）
```

`build:exe` 会生成 `apps/TechPulse/TechPulse.exe` 与配套文件；打包完成后可直接运行
`create-shortcuts.ps1` 创建快捷方式。

端口默认是 `4173`，可设置 `PORT` 环境变量改变端口。

## 已知边界

- GitHub 未登录搜索有频率限制，短时间内反复生成可能只返回部分来源。
- B站接口偶尔会触发风控；设置 Cookie 或稍后重试可恢复。
- 英文内容的中文译文来自公开翻译线路，偶尔会出现专有名词音译不统一的情况。
- 每个来源的统计口径不同，所以排序分数是“影响力指数”，不是统一阅读量。
