# 构建 aep2ecproj.exe（Windows 单文件）
# 用法：
#   .\build-exe.ps1                     # 构建到仓库根目录 dist-bin/
#   .\build-exe.ps1 -PythonExe "<python.exe>" -OutDir dist-bin
param(
    [string]$PythonExe = "python",
    [string]$OutDir = "dist-bin"
)

$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$repo = Split-Path -Parent (Split-Path -Parent $here)
Set-Location $here

Write-Host "[1/3] 安装依赖" -ForegroundColor Yellow
& $PythonExe -m pip install --quiet pyinstaller py-aep
if ($LASTEXITCODE -ne 0) { throw "pip install 失败" }

Write-Host "[2/3] PyInstaller 打包" -ForegroundColor Yellow
$pyiArgs = @(
    '--noconfirm', '--clean', '--onefile', '--console',
    '--name', 'aep2ecproj',
    '--collect-data', 'py_aep',
    '--collect-submodules', 'py_aep'
)
# 有本地效果目录缓存就一起打进去（首次运行少一次探测）
if (Test-Path (Join-Path $here 'data\ec_catalog.json')) {
    $pyiArgs += @('--add-data', 'data;aep2ec\data')
}
# 应用图标：资源管理器、任务栏、快捷方式都读它
$iconPath = Join-Path $here 'assets\app.ico'
if (Test-Path -LiteralPath $iconPath) {
    $pyiArgs += @('--icon', $iconPath)
}
$pyiArgs += 'aep2ecproj.py'

& $PythonExe -m PyInstaller @pyiArgs
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 打包失败" }

Write-Host "[3/3] 复制到 $OutDir" -ForegroundColor Yellow
$target = Join-Path $repo $OutDir
New-Item -ItemType Directory -Force -Path $target | Out-Null
Copy-Item (Join-Path $here 'dist\aep2ecproj.exe') (Join-Path $target 'aep2ecproj.exe') -Force

$exe = Join-Path $target 'aep2ecproj.exe'
Write-Host ("完成：{0} ({1:N1} MB)" -f $exe, ((Get-Item $exe).Length / 1MB)) -ForegroundColor Green
Write-Host "冒烟测试："
& $exe --help | Select-Object -First 1
