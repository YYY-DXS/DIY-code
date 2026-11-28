$ErrorActionPreference = "Stop"

$appRoot = Split-Path -Parent $MyInvocation.MyCommand.Path

function Find-Pythonw {
  # 优先用本机自带 Pillow 的运行时（DSH / Codex），其次用 PATH 里的 Python。
  $candidates = @(
    (Join-Path $env:USERPROFILE ".dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\pythonw.exe"),
    (Join-Path $env:USERPROFILE ".cache\codex-runtimes\codex-primary-runtime\dependencies\python\pythonw.exe")
  )
  foreach ($candidate in $candidates) {
    if (Test-Path -LiteralPath $candidate) { return $candidate }
  }
  $onPath = Get-Command pythonw.exe -ErrorAction SilentlyContinue
  if ($onPath) { return $onPath.Source }
  return $null
}

$pythonw = Find-Pythonw
if (-not $pythonw) {
  Write-Host "没有找到 Python。请先安装 Python 3.10 以上版本（安装时勾选 Add to PATH）。"
  exit 1
}

$python = Join-Path (Split-Path -Parent $pythonw) "python.exe"
if (-not (Test-Path -LiteralPath $python)) {
  $systemPython = Get-Command python.exe -ErrorAction SilentlyContinue
  if (-not $systemPython) {
    Write-Host "找到了 pythonw，但没有找到 python.exe，无法检查/安装依赖。"
    exit 1
  }
  $python = $systemPython.Source
}

# Pillow 画界面，winrt 读 Windows 媒体会话；缺了就自动装，不让用户自己猜。
& $python -c "import PIL" *> $null
if ($LASTEXITCODE -ne 0) {
  Write-Host "首次运行：正在安装 Pillow 依赖（只需一次）..."
  & $python -m pip install --user --disable-pip-version-check -r (Join-Path $appRoot "requirements.txt")
  if ($LASTEXITCODE -ne 0) {
    Write-Host ""
    Write-Host "依赖安装失败。请检查网络后重试，或手动运行："
    Write-Host "  `"$python`" -m pip install -r `"$appRoot\requirements.txt`""
    exit 1
  }
}

# 旧的 layered 版本如果还开着，先退出，避免和 WebView2 桌面层叠在一起。
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
  Where-Object { $_.CommandLine -match 'desktop-widget\\cards\.py' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

# WebView2 宿主必须在 Medium IL 路径运行；优先用已部署的 Public 副本。
$hostDir = "C:\Users\Public\LumenDesktopHost"
$hostExe = Join-Path $hostDir "LumenDesktopHost.exe"
if (-not (Test-Path -LiteralPath $hostExe)) {
  $localHost = Join-Path $appRoot "host"
  if (Test-Path -LiteralPath (Join-Path $localHost "LumenDesktopHost.exe")) {
    New-Item -ItemType Directory -Path $hostDir -Force | Out-Null
    Copy-Item (Join-Path $localHost "*") $hostDir -Recurse -Force
  }
}
if (-not (Test-Path -LiteralPath $hostExe)) {
  Write-Host "缺少 WebView2 宿主 LumenDesktopHost.exe，无法启动真桌面层。"
  exit 1
}

# 已经有宿主时直接退出，避免重复开 bridge。
if (Get-Process -Name "LumenDesktopHost" -ErrorAction SilentlyContinue) {
  exit 0
}

$launcher = Join-Path $appRoot "bridge\launcher.py"
$webDir = Join-Path $appRoot "web"
if (-not (Test-Path -LiteralPath $launcher)) {
  Write-Host "缺少 bridge\launcher.py，无法启动。"
  exit 1
}

Start-Process -FilePath $pythonw -ArgumentList @(
  "`"$launcher`"",
  "--widget-dir", "`"$appRoot`"",
  "--web-dir", "`"$webDir`"",
  "--host-path", "`"$hostDir`""
) -WorkingDirectory $appRoot
