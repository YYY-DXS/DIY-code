# aep2ecproj — After Effects (.aep) → EffectCraft (.ecproj) 转写器

把 After Effects 工程转写成 EffectCraft 可直接打开、可继续编辑、可渲染的 `.ecproj` 工程。

> **Windows 免安装版**：[`dist-bin/aep2ecproj.exe`](../../dist-bin/aep2ecproj.exe)（单文件，约 21 MB，需本机已安装 EffectCraft）
>
> ```powershell
> .\aep2ecproj.exe "校徽动画.aep" -o "校徽动画.ecproj" --report report.md
> ```

不是因为“格式差不多”而硬转：AEP 是闭源 RIFX 二进制，`.ecproj` 是 EffectCraft 自己的 JSON 工程。这个工具走的是**两段式转写**：

```text
.aep ──py-aep──▶ scene.json（与语言/格式无关的中间场景）
                   │
                   ├─ 解析：合成、图层、父子、3D、混合模式、轨道遮罩、关键帧/缓动、
                   │        效果及参数、蒙版、矢量形状、相机、表达式
                   ▼
             build.jsx（EffectCraft 的 AE 兼容脚本）
                   │  effectcraft-cli script
                   ▼
                .ecproj
```

这样做的好处：

- 用 EffectCraft 自己的脚本引擎写工程，不碰它内部的 id / 时间基 / 属性树，不会写出“看起来像但打不开”的文件；
- 中间产物 `scene.json` 和 `build.jsx` 都可读、可 diff、可手改后重跑；
- 参数映射、单位换算、告警都落在报告里，而不是藏在黑盒里。

## 安装与依赖

EXE 版：下载 `dist-bin/aep2ecproj.exe` 即可，Python 依赖已打进单文件。

源码版：

```powershell
pip install -r requirements.txt   # 只有 py-aep 一个依赖
```

- EffectCraft 0.8+（`effectcraft-cli`）。默认从 `C:\Program Files\EffectCraft\effectcraft-cli.exe`
  或 `PATH` 查找，也可以用 `--cli` / 环境变量 `EFFECTCRAFT_CLI` 指定。
- 不需要 numpy、ffmpeg 等额外依赖。

## 用法

```powershell
# 基本转换
python aep2ecproj.py "校徽动画.aep" -o "out\校徽动画.ecproj"

# 只解析、不调用 EffectCraft（先看映射和告警）
python aep2ecproj.py "校徽动画.aep" -o "out\x.ecproj" --dry-run

# 同时导出可检查的中间产物，并渲染几张预览帧
python aep2ecproj.py "校徽动画.aep" -o "out\x.ecproj" `
    --scene out\x.scene.json --jsx out\x.build.jsx `
    --preview 0.5,2.5,5,7.5

# 素材是 AE 的“收集文件”目录时，额外指定素材搜索目录
python aep2ecproj.py "project.aep" -o "out\p.ecproj" --assets-dir "D:\项目\素材"
```

常用参数：

| 参数 | 作用 |
|---|---|
| `-o/--output` | 输出 `.ecproj`（默认与源文件同目录） |
| `--scene` / `--jsx` | 中间场景 JSON / 生成的构建脚本路径 |
| `--assets-dir` | 源素材找不到时的额外搜索目录（默认还会在 AEP 同目录、`(素材)`、`assets` 下找） |
| `--dry-run` | 只产出 scene/json，不运行 EffectCraft |
| `--preview 0.5,2,4` | 转换后用 `render-frame` 输出 PNG 预览 |
| `--report report.md` | 输出 Markdown 转换报告 |
| `--comp` | 预览/检查时使用的合成名（默认选没有被别的合成引用的顶层合成） |
| `--json` | 以 JSON 打印报告（便于 CI） |

## 映射范围

**完整转写**

- 合成：尺寸、帧率、时长、背景色、快门角、运动模糊开关
- 图层：上下顺序、名称、开关、入点/出点/起始时间/拉伸、3D 开关、混合模式、父子、轨道遮罩（Alpha/Luma 及反转）
- 变换：Anchor / Position / Scale / Rotation / Orientation / X-Y-Z Rotation / Opacity，含关键帧与线性/贝塞尔/定格插值、时间缓动
- 分离维度：`Position` 的 `dimensionsSeparated`，以及 `X/Y/Z Position` 上的表达式（例如 `index`）
- 效果：EffectCraft 支持的 300+ 内置效果；参数按 **ADBE match name + 英文参数名** 匹配，不依赖 AEP 的本地化文字
- 效果参数关键帧、枚举（AE/EC 都是 1-based，直接对拷）、颜色、点、图层参数
- 蒙版：路径（顶点/切线/闭合）、模式、羽化、不透明度、扩展
- 矢量形状：组、路径、描边、填充、虚线/锥形/波浪、组变换（镜像 ADBE Vector 树）
- 相机：位置、POI（目标点）、缩放/景深等相机选项
- 表达式：图层/效果参数上的表达式字符串原样写入（EffectCraft 使用 AE 表达式语法）
- 静态图层（纯色、Null、调整图层）、PNG/视频素材、预合成嵌套

**近似或降级**

- 相机挂在带旋转的空对象上：EffectCraft 的 POI 不随父级旋转，直接父子会让镜头“看丢”。
  工具会把父级变换**烘焙**成相机的世界坐标 `Position` / `Point of Interest` 关键帧（30 Hz 采样），
  保留环绕运动与构图；代价是相机不再继承父级、滚转（roll）按世界 Y 轴向上。
- Vegas 的隐藏 `Segments` 控制、阈值/容差单位：AE 的 Threshold 是 0–255、Tolerance 0–5，
  EffectCraft 是 0–100 / 0–1，转换时按 Adobe 模板中的参数范围做线性换算。
- 文本图层：内容与基本属性会带上，复杂排版/逐字动画只保留文本层本身。
- 图层样式（Layer Styles）、高级矢量操作（修剪路径、重复器、合并、偏移等）当前跳过并写告警。
- 第三方插件效果：EffectCraft 没有就记为未解析，其它参数照常转换。
- 深度：EffectCraft 与 AE 的渲染器不同（经典 3D / CC 效果实现细节不同），结果做到“效果级一致”，
  不承诺逐像素一致，通常需要 1–2 轮对比调参。

## 生成物

- `*.ecproj` — 可在 EffectCraft 打开/渲染的工程
- `*.scene.json` — 中间场景（合成、图层、效果、关键帧的完整快照）
- `*.build.jsx` — 生成脚本，可手改后重新执行：
  `effectcraft-cli --empty script x.build.jsx`
- `*_preview/*.png` — 指定时间点的预览帧
- `report.md` — 转换统计、效果映射、未解析参数、素材缺失等

## 代码结构

```text
aep2ecproj.py           CLI 入口（源码 / exe 共用）
aep2ec/
  reader.py             py-aep 工程 → scene（语言无关、可 JSON 化）
  effectdefs.py         读取 py-aep 内置的 Adobe 效果模板，取英文参数名/范围
  mapping.py            AE 枚举 → EffectCraft 名称、效果与参数匹配算法
  ec.py                 effectcraft-cli 封装（效果目录、参数树探测、脚本执行）
  cameras.py            相机父级变换烘焙
  jsxgen.py             scene → EffectCraft JSX
  report.py             Markdown 转换报告
build-exe.ps1           构建 dist-bin/aep2ecproj.exe
tests/                  单元测试 + 真实 AEP 集成测试
```

## 构建 exe

```powershell
.\build-exe.ps1
```

脚本调用 PyInstaller 打单文件，并把 py-aep 自带的 Adobe 效果模板打进去；
产物写到仓库根目录 `dist-bin/aep2ecproj.exe`。

## 实测

| 工程 | 规模 | 结果 |
|---|---|---|
| `校徽动画.aep`（7 合成 / 65 图层 / 10 效果，60 fps 8 s） | Vegas、CC Glass、CC Blobbylize、CC Radial Fast Blur、Gaussian Blur、Fill、Exposure、Turbulent Displace、Linear Wipe | 7 个合成、65 个图层、10/10 效果全部解析；`z = index` 表达式、相机父级烘焙、轨道遮罩、22 层 3D 描边全部生效 |
| `logo工程文件.aep`（24 合成 / 123 图层 / 134 效果，4K 30 fps） | 含表达式控件、Wave Warp、Pro Levels、大量 3D | 129/134 效果解析；未解析项与缺失参数全部写入报告 |

## 测试

```powershell
python -m unittest discover -s tests -v
```

单元测试覆盖：枚举/混合模式表、效果别名（APC Vegas → Vegas）、本地化参数名匹配、嵌套参数路径（Exposure Master/Red）、
2D/3D 变换归一化、分离维度位置、相机父级烘焙、素材路径解析与真实 AEP 的集成转换（需要本机有样例文件）。

## 已知工程限制

- `effectcraft-cli` 的 headless 渲染默认走 CPU，带重效果（CC Radial Fast Blur 等）时单帧可能数秒；
  预览建议用 `--max-side` 或 `--resolution quarter`。
- 素材路径会写成绝对路径；跨机器移动工程时需要重新链接素材。
- 表达式里如果用了 AE 专属对象（如 `thisComp.layer("x").sourceRectAtTime()`）而 EffectCraft 未实现，
  会在渲染时暴露；转换阶段无法静态判断。

## 许可

MIT，与仓库其他工具一致。
