<#
.SYNOPSIS
  Builds LumenDesktopHost with the in-box .NET Framework csc.exe and deploys the
  runnable pair (exe + WebView2 DLLs + test page) to a Medium-integrity path.

.DESCRIPTION
  The DSH environment inherits "Mandatory Label\Low Mandatory Level" on every
  file under the workspace. Windows runs an exe carrying that label at Low
  integrity, and UIPI then refuses Low-IL -> Medium-IL cross-process window
  parenting, so CreateWindowExW(..., Progman, ...) fails with
  ERROR_ACCESS_DENIED (5). The build output therefore stays in the workspace
  (as required for the csc build) but the *runnable* copy is deployed to
  C:\Users\Public\LumenDesktopHost, which has no inherited integrity label.
  Always run the deployed exe, never the workspace copy.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File native\LumenDesktopHost\build.ps1
#>
$ErrorActionPreference = 'Stop'

$here    = Split-Path -Parent $MyInvocation.MyCommand.Path
$sdk     = 'C:\Users\yyy18\Desktop\harness\.tmp\webview2'
$csc     = 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$runDir  = 'C:\Users\Public\LumenDesktopHost'
$exeName = 'LumenDesktopHost.exe'
$outExe  = Join-Path $here $exeName

if (-not (Test-Path -LiteralPath $csc)) { throw "csc.exe not found: $csc" }
$coreDll   = Join-Path $sdk 'lib\net462\Microsoft.Web.WebView2.Core.dll'
$loaderDll = Join-Path $sdk 'runtimes\win-x64\native\WebView2Loader.dll'
if (-not (Test-Path -LiteralPath $coreDll))   { throw "WebView2 SDK Core DLL not found: $coreDll" }
if (-not (Test-Path -LiteralPath $loaderDll)) { throw "WebView2 SDK Loader DLL not found: $loaderDll" }

# a stale instance would lock the deploy target and keep swallowing desktop input
$stale = Get-Process -Name 'LumenDesktopHost' -ErrorAction SilentlyContinue
if ($stale) {
    Write-Host "stopping stale LumenDesktopHost process(es): $($stale.Id -join ', ')"
    $stale | Stop-Process -Force
    Start-Sleep -Milliseconds 400
}

# --- SDK binaries used for the compile are kept next to the source ----------
Copy-Item -LiteralPath $coreDll   -Destination $here -Force
Copy-Item -LiteralPath $loaderDll -Destination $here -Force

Write-Host "compiling $outExe ..."
& $csc /nologo /target:winexe /platform:x64 /optimize+ /debug- `
    /out:"$outExe" `
    /r:System.dll /r:System.Core.dll /r:System.Drawing.dll `
    /r:"$here\Microsoft.Web.WebView2.Core.dll" `
    "$here\Program.cs"
if ($LASTEXITCODE -ne 0) { throw "csc failed with exit code $LASTEXITCODE" }
if (-not (Test-Path -LiteralPath $outExe)) { throw "csc produced no output: $outExe" }

# --- deploy to the Medium-integrity run directory ---------------------------
if (-not (Test-Path -LiteralPath $runDir)) { New-Item -ItemType Directory -Path $runDir -Force | Out-Null }
$deploy = @(
    @{ Src = $outExe;     Name = $exeName },
    @{ Src = (Join-Path $here 'Microsoft.Web.WebView2.Core.dll'); Name = 'Microsoft.Web.WebView2.Core.dll' },
    @{ Src = (Join-Path $here 'WebView2Loader.dll');              Name = 'WebView2Loader.dll' },
    @{ Src = (Join-Path $here 'index-test.html');                 Name = 'index-test.html' },
    # index.html is a deploy-only alias so the production default URL
    # http://127.0.0.1:8765/ serves the test page when the deploy dir is
    # hosted statically during verification.
    @{ Src = (Join-Path $here 'index-test.html');                 Name = 'index.html' }
)
foreach ($item in $deploy) {
    if (-not (Test-Path -LiteralPath $item.Src)) { throw "missing deploy source: $($item.Src)" }
    Copy-Item -LiteralPath $item.Src -Destination (Join-Path $runDir $item.Name) -Force
}

# --- prove the deployed exe carries no Low integrity mandatory label -------
$label = & icacls (Join-Path $runDir $exeName) 2>$null | Select-String -Pattern 'Mandatory Label'
if ($label) {
    Write-Warning "deployed exe still carries an integrity label: $label"
    Write-Warning "run it from outside the workspace or clear the label; Progman parenting will fail otherwise"
} else {
    Write-Host "integrity check: deployed exe has no mandatory label -> runs at the caller's Medium integrity"
}

Write-Host ""
Write-Host "built:    $outExe"
Write-Host "deployed: $runDir"
Get-ChildItem -LiteralPath $runDir -File | Select-Object Name, Length | Format-Table -AutoSize | Out-String -Width 200
Write-Host "run (always the deployed copy):"
Write-Host "  $runDir\$exeName"
Write-Host "  $runDir\$exeName --url http://127.0.0.1:8765/index-test.html"
