[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$appRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$launcher = Join-Path $appRoot "launch-cards.ps1"

function Write-RevealLog {
  param([Parameter(Mandatory)][string]$Message)
  try {
    [IO.File]::AppendAllText(
      (Join-Path $appRoot "widget.log"),
      "[$(Get-Date -Format 'HH:mm:ss')] [shortcut] $Message" + [Environment]::NewLine,
      [Text.UTF8Encoding]::new($false)
    )
  }
  catch {}
}

function Test-WidgetBridge {
  try {
    $response = Invoke-WebRequest -Uri "http://127.0.0.1:8765/state" -UseBasicParsing -TimeoutSec 2
    return ($response.StatusCode -eq 200)
  }
  catch {
    return $false
  }
}

function Get-WidgetHostState {
  if (-not ("LumenRevealNative" -as [type])) {
    Add-Type @'
using System;
using System.Runtime.InteropServices;
using System.Text;

public static class LumenRevealNative {
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern IntPtr FindWindowEx(IntPtr parent, IntPtr childAfter, string className, string windowTitle);

    [DllImport("user32.dll")]
    public static extern bool IsWindowVisible(IntPtr hwnd);

    [DllImport("user32.dll")]
    public static extern IntPtr GetForegroundWindow();

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern int GetClassName(IntPtr hwnd, StringBuilder className, int maxCount);

    public static bool IsHostVisible() {
        IntPtr progman = FindWindowEx(IntPtr.Zero, IntPtr.Zero, "Progman", null);
        IntPtr host = FindWindowEx(progman, IntPtr.Zero, "LumenDesktopHost", null);
        return host != IntPtr.Zero && IsWindowVisible(host);
    }

    public static string ForegroundClass() {
        StringBuilder value = new StringBuilder(256);
        GetClassName(GetForegroundWindow(), value, value.Capacity);
        return value.ToString();
    }
}
'@
  }

  return [pscustomobject]@{
    HostVisible = [LumenRevealNative]::IsHostVisible()
    ForegroundClass = [LumenRevealNative]::ForegroundClass()
  }
}

function Stop-OwnedWidgetProcesses {
  Write-RevealLog "开始恢复：停止本组件残留进程"
  # LumenDesktopHost 与 AudioBridge 都是本组件独占的程序名；宿主退出后
  # launcher.py 会自动关闭数据桥并自行退出。
  Get-Process -Name "LumenDesktopHost" -ErrorAction SilentlyContinue |
    Stop-Process -Force -ErrorAction SilentlyContinue
  Start-Sleep -Milliseconds 800

  $launcherMarker = Join-Path $appRoot "bridge\launcher.py"
  Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and $_.CommandLine.Contains($launcherMarker) } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

  Get-Process -Name "AudioBridge" -ErrorAction SilentlyContinue |
    Stop-Process -Force -ErrorAction SilentlyContinue

  Start-Sleep -Milliseconds 500
  Write-RevealLog "残留进程清理完成，准备重新启动"
}

try {
  $hostProcess = Get-Process -Name "LumenDesktopHost" -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($hostProcess -and (Test-WidgetBridge)) {
    $state = Get-WidgetHostState
    if ($state.HostVisible) {
        Write-RevealLog "宿主可见，唤回桌面"
      if ($state.ForegroundClass -notin @("Progman", "WorkerW")) {
        $shellApp = New-Object -ComObject Shell.Application
        $shellApp.ToggleDesktop()
        Start-Sleep -Milliseconds 500
      }
      exit 0
    }
    else {
      Write-RevealLog "检测到宿主进程存在但窗口不可见/已失效"
    }
  }

  # 只有用户主动点击快捷方式且健康探测失败时才恢复本组件。
  Stop-OwnedWidgetProcesses
  & "$env:WINDIR\System32\WindowsPowerShell\v1.0\powershell.exe" `
    -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File $launcher
  Write-RevealLog "启动器返回码=$LASTEXITCODE"
  if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

  $deadline = [DateTime]::UtcNow.AddSeconds(25)
  do {
    Start-Sleep -Milliseconds 500
    $hostProcess = Get-Process -Name "LumenDesktopHost" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($hostProcess -and (Test-WidgetBridge) -and (Get-WidgetHostState).HostVisible) {
      Write-RevealLog "恢复成功，宿主窗口与数据桥均可见可用"
      $state = Get-WidgetHostState
      if ($state.ForegroundClass -notin @("Progman", "WorkerW")) {
        $shellApp = New-Object -ComObject Shell.Application
        $shellApp.ToggleDesktop()
      }
      Start-Sleep -Milliseconds 700
      exit 0
    }
  } while ([DateTime]::UtcNow -lt $deadline)
  Write-RevealLog "恢复超时：宿主窗口或数据桥未在 25 秒内就绪"
  exit 1
}
catch {
  try {
    Write-RevealLog "唤回失败: $($_.Exception.Message)"
  }
  catch {}
  exit 1
}
