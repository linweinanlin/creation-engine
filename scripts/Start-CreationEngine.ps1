[CmdletBinding()]
param(
    [switch]$NoBrowser,
    [ValidateRange(5, 300)]
    [int]$TimeoutSeconds = 45
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$runtimeDirectory = Join-Path $projectRoot ".runtime"
$stateFile = Join-Path $runtimeDirectory "processes.json"
$launcherError = Join-Path $runtimeDirectory "launcher-error.log"
$stopScript = Join-Path $PSScriptRoot "Stop-CreationEngine.ps1"
$apiUrl = "http://127.0.0.1:8000/health"
$webUrl = "http://127.0.0.1:3000"
$browserUrl = "http://localhost:3000"

trap {
    New-Item -ItemType Directory -Path $runtimeDirectory -Force -ErrorAction SilentlyContinue | Out-Null
    try {
        $errorRecord = $_ | Out-String
        "$(Get-Date -Format o)`r`n$errorRecord" |
            Set-Content -LiteralPath $launcherError -Encoding UTF8
    }
    catch {
        # Preserve the original startup error even if the diagnostic log cannot be written.
    }
    break
}

function Invoke-LocalHttpGet {
    param([string]$Uri)

    $request = [Net.HttpWebRequest]::Create($Uri)
    $request.Method = "GET"
    $request.Proxy = $null
    $request.Timeout = 2000
    $request.ReadWriteTimeout = 2000
    $response = $null
    $reader = $null
    try {
        $response = $request.GetResponse()
        $reader = [IO.StreamReader]::new($response.GetResponseStream())
        return [pscustomobject]@{
            StatusCode = [int]$response.StatusCode
            Content = $reader.ReadToEnd()
        }
    }
    finally {
        if ($reader) {
            $reader.Dispose()
        }
        if ($response) {
            $response.Dispose()
        }
    }
}

function Test-ApiReady {
    try {
        $response = Invoke-LocalHttpGet -Uri $apiUrl
        $payload = $response.Content | ConvertFrom-Json
        return $response.StatusCode -eq 200 -and $payload.status -eq "ok"
    }
    catch {
        return $false
    }
}

function Test-WebReady {
    try {
        $response = Invoke-LocalHttpGet -Uri $webUrl
        return $response.StatusCode -eq 200 -and $response.Content -match "造物引擎"
    }
    catch {
        return $false
    }
}

function Open-CreationEngine {
    if (-not $NoBrowser) {
        Start-Process $browserUrl
    }
}

New-Item -ItemType Directory -Path $runtimeDirectory -Force | Out-Null
Remove-Item -LiteralPath $launcherError -Force -ErrorAction SilentlyContinue

$apiReady = Test-ApiReady
$webReady = Test-WebReady
if ($apiReady -and $webReady) {
    Open-CreationEngine
    Write-Output "造物引擎已在运行。"
    exit 0
}

if ($apiReady -or $webReady) {
    throw "端口 8000 或 3000 已被部分占用。请先双击'停止造物引擎'，再重新启动。"
}

if (Test-Path -LiteralPath $stateFile) {
    & $stopScript
}

$pythonCommand = Get-Command python -ErrorAction SilentlyContinue
$nodeCommand = Get-Command node.exe -ErrorAction SilentlyContinue
$webDirectory = Join-Path $projectRoot "apps\web"
$nextCli = Join-Path $webDirectory "node_modules\next\dist\bin\next"
if (-not $pythonCommand) {
    throw "未找到 Python。请安装 Python 3.9 或更高版本。"
}
if (-not $nodeCommand) {
    throw "未找到 Node.js。请安装 Node.js 24 或更高版本。"
}
if (-not (Test-Path -LiteralPath $nextCli)) {
    throw "未找到前端依赖。请先在项目目录运行 pnpm install。"
}

$apiOutput = Join-Path $runtimeDirectory "api.log"
$apiError = Join-Path $runtimeDirectory "api-error.log"
$webOutput = Join-Path $runtimeDirectory "web.log"
$webError = Join-Path $runtimeDirectory "web-error.log"

$apiProcess = $null
$webProcess = $null
try {
    $previousTestMode = $env:CREATION_ENGINE_TEST_MODE
    Remove-Item Env:CREATION_ENGINE_TEST_MODE -ErrorAction SilentlyContinue
    try {
        $apiProcess = Start-Process `
            -FilePath $pythonCommand.Source `
            -ArgumentList @("-m", "uvicorn", "app.main:app", "--app-dir", "services/api", "--host", "127.0.0.1", "--port", "8000") `
            -WorkingDirectory $projectRoot `
            -WindowStyle Hidden `
            -RedirectStandardOutput $apiOutput `
            -RedirectStandardError $apiError `
            -PassThru
    }
    finally {
        $env:CREATION_ENGINE_TEST_MODE = $previousTestMode
    }

    $previousApiBaseUrl = $env:API_BASE_URL
    $providerEnvironment = @{
        ARK_API_KEY = $env:ARK_API_KEY
        ARK_AGENT_API_KEY = $env:ARK_AGENT_API_KEY
        ARK_IMAGE_API_KEY = $env:ARK_IMAGE_API_KEY
        ARK_AGENT_BASE_URL = $env:ARK_AGENT_BASE_URL
        ARK_IMAGE_BASE_URL = $env:ARK_IMAGE_BASE_URL
        ARK_AGENT_MODEL = $env:ARK_AGENT_MODEL
        ARK_IMAGE_MODEL = $env:ARK_IMAGE_MODEL
        DESIGNKIT_OPENCLAW_AK = $env:DESIGNKIT_OPENCLAW_AK
        CREATION_ENGINE_DATA_DIR = $env:CREATION_ENGINE_DATA_DIR
        CREATION_ENGINE_DATABASE_PATH = $env:CREATION_ENGINE_DATABASE_PATH
        CREATION_ENGINE_TEST_MODE = $env:CREATION_ENGINE_TEST_MODE
    }
    $env:API_BASE_URL = "http://127.0.0.1:8000"
    foreach ($name in $providerEnvironment.Keys) {
        Remove-Item "Env:$name" -ErrorAction SilentlyContinue
    }
    try {
        $webProcess = Start-Process `
            -FilePath $nodeCommand.Source `
            -ArgumentList @("`"$nextCli`"", "dev") `
            -WorkingDirectory $webDirectory `
            -WindowStyle Hidden `
            -RedirectStandardOutput $webOutput `
            -RedirectStandardError $webError `
            -PassThru
    }
    finally {
        $env:API_BASE_URL = $previousApiBaseUrl
        foreach ($name in $providerEnvironment.Keys) {
            Set-Item "Env:$name" -Value $providerEnvironment[$name] -ErrorAction SilentlyContinue
        }
    }

    $state = [ordered]@{
        projectRoot = $projectRoot
        apiPid = $apiProcess.Id
        apiStartedAtUtcTicks = $apiProcess.StartTime.ToUniversalTime().Ticks
        webPid = $webProcess.Id
        webStartedAtUtcTicks = $webProcess.StartTime.ToUniversalTime().Ticks
    }
    $state | ConvertTo-Json | Set-Content -LiteralPath $stateFile -Encoding UTF8

    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
    while ([DateTime]::UtcNow -lt $deadline) {
        if ((Test-ApiReady) -and (Test-WebReady)) {
            Open-CreationEngine
            Write-Output "造物引擎已启动：http://localhost:3000"
            exit 0
        }
        Start-Sleep -Milliseconds 500
    }

    throw "启动超时。请查看 $runtimeDirectory 中的日志。"
}
catch {
    if (Test-Path -LiteralPath $stateFile) {
        & $stopScript
    }
    throw
}
