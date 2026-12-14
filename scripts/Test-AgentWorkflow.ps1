[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$projectRoot = Split-Path -Parent $PSScriptRoot
$samplePath = Join-Path $projectRoot "apps\web\public\samples\lingerie.png"
$port = 8011
$baseUrl = "http://127.0.0.1:$port"
$workflowRoot = Join-Path ([System.IO.Path]::GetTempPath()) "creation-engine-workflow-$([guid]::NewGuid().ToString('N'))"
$databasePath = Join-Path $workflowRoot "workflow.sqlite3"
$apiLog = Join-Path $workflowRoot "api.log"
$apiError = Join-Path $workflowRoot "api-error.log"
$process = $null

if (-not (Test-Path -LiteralPath $samplePath)) {
    throw "Missing workflow sample: $samplePath"
}
New-Item -ItemType Directory -Path $workflowRoot -Force | Out-Null

function Start-TestApi {
    $previous = @{
        CREATION_ENGINE_TEST_MODE = $env:CREATION_ENGINE_TEST_MODE
        CREATION_ENGINE_DATA_DIR = $env:CREATION_ENGINE_DATA_DIR
        CREATION_ENGINE_DATABASE_PATH = $env:CREATION_ENGINE_DATABASE_PATH
        ARK_API_KEY = $env:ARK_API_KEY
    }
    $previousProxy = @{}
    foreach ($name in @("http_proxy", "https_proxy")) {
        $value = [System.Environment]::GetEnvironmentVariable($name)
        if ($null -ne $value) {
            $previousProxy[$name] = $value
            [System.Environment]::SetEnvironmentVariable($name, $null)
        }
    }
    $env:CREATION_ENGINE_TEST_MODE = "1"
    $env:CREATION_ENGINE_DATA_DIR = $workflowRoot
    $env:CREATION_ENGINE_DATABASE_PATH = $databasePath
    $env:ARK_API_KEY = "local-test-only"
    try {
        $script:process = Start-Process -FilePath (Get-Command python).Source `
            -ArgumentList @("-m", "uvicorn", "app.main:app", "--app-dir", "services/api", "--host", "127.0.0.1", "--port", [string]$port) `
            -WorkingDirectory $projectRoot -WindowStyle Hidden `
            -RedirectStandardOutput $apiLog -RedirectStandardError $apiError -PassThru
    }
    finally {
        foreach ($name in $previous.Keys) { Set-Item "Env:$name" -Value $previous[$name] -ErrorAction SilentlyContinue }
        foreach ($name in $previousProxy.Keys) { [System.Environment]::SetEnvironmentVariable($name, $previousProxy[$name]) }
    }
    $deadline = [DateTime]::UtcNow.AddSeconds(30)
    while ([DateTime]::UtcNow -lt $deadline) {
        try {
            $health = Invoke-RestMethod "$baseUrl/health" -TimeoutSec 2
            if ($health.status -eq "ok") { return }
        } catch {}
        Start-Sleep -Milliseconds 250
    }
    throw "Fake API did not become ready."
}

function Stop-TestApi {
    if ($script:process -and -not $script:process.HasExited) {
        Start-Process -FilePath "$env:SystemRoot\System32\taskkill.exe" -ArgumentList @("/PID", [string]$script:process.Id, "/T", "/F") -WindowStyle Hidden -Wait | Out-Null
    }
    $script:process = $null
}

function Wait-Generation([string]$Id) {
    $deadline = [DateTime]::UtcNow.AddSeconds(30)
    while ([DateTime]::UtcNow -lt $deadline) {
        $item = Invoke-RestMethod "$baseUrl/api/v1/generations/$Id"
        if ($item.status -in @("COMPLETED", "FAILED")) { return $item }
        Start-Sleep -Milliseconds 200
    }
    throw "Generation $Id timed out."
}

try {
    Start-TestApi
    $session = Invoke-RestMethod "$baseUrl/api/v1/agent/sessions" -Method Post -ContentType "application/json" -Body '{"title":"免费端到端回归"}'
    $firstJson = & curl.exe --noproxy "*" --fail --silent -X POST `
        -F "content=生成一张 3:4 商品场景图" `
        -F "clientRequestId=workflow-first" `
        -F "file=@$samplePath;type=image/png" `
        "$baseUrl/api/v1/agent/sessions/$($session.id)/messages"
    if ($LASTEXITCODE -ne 0) { throw "First workflow message failed." }
    $first = $firstJson | ConvertFrom-Json
    $firstResult = Wait-Generation $first.generation.id
    if ($firstResult.status -ne "COMPLETED") { throw "First fake generation failed." }
    if ($firstResult.qualitySource -ne "MODEL" -or $firstResult.qualityStatus -ne "PASSED" -or !$firstResult.deliverable) {
        throw "The quality gate did not authorize the model-reviewed result."
    }
    $download = & curl.exe --noproxy "*" --silent --output NUL --write-out "%{http_code}" `
        "$baseUrl/media/$($firstResult.outputAsset.opaqueName)?download=1"
    if ($LASTEXITCODE -ne 0 -or $download -ne "200") {
        throw "The model-reviewed result did not pass the formal media download route."
    }
    if ($firstResult.rootSourceAssetId -ne $firstResult.sourceAssetId -or -not $firstResult.requestBrief) {
        throw "First generation did not persist its root product reference and request brief."
    }
    if (@($firstResult.qualityReviews).Count -ne 1 `
            -or @($firstResult.qualityReview.requirementChecks).Count -ne @($firstResult.requestBrief.requiredChanges).Count `
            -or @($firstResult.qualityReview.preservationChecks).Count -ne 4) {
        throw "First generation did not expose complete itemized quality evidence."
    }
    $editText = "继续修改这张图：背景改为柔和冷色"
    $secondJson = & curl.exe --noproxy "*" --fail --silent -X POST `
        -F "content=$editText" `
        -F "generationAction=edit" `
        -F "targetGenerationId=$($first.generation.id)" `
        -F "clientRequestId=workflow-second" `
        "$baseUrl/api/v1/agent/sessions/$($session.id)/messages"
    if ($LASTEXITCODE -ne 0) { throw "Second workflow message failed." }
    $second = $secondJson | ConvertFrom-Json
    if ($second.userMessage.content -ne $editText) {
        throw "The selected generation ID leaked into the displayed edit request."
    }
    $secondResult = Wait-Generation $second.generation.id
    if ($secondResult.status -ne "COMPLETED" -or $secondResult.parentGenerationId -ne $first.generation.id) {
        throw "Second fake generation did not preserve version linkage."
    }
    if ($secondResult.rootSourceAssetId -ne $firstResult.rootSourceAssetId `
            -or -not $secondResult.requestBrief `
            -or @($secondResult.qualityReview.requirementChecks).Count -ne @($secondResult.requestBrief.requiredChanges).Count) {
        throw "Edited generation did not preserve the immutable root or itemized quality contract."
    }
    Stop-TestApi
    Start-TestApi
    $restored = Invoke-RestMethod "$baseUrl/api/v1/agent/sessions/$($session.id)"
    if ($restored.messages.Count -lt 4 -or $restored.generations.Count -ne 2) {
        throw "Conversation or generation history did not survive restart."
    }
    if (@($restored.generations | Where-Object { -not $_.outputAsset }).Count -ne 0) {
        throw "Restored workflow is missing generated assets."
    }
    if (@($restored.generations | Where-Object { -not $_.deliverable }).Count -ne 0) {
        throw "Restored workflow lost the model quality delivery decision."
    }
    Write-Output "Fake Agent workflow passed: delivery gate, dual references, itemized quality evidence, linked edit, restart persistence; no Ark request."
}
finally {
    Stop-TestApi
}
