[CmdletBinding()]
param(
    [switch]$AllowPaidCall
)

$ErrorActionPreference = "Stop"
$costDisclosure = "MAX_PAID_CALLS:image2,review2 | 最坏情况：1 次 Agent 规划、最多 2 次 Seedream 生图、最多 2 次质量复核。"
if (-not $AllowPaidCall) {
    throw "拒绝执行：$costDisclosure 请确认接受该费用后显式使用 -AllowPaidCall。"
}
Write-Warning $costDisclosure

$projectRoot = Split-Path -Parent $PSScriptRoot
if ([string]::IsNullOrWhiteSpace($env:ARK_AGENT_API_KEY)) {
    throw "未配置用户环境变量 ARK_AGENT_API_KEY。"
}
if ([string]::IsNullOrWhiteSpace($env:ARK_IMAGE_API_KEY)) {
    throw "未配置用户环境变量 ARK_IMAGE_API_KEY。"
}
if ([string]::IsNullOrWhiteSpace($env:ARK_AGENT_MODEL) -or [string]::IsNullOrWhiteSpace($env:ARK_IMAGE_MODEL)) {
    throw "请先配置 ARK_AGENT_MODEL 和 ARK_IMAGE_MODEL。"
}

$previousPythonPath = $env:PYTHONPATH
$env:PYTHONPATH = Join-Path $projectRoot "services\api"
try {
    python -m app.acceptance --allow-paid-call --project-root $projectRoot
    if ($LASTEXITCODE -ne 0) {
        throw "真实方舟验收失败；脚本不会自动重试付费调用。"
    }
}
finally {
    $env:PYTHONPATH = $previousPythonPath
}
