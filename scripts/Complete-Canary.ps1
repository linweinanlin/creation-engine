<#
.SYNOPSIS
Submits measured regression metrics for a skill version in canary.
.EXAMPLE
./scripts/Complete-Canary.ps1 -SkillVersionId "candidate-version-id" -SuccessRate 1 -CriticalFailureRate 0 -CostEstimate 1
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateNotNullOrEmpty()][string]$SkillVersionId,
    [Parameter(Mandatory)][ValidateRange(0.0, 1.0)][double]$SuccessRate,
    [Parameter(Mandatory)][ValidateRange(0.0, 1.0)][double]$CriticalFailureRate,
    [Parameter(Mandatory)][ValidateRange(0.0, [double]::MaxValue)][double]$CostEstimate,
    [ValidateNotNullOrEmpty()][string]$SkillName = "product-image-agent",
    [ValidateNotNullOrEmpty()][string]$BaseUrl = "http://127.0.0.1:8000"
)

$ErrorActionPreference = "Stop"
$encodedSkill = [Uri]::EscapeDataString($SkillName)
$body = @{
    skillVersionId = $SkillVersionId
    metrics = @{
        success_rate = $SuccessRate
        critical_failure_rate = $CriticalFailureRate
        cost_estimate = $CostEstimate
    }
} | ConvertTo-Json -Depth 3 -Compress

Invoke-RestMethod -Uri "$($BaseUrl.TrimEnd('/'))/api/v1/learning/skills/$encodedSkill/canary/complete" `
    -Method Post -ContentType "application/json" -Body $body -TimeoutSec 15
