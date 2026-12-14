[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("Start", "Stop")]
    [string]$Action,
    [switch]$NoBrowser,
    [switch]$NoDialog,
    [string]$DesktopPath = [Environment]::GetFolderPath("Desktop")
)

$ErrorActionPreference = "Stop"
$binding = Join-Path $PSScriptRoot "project-root.txt"
$errorLog = Join-Path $PSScriptRoot "launcher-error.log"

function Resolve-ProjectRoot {
    $registered = ([string](Get-Content -LiteralPath $binding -Encoding UTF8 -Raw -ErrorAction SilentlyContinue)).Trim()
    $desktopProject = Join-Path $DesktopPath "造物引擎"
    foreach ($candidate in @($registered, $desktopProject)) {
        if (-not $candidate -or -not [IO.Path]::IsPathRooted($candidate)) {
            continue
        }
        $manifest = Join-Path $candidate "package.json"
        if (-not (Test-Path -LiteralPath $manifest -PathType Leaf) -or
                -not (Test-Path -LiteralPath (Join-Path $candidate "scripts\Start-CreationEngine.ps1") -PathType Leaf) -or
                -not (Test-Path -LiteralPath (Join-Path $candidate "scripts\Stop-CreationEngine.ps1") -PathType Leaf)) {
            continue
        }
        try {
            $package = Get-Content -LiteralPath $manifest -Encoding UTF8 -Raw | ConvertFrom-Json
        }
        catch {
            continue
        }
        if ($package.name -eq "creation-engine-platform") {
            $resolved = (Resolve-Path -LiteralPath $candidate).Path
            if ($resolved -ne $registered) {
                Set-Content -LiteralPath $binding -Value $resolved -Encoding UTF8
            }
            return $resolved
        }
    }
    throw "未找到造物引擎项目。请从当前项目目录重新安装桌面快捷方式。"
}

try {
    Remove-Item -LiteralPath $errorLog -Force -ErrorAction SilentlyContinue
    $project = Resolve-ProjectRoot
    if ($Action -eq "Start") {
        & (Join-Path $project "scripts\Start-CreationEngine.ps1") -NoBrowser:$NoBrowser
    }
    else {
        & (Join-Path $project "scripts\Stop-CreationEngine.ps1")
    }
}
catch {
    $failure = $_
    try {
        "$(Get-Date -Format o)`r`n$($failure | Out-String)" |
            Set-Content -LiteralPath $errorLog -Encoding UTF8
    }
    catch {
        # Reporting the startup error does not depend on being able to write the log.
    }
    if (-not $NoDialog) {
        try {
            Add-Type -AssemblyName System.Windows.Forms
            [Windows.Forms.MessageBox]::Show(
                "$($failure.Exception.Message)`r`n`r`n诊断日志位于 $errorLog",
                "造物引擎启动器", "OK", "Error"
            ) | Out-Null
        }
        catch {
            # Still return the startup error if a dialog cannot be shown in this session.
        }
    }
    throw $failure
}
