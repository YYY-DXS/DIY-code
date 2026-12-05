$ErrorActionPreference = 'Stop'
# 修复/重建所有自制软件的桌面、开始菜单与开机启动快捷方式
# 用法：powershell -ExecutionPolicy Bypass -File .\fix-shortcuts.ps1

$repo = Split-Path -Parent $PSScriptRoot
$desktop = [Environment]::GetFolderPath('Desktop')
$programs = [Environment]::GetFolderPath('Programs')
$startup = [Environment]::GetFolderPath('Startup')
$startMenuFolder = Join-Path $programs '自制软件'
$powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$shell = New-Object -ComObject WScript.Shell

New-Item -ItemType Directory -Force -Path $startMenuFolder | Out-Null

function Resolve-First([string[]]$Candidates) {
  foreach ($candidate in $Candidates) {
    if ($candidate -and (Test-Path -LiteralPath $candidate)) {
      return (Resolve-Path -LiteralPath $candidate).Path
    }
  }
  return $null
}

# 图标统一复制到用户目录再引用。
# 仓库常放在中文路径或别的账户目录下，Windows 资源管理器有时读不到那里的 .ico，
# 快捷方式就会显示成白纸图标；复制到 %LOCALAPPDATA% 下最稳。
$iconsDir = Join-Path $env:LOCALAPPDATA 'SelfMadeApps\icons'
function Use-StableIcon([string]$Source, [string]$Name, [string]$Fallback = "$powershell,0") {
  if (-not $Source) { return $Fallback }
  $iconPath = ($Source -split ',')[0].Trim('"')
  if (-not (Test-Path -LiteralPath $iconPath)) { return $Fallback }
  if ($iconPath -match '\.exe$') { return "$iconPath,0" }
  try {
    New-Item -ItemType Directory -Force -Path $iconsDir | Out-Null
    $target = Join-Path $iconsDir ($Name + '.ico')
    Copy-Item -LiteralPath $iconPath -Destination $target -Force
    return "$target,0"
  } catch {
    return "$iconPath,0"
  }
}

function Save-Shortcut([string]$Path, [string]$Target, [string]$Arguments, [string]$WorkDir, [string]$Icon, [string]$Description) {
  $shortcut = $shell.CreateShortcut($Path)
  $shortcut.TargetPath = $Target
  $shortcut.Arguments = if ($Arguments) { $Arguments } else { '' }
  if ($WorkDir) { $shortcut.WorkingDirectory = $WorkDir }
  if ($Icon) { $shortcut.IconLocation = $Icon }
  if ($Description) { $shortcut.Description = $Description }
  $shortcut.Save()
}

function Save-App([string]$Name, [string]$Target, [string]$Arguments, [string]$WorkDir, [string]$Icon, [string]$Description) {
  Save-Shortcut (Join-Path $desktop "$Name.lnk") $Target $Arguments $WorkDir $Icon $Description
  Save-Shortcut (Join-Path $startMenuFolder "$Name.lnk") $Target $Arguments $WorkDir $Icon $Description
  Write-Host ("  [{0}] {1}" -f $Name, $Target)
}

Write-Host "修复自制软件快捷方式..." -ForegroundColor Cyan

# 科技脉冲：优先仓库里的最新构建，其次桌面上已有的 TechPulse.exe
$techCandidates = @((Join-Path $repo 'apps\TechPulse\TechPulse.exe'))
$techCandidates += Get-ChildItem (Join-Path $desktop 'codex') -Recurse -Filter 'TechPulse.exe' -File -ErrorAction SilentlyContinue |
  Sort-Object LastWriteTime -Descending | ForEach-Object { $_.FullName }
$techPulse = Resolve-First $techCandidates
if ($techPulse) {
  $techDir = Split-Path -Parent $techPulse
  $techIcon = "$techPulse,0"
  Save-App '科技脉冲' $techPulse '' $techDir $techIcon '每日科技新闻与 DIY 项目雷达'
  Save-Shortcut (Join-Path $startup '科技脉冲.lnk') $techPulse '--background' $techDir $techIcon '登录后在后台启动科技脉冲日报服务'
} else {
  Write-Warning '找不到 TechPulse.exe，跳过科技脉冲快捷方式'
}

# 桌面小组件
$widgetScript = Join-Path $repo 'apps\desktop-widget\launch-cards.ps1'
if (Test-Path -LiteralPath $widgetScript) {
  $widgetArgs = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $widgetScript + '"'
  $widgetIconPath = Join-Path $repo 'apps\desktop-widget\assets\app.ico'
  $widgetIcon = Use-StableIcon $widgetIconPath 'desktop-widget' "$powershell,0"
  Save-App '桌面小组件' $powershell $widgetArgs (Split-Path -Parent $widgetScript) $widgetIcon '天气 / DeepSeek 余额 / 系统资源卡片'
} else {
  Write-Warning '找不到 desktop-widget\launch-cards.ps1'
}

# 电脑管家
$pcScript = Join-Path $repo 'apps\pc-toolkit\PcToolkitGui.ps1'
$pcIconPath = Join-Path $repo 'apps\pc-toolkit\assets\app.ico'
$pcIcon = Use-StableIcon $pcIconPath 'pc-toolkit' "$powershell,0"
if (Test-Path -LiteralPath $pcScript) {
  $pcArgs = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $pcScript + '"'
  Save-App '电脑管家' $powershell $pcArgs (Split-Path -Parent $pcScript) $pcIcon '系统体检 / 修复 / 清理 / 文件整理'
} else {
  Write-Warning '找不到 pc-toolkit\PcToolkitGui.ps1'
}

# Codex 环境搬运
$codexCmd = Join-Path $repo 'apps\codex-portable\codex-portable.cmd'
if (Test-Path -LiteralPath $codexCmd) {
  $codexIconPath = Join-Path $repo 'apps\codex-portable\assets\app.ico'
  $codexIcon = Use-StableIcon $codexIconPath 'codex-portable' "$env:SystemRoot\System32\cmd.exe,0"
  Save-App 'Codex 环境搬运' $codexCmd '' (Split-Path -Parent $codexCmd) $codexIcon 'Codex 工作环境盘点 / 打包 / 还原'
} else {
  Write-Warning '找不到 codex-portable.cmd'
}

# RAW 转 JPG
$rawCandidates = @((Join-Path $repo 'apps\outputs\RAW转JPG.exe'))
$rawCandidates += Get-ChildItem (Join-Path $desktop 'codex') -Recurse -Filter 'RAW*.exe' -File -ErrorAction SilentlyContinue |
  Sort-Object LastWriteTime -Descending | ForEach-Object { $_.FullName }
$rawExe = Resolve-First $rawCandidates
if ($rawExe) {
  $rawIconPath = Join-Path $repo 'apps\raw-to-jpg\build\app.ico'
  $rawIcon = Use-StableIcon $rawIconPath 'raw-to-jpg' "$rawExe,0"
  Save-App 'RAW 转 JPG' $rawExe '' (Split-Path -Parent $rawExe) $rawIcon '批量 RAW / 图片转 JPG'
} else {
  Write-Warning '找不到 RAW 转 JPG 的 exe'
}

# DSH 插件脉冲面板
$pulseExe = Resolve-First @((Join-Path $env:LOCALAPPDATA 'DSHPluginInstaller\app-pulse\DSH-Plugin-Pulse.exe'))
if ($pulseExe) {
  Save-App 'DSH 插件脉冲面板' $pulseExe '' (Split-Path -Parent $pulseExe) "$pulseExe,0" '可视化安装 / 卸载 / 诊断 DSH 插件'
} else {
  $pulseScript = Join-Path $repo 'apps\dsh-plugin-pulse\start-pulse.ps1'
  if (Test-Path -LiteralPath $pulseScript) {
    $pulseArgs = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $pulseScript + '"'
    $pulseIconPath = Join-Path $repo 'apps\dsh-plugin-pulse\assets\icon.ico'
    $pulseFallbackIcon = Use-StableIcon $pulseIconPath 'dsh-plugin-pulse' "$powershell,0"
    Save-App 'DSH 插件脉冲面板' $powershell $pulseArgs (Split-Path -Parent $pulseScript) $pulseFallbackIcon '可视化安装 / 卸载 / 诊断 DSH 插件'
  } else {
    Write-Warning '找不到 DSH 插件脉冲面板'
  }
}

# DSH 插件安装面板（网页版）
$installerExe = Resolve-First @((Join-Path $env:LOCALAPPDATA 'DSHPluginInstaller\app\DSH-Plugin-Installer.exe'))
if ($installerExe) {
  Save-App 'DSH 插件安装面板' $installerExe '' (Split-Path -Parent $installerExe) "$installerExe,0" 'DSH 插件安装面板（网页版）'
} else {
  $installerScript = Join-Path $repo 'apps\dsh-plugin-pulse\start.ps1'
  if (Test-Path -LiteralPath $installerScript) {
    $installerArgs = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $installerScript + '"'
    $installerIconPath = Join-Path $repo 'apps\dsh-plugin-pulse\assets\icon.ico'
    $installerIcon = Use-StableIcon $installerIconPath 'dsh-plugin-installer' "$powershell,0"
    Save-App 'DSH 插件安装面板' $powershell $installerArgs (Split-Path -Parent $installerScript) $installerIcon 'DSH 插件安装面板（网页版）'
  } else {
    Write-Warning '找不到 DSH 插件安装面板'
  }
}

# DeepSeek Hub 面板
$hubExe = Join-Path $repo 'plugins\deepseek-hub\desktop\DeepSeekHubPanel.exe'
if (Test-Path -LiteralPath $hubExe) {
  Save-App 'DeepSeek Hub 面板' $hubExe '' (Split-Path -Parent $hubExe) "$hubExe,0" 'DeepSeek 会话同步与发布状态面板'
} else {
  # 没有编译好的 exe 时退回 PowerShell 面板，但图标仍用插件自己的 app.ico
  $hubPanel = Join-Path $repo 'plugins\deepseek-hub\desktop\HubPanel.ps1'
  if (Test-Path -LiteralPath $hubPanel) {
    $hubIconPath = Join-Path $repo 'plugins\deepseek-hub\desktop\app.ico'
    $hubIcon = Use-StableIcon $hubIconPath 'deepseek-hub' "$powershell,0"
    $hubArgs = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $hubPanel + '"'
    Save-App 'DeepSeek Hub 面板' $powershell $hubArgs (Split-Path -Parent $hubPanel) $hubIcon 'DeepSeek 会话同步与发布状态面板'
  } else {
    Write-Warning '找不到 DeepSeek Hub 面板'
  }
}

# 鲸鱼娘桌宠（托盘图标来自 assets\tray.ico）
$whaleCmd = Join-Path $repo 'plugins\whale-notify\启动鲸鱼娘桌宠.cmd'
if (Test-Path -LiteralPath $whaleCmd) {
  $whaleIconPath = Join-Path $repo 'plugins\whale-notify\assets\tray.ico'
  $whaleIcon = Use-StableIcon $whaleIconPath 'whale-notify' "$env:SystemRoot\System32\cmd.exe,0"
  Save-App '鲸鱼娘桌宠' $whaleCmd '' (Split-Path -Parent $whaleCmd) $whaleIcon 'DSH 回合结束 / 等待回复时的桌面提示'
}

# AEP → EffectCraft 转写器（有构建产物时才建快捷方式）
$aepExe = Resolve-First @(
  (Join-Path $repo 'dist-bin\aep2ecproj.exe'),
  (Join-Path $repo 'tools\aep2ecproj\dist\aep2ecproj.exe')
)
if ($aepExe) {
  Save-App 'AEP 转写器' $aepExe '' (Split-Path -Parent $aepExe) "$aepExe,0" '把 After Effects 工程转写成 EffectCraft 工程'
}

# Lumen 译
$lumenEntry = Join-Path $repo 'apps\lumen-translate\main.pyw'
$lumenPy = Resolve-First @(
  (Join-Path $env:USERPROFILE '.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\pythonw.exe'),
  (Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\pythonw.exe')
)
if ((Test-Path -LiteralPath $lumenEntry) -and $lumenPy) {
  $lumenArgs = '"' + $lumenEntry + '"'
  $lumenIconPath = Join-Path $repo 'apps\lumen-translate\assets\lumen.ico'
  $lumenIcon = Use-StableIcon $lumenIconPath 'lumen-translate' "$lumenPy,0"
  Save-App 'Lumen 译' $lumenPy $lumenArgs (Split-Path -Parent $lumenEntry) $lumenIcon '划词 / 截图翻译'
} else {
  Write-Warning '找不到 Lumen 译的入口或 pythonw'
}

# 汉化工具（命令行）
$hanhuaCmd = Join-Path $repo 'apps\hanhua-kit\run.cmd'
if (Test-Path -LiteralPath $hanhuaCmd) {
  $hanhuaIconPath = Join-Path $repo 'apps\hanhua-kit\assets\app.ico'
  $hanhuaIcon = Use-StableIcon $hanhuaIconPath 'hanhua-kit' "$env:SystemRoot\System32\cmd.exe,0"
  Save-App '汉化工具' $hanhuaCmd '' (Split-Path -Parent $hanhuaCmd) $hanhuaIcon '通用软件汉化流水线（命令行）'
} else {
  Write-Warning '找不到 hanhua-kit\run.cmd'
}

# 清理旧的重复快捷方式
Remove-Item (Join-Path $desktop 'TechPulse.exe.lnk') -Force -ErrorAction SilentlyContinue
Remove-Item (Join-Path $desktop 'Lumen Translate.lnk') -Force -ErrorAction SilentlyContinue
Remove-Item (Join-Path $programs '电脑管家.lnk') -Force -ErrorAction SilentlyContinue
Remove-Item (Join-Path $programs '科技脉冲.lnk') -Force -ErrorAction SilentlyContinue
Remove-Item (Join-Path $programs 'Lumen Translate.lnk') -Force -ErrorAction SilentlyContinue

# 修复开机启动的 VBS（桌面小组件 / DeepSeek 同步桥）
if (Test-Path -LiteralPath $widgetScript) {
  $widgetVbs = @'
Dim sh
Set sh = CreateObject("WScript.Shell")
sh.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ""__SCRIPT__""", 0, False
'@
  $widgetVbs = $widgetVbs.Replace('__SCRIPT__', $widgetScript)
  Set-Content -LiteralPath (Join-Path $startup '桌面小组件.vbs') -Value $widgetVbs -Encoding ASCII
  Write-Host "  [桌面小组件.vbs] $widgetScript"
}

$bridgeServer = Join-Path $repo 'tools\deepseek_bridge\server.py'
$dshPython = Join-Path $env:USERPROFILE '.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe'
if ((Test-Path -LiteralPath $bridgeServer) -and (Test-Path -LiteralPath $dshPython)) {
  $bridgeVbs = @'
Dim fso, shell, python, backend
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
python = "__PYTHON__"
backend = "__BACKEND__"
If Not fso.FileExists(python) Then python = "python"
If Not fso.FileExists(backend) Then WScript.Quit
shell.Run """" & python & """ """ & backend & """", 0, False
'@
  $bridgeVbs = $bridgeVbs.Replace('__PYTHON__', $dshPython).Replace('__BACKEND__', $bridgeServer)
  Set-Content -LiteralPath (Join-Path $startup 'DeepSeek同步桥.vbs') -Value $bridgeVbs -Encoding ASCII
  Write-Host "  [DeepSeek同步桥.vbs] $bridgeServer"
}

# 修复旧的“桌面美化启动器”开机项
$enhanceCandidates = @(
  (Join-Path $desktop 'codex\2026-10-23\new-chat\outputs\Start-DesktopEnhancements.ps1'),
  (Join-Path $repo 'codex\2026-10-23\new-chat\outputs\Start-DesktopEnhancements.ps1')
)
$enhance = Resolve-First $enhanceCandidates
if ($enhance) {
  $enhanceIcon = "$powershell,0"
  $rainmeter = 'C:\Program Files\Rainmeter\Rainmeter.exe'
  if (Test-Path -LiteralPath $rainmeter) { $enhanceIcon = "$rainmeter,0" }
  $enhanceArgs = '-NoLogo -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $enhance + '" -StartupMode'
  Save-Shortcut (Join-Path $startup '桌面美化启动器.lnk') $powershell $enhanceArgs (Split-Path -Parent $enhance) $enhanceIcon '登录后启动桌面美化组件'
  Write-Host "  [桌面美化启动器] $enhance"
}

Write-Host ""
Write-Host "完成。桌面与开始菜单「自制软件」文件夹已更新。" -ForegroundColor Green
