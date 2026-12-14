[CmdletBinding()]
param(
    [string]$DesktopPath = [Environment]::GetFolderPath("Desktop"),
    [string]$LauncherDirectory = (Join-Path ([Environment]::GetFolderPath("LocalApplicationData")) "CreationEngine\DesktopLauncher")
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$startScript = Join-Path $PSScriptRoot "Start-CreationEngine.ps1"
$stopScript = Join-Path $PSScriptRoot "Stop-CreationEngine.ps1"
$dispatcherSource = Join-Path $PSScriptRoot "Invoke-DesktopLauncher.ps1"
$powerShellPath = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"

if (-not (Test-Path -LiteralPath $startScript -PathType Leaf) -or
        -not (Test-Path -LiteralPath $stopScript -PathType Leaf) -or
        -not (Test-Path -LiteralPath $dispatcherSource -PathType Leaf)) {
    throw "启动或停止脚本不存在，无法创建桌面快捷方式。"
}
if (-not (Test-Path -LiteralPath $DesktopPath)) {
    throw "桌面目录不存在：$DesktopPath"
}

$LauncherDirectory = [IO.Path]::GetFullPath($LauncherDirectory)
New-Item -ItemType Directory -Path $LauncherDirectory -Force | Out-Null
$dispatcher = Join-Path $LauncherDirectory "Invoke-DesktopLauncher.ps1"
Copy-Item -LiteralPath $dispatcherSource -Destination $dispatcher -Force
Set-Content -LiteralPath (Join-Path $LauncherDirectory "project-root.txt") -Value $projectRoot -Encoding UTF8

$shell = New-Object -ComObject WScript.Shell

function Install-Shortcut {
    param(
        [string]$Name,
        [string]$Action,
        [string]$Description
    )

    $shortcutPath = Join-Path $DesktopPath $Name
    $shortcut = $shell.CreateShortcut($shortcutPath)
    $shortcut.TargetPath = $powerShellPath
    $shortcut.Arguments = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$dispatcher`" -Action $Action"
    $shortcut.WorkingDirectory = $LauncherDirectory
    $shortcut.Description = $Description
    $shortcut.IconLocation = "$powerShellPath,0"
    $shortcut.WindowStyle = 7
    $shortcut.Save()
}

Install-Shortcut `
    -Name "造物引擎.lnk" `
    -Action "Start" `
    -Description "启动造物引擎并打开浏览器"

Install-Shortcut `
    -Name "停止造物引擎.lnk" `
    -Action "Stop" `
    -Description "停止造物引擎后台服务"

Write-Output "桌面快捷方式已创建：造物引擎、停止造物引擎。"
