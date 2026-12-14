[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$stateFile = Join-Path $projectRoot ".runtime\processes.json"

if (-not (Test-Path -LiteralPath $stateFile)) {
    Write-Output "造物引擎未在运行。"
    exit 0
}

try {
    $state = Get-Content -LiteralPath $stateFile -Raw | ConvertFrom-Json
}
catch {
    Remove-Item -LiteralPath $stateFile -Force -ErrorAction SilentlyContinue
    Write-Output "已清理损坏的运行状态；未终止任何进程。"
    exit 0
}

function Stop-TrackedProcess {
    param(
        [object]$ProcessId,
        [object]$StartedAtUtcTicks
    )

    $numericId = 0
    if (-not [int]::TryParse([string]$ProcessId, [ref]$numericId) -or $numericId -le 0) {
        return
    }
    $expectedStartTicks = 0L
    if (-not [long]::TryParse([string]$StartedAtUtcTicks, [ref]$expectedStartTicks) -or $expectedStartTicks -le 0) {
        return
    }

    $process = Get-Process -Id $numericId -ErrorAction SilentlyContinue
    if (-not $process) {
        return
    }

    try {
        $actualStartTicks = $process.StartTime.ToUniversalTime().Ticks
    }
    catch {
        return
    }
    if ($actualStartTicks -ne $expectedStartTicks) {
        return
    }

    Start-Process `
        -FilePath "$env:SystemRoot\System32\taskkill.exe" `
        -ArgumentList @("/PID", [string]$numericId, "/T", "/F") `
        -WindowStyle Hidden `
        -Wait | Out-Null
}

try {
    if ([string]$state.projectRoot -ne $projectRoot) {
        throw "运行状态属于其他项目目录，已拒绝终止进程。"
    }
    Stop-TrackedProcess -ProcessId $state.webPid -StartedAtUtcTicks $state.webStartedAtUtcTicks
    Stop-TrackedProcess -ProcessId $state.apiPid -StartedAtUtcTicks $state.apiStartedAtUtcTicks
}
finally {
    Remove-Item -LiteralPath $stateFile -Force -ErrorAction SilentlyContinue
}

Write-Output "造物引擎已停止。"
