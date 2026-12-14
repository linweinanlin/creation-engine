[CmdletBinding()]
param(
    [switch]$Lifecycle,
    [switch]$DependencyFailure,
    [switch]$DesktopEnvironment
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$startScript = Join-Path $PSScriptRoot "Start-CreationEngine.ps1"
$stopScript = Join-Path $PSScriptRoot "Stop-CreationEngine.ps1"
$acceptanceScript = Join-Path $PSScriptRoot "Test-ArkAgentAcceptance.ps1"
$stateFile = Join-Path $projectRoot ".runtime\processes.json"

foreach ($scriptPath in @($startScript, $stopScript, $acceptanceScript)) {
    if (-not (Test-Path -LiteralPath $scriptPath)) {
        throw "Missing launcher script: $scriptPath"
    }

    $tokens = $null
    $parseErrors = $null
    [System.Management.Automation.Language.Parser]::ParseFile(
        $scriptPath,
        [ref]$tokens,
        [ref]$parseErrors
    ) | Out-Null
    if ($parseErrors.Count -gt 0) {
        throw "PowerShell parse errors in $scriptPath`: $($parseErrors -join '; ')"
    }

    $scriptBytes = [IO.File]::ReadAllBytes($scriptPath)
    $hasUtf8Bom = $scriptBytes.Length -ge 3 -and
        $scriptBytes[0] -eq 0xEF -and
        $scriptBytes[1] -eq 0xBB -and
        $scriptBytes[2] -eq 0xBF
    if (-not $hasUtf8Bom) {
        throw "Launcher script must use UTF-8 with BOM for Windows PowerShell 5.1: $scriptPath"
    }
}

$acceptanceGate = Start-Process `
    -FilePath (Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe") `
    -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$acceptanceScript`"") `
    -WindowStyle Hidden `
    -Wait `
    -PassThru
if ($acceptanceGate.ExitCode -eq 0) {
    throw "Paid acceptance script ran without -AllowPaidCall."
}

if ($DependencyFailure) {
    $runtimeDirectory = Split-Path -Parent $stateFile
    $launcherError = Join-Path $runtimeDirectory "launcher-error.log"
    & $stopScript | Out-Null
    New-Item -ItemType Directory -Path $runtimeDirectory -Force | Out-Null
    Remove-Item -LiteralPath $launcherError -Force -ErrorAction SilentlyContinue

    $windowsPowerShell = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
    $previousPath = $env:PATH
    try {
        $env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
        $process = Start-Process `
            -FilePath $windowsPowerShell `
            -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$startScript`"", "-NoBrowser") `
            -Wait `
            -PassThru
    }
    finally {
        $env:PATH = $previousPath
    }

    if ($process.ExitCode -eq 0) {
        throw "Launcher unexpectedly succeeded without Python or pnpm on PATH."
    }
    if (-not (Test-Path -LiteralPath $launcherError)) {
        throw "Launcher did not write launcher-error.log for a missing dependency."
    }
    if ((Get-Content -LiteralPath $launcherError -Raw) -notmatch "Python") {
        throw "Launcher error log does not explain the missing Python dependency."
    }
}

if ($DesktopEnvironment) {
    $previousPath = $env:PATH
    $machinePath = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    try {
        & $stopScript | Out-Null
        $env:PATH = "$machinePath;$userPath"
        $agentSecretSentinel = "launcher-agent-secret-must-not-leak"
        $imageSecretSentinel = "launcher-image-secret-must-not-leak"
        Remove-Item Env:ARK_API_KEY -ErrorAction SilentlyContinue
        $env:ARK_AGENT_API_KEY = $agentSecretSentinel
        $env:ARK_IMAGE_API_KEY = $imageSecretSentinel
        $env:ARK_AGENT_BASE_URL = "https://agent.example/api/plan/v3"
        $env:ARK_IMAGE_BASE_URL = "https://image.example/api/v3"
        $env:ARK_AGENT_MODEL = "launcher-agent-model"
        $env:ARK_IMAGE_MODEL = "launcher-image-model"
        $env:CREATION_ENGINE_TEST_MODE = "1"
        $dataMarker = Join-Path $projectRoot ".data\launcher-persistence.marker"
        New-Item -ItemType Directory -Path (Split-Path -Parent $dataMarker) -Force | Out-Null
        Set-Content -LiteralPath $dataMarker -Value "keep" -Encoding UTF8
        $windowsPowerShell = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
        $launcher = Start-Process `
            -FilePath $windowsPowerShell `
            -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$startScript`"", "-NoBrowser", "-TimeoutSeconds", "45") `
            -WindowStyle Hidden `
            -PassThru

        $ready = $false
        $deadline = [DateTime]::UtcNow.AddSeconds(50)
        while ([DateTime]::UtcNow -lt $deadline) {
            $apiText = & curl.exe --noproxy "*" --fail --silent "http://127.0.0.1:8000/health" 2>$null
            $apiReady = $LASTEXITCODE -eq 0 -and $apiText -match '"status":"ok"'
            $webText = & curl.exe --noproxy "*" --fail --silent "http://127.0.0.1:3000" 2>$null
            $webReady = $LASTEXITCODE -eq 0 -and $webText -match "造物引擎"
            if ($apiReady -and $webReady) {
                $ready = $true
                break
            }
            Start-Sleep -Milliseconds 500
        }
        if (-not $ready) {
            $launcher.Refresh()
            throw "Windows PowerShell launcher did not start both services with the desktop environment PATH (exit: $($launcher.ExitCode))."
        }
        $capability = & curl.exe --noproxy "*" --fail --silent "http://127.0.0.1:8000/api/v1/capabilities/agent" | ConvertFrom-Json
        if (-not $capability.configured -or $capability.agentModel -ne "launcher-agent-model" -or $capability.imageModel -ne "launcher-image-model") {
            throw "Launcher did not pass provider configuration to the backend capability endpoint."
        }
        if (($capability | ConvertTo-Json -Compress) -match [regex]::Escape($agentSecretSentinel) -or
            ($capability | ConvertTo-Json -Compress) -match [regex]::Escape($imageSecretSentinel)) {
            throw "Capability endpoint exposed the provider secret."
        }
        $runtimeText = Get-ChildItem (Join-Path $projectRoot ".runtime") -File -ErrorAction SilentlyContinue | ForEach-Object { Get-Content $_.FullName -Raw -ErrorAction SilentlyContinue }
        if (($runtimeText -join "`n") -match [regex]::Escape($agentSecretSentinel) -or
            ($runtimeText -join "`n") -match [regex]::Escape($imageSecretSentinel)) {
            throw "Provider secret appeared in runtime state or logs."
        }
    }
    finally {
        & $stopScript | Out-Null
        Remove-Item Env:ARK_API_KEY -ErrorAction SilentlyContinue
        Remove-Item Env:ARK_AGENT_API_KEY -ErrorAction SilentlyContinue
        Remove-Item Env:ARK_IMAGE_API_KEY -ErrorAction SilentlyContinue
        Remove-Item Env:ARK_AGENT_BASE_URL -ErrorAction SilentlyContinue
        Remove-Item Env:ARK_IMAGE_BASE_URL -ErrorAction SilentlyContinue
        Remove-Item Env:ARK_AGENT_MODEL -ErrorAction SilentlyContinue
        Remove-Item Env:ARK_IMAGE_MODEL -ErrorAction SilentlyContinue
        Remove-Item Env:CREATION_ENGINE_TEST_MODE -ErrorAction SilentlyContinue
        if ($dataMarker -and -not (Test-Path -LiteralPath $dataMarker)) {
            throw "Normal stop/start removed local data."
        }
        $env:PATH = $previousPath
    }
}

if ($Lifecycle) {
    $runtimeDirectory = Split-Path -Parent $stateFile
    New-Item -ItemType Directory -Path $runtimeDirectory -Force | Out-Null

    [ordered]@{
        projectRoot = $projectRoot
        apiPid = $PID
        apiStartedAtUtcTicks = 1
        webPid = 0
        webStartedAtUtcTicks = 0
    } | ConvertTo-Json | Set-Content -LiteralPath $stateFile -Encoding UTF8
    & $stopScript
    if (-not (Get-Process -Id $PID -ErrorAction SilentlyContinue)) {
        throw "Stop script terminated a process whose start time did not match."
    }

    Set-Content -LiteralPath $stateFile -Value "not-json" -Encoding UTF8
    try {
        & $startScript -NoBrowser -TimeoutSeconds 45

        $apiText = & curl.exe --noproxy "*" --fail --silent "http://127.0.0.1:8000/health"
        if ($LASTEXITCODE -ne 0 -or $apiText -notmatch '"status":"ok"') {
            throw "API health endpoint returned an unexpected payload."
        }

        $webText = & curl.exe --noproxy "*" --fail --silent "http://127.0.0.1:3000"
        if ($LASTEXITCODE -ne 0 -or $webText -notmatch "造物引擎") {
            throw "Web endpoint did not return the expected application page."
        }

        if (-not (Test-Path -LiteralPath $stateFile)) {
            throw "Runtime state file was not created."
        }
        $state = Get-Content -LiteralPath $stateFile -Raw | ConvertFrom-Json
        if ([int]$state.apiPid -le 0 -or [int]$state.webPid -le 0) {
            throw "Runtime state does not contain two positive process IDs."
        }

        $firstApiPid = [int]$state.apiPid
        $firstWebPid = [int]$state.webPid
        & $startScript -NoBrowser -TimeoutSeconds 45
        $secondState = Get-Content -LiteralPath $stateFile -Raw | ConvertFrom-Json
        if ([int]$secondState.apiPid -ne $firstApiPid -or [int]$secondState.webPid -ne $firstWebPid) {
            throw "Repeated start created duplicate service processes."
        }
    }
    finally {
        & $stopScript
    }

    if (Test-Path -LiteralPath $stateFile) {
        throw "Runtime state file still exists after stop."
    }
}

Write-Output "Launcher verification passed."
