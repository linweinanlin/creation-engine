[CmdletBinding()]
param([switch]$VerifyInstalled)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$shell = New-Object -ComObject WScript.Shell
$windowsPowerShell = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
$shortcutNames = @{ Start = "造物引擎.lnk"; Stop = "停止造物引擎.lnk" }
$launcherFiles = @("Install-DesktopShortcuts.ps1", "Invoke-DesktopLauncher.ps1")

function Get-InstalledShortcut {
    param([string]$DesktopPath, [string]$Action)

    $path = Join-Path $DesktopPath $shortcutNames[$Action]
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        throw "Missing desktop shortcut: $path"
    }
    return $shell.CreateShortcut($path)
}

function Assert-ShortcutBinding {
    param($Shortcut, [string]$LauncherDirectory, [string]$Action)

    $dispatcher = Join-Path $LauncherDirectory "Invoke-DesktopLauncher.ps1"
    $argument = '-File "' + $dispatcher + '" -Action ' + $Action
    if ($Shortcut.TargetPath -ne $windowsPowerShell -or
            -not $Shortcut.Arguments.EndsWith($argument) -or
            $Shortcut.WorkingDirectory -ne $LauncherDirectory -or
            -not (Test-Path -LiteralPath $dispatcher -PathType Leaf)) {
        throw "The $Action shortcut must use the installed entry point independently of the project directory."
    }
}

if ($VerifyInstalled) {
    $desktop = [Environment]::GetFolderPath("Desktop")
    $launcher = Join-Path ([Environment]::GetFolderPath("LocalApplicationData")) "CreationEngine\DesktopLauncher"
    foreach ($action in @("Start", "Stop")) {
        Assert-ShortcutBinding (Get-InstalledShortcut $desktop $action) $launcher $action
    }
    $registered = (Get-Content -LiteralPath (Join-Path $launcher "project-root.txt") -Encoding UTF8 -Raw).Trim()
    if ($registered -ne $projectRoot) {
        throw "Installed shortcuts are registered to a different project: $registered"
    }
    Write-Output "Installed desktop shortcuts point to this project."
    return
}

$tempParent = (Resolve-Path -LiteralPath ([IO.Path]::GetTempPath())).Path.TrimEnd('\')
$testRoot = Join-Path $tempParent ("creation-engine-shortcuts-" + [Guid]::NewGuid().ToString("N"))
$original = Join-Path $testRoot "Old Project"
$desktop = Join-Path $testRoot "Desktop"
$launcher = Join-Path $testRoot "Local AppData\CreationEngine\DesktopLauncher"
$fixtureScripts = Join-Path $original "scripts"
New-Item -ItemType Directory -Path $fixtureScripts, $desktop | Out-Null

function Invoke-TestShortcut {
    param($Shortcut, [string]$Label)

    $stdout = Join-Path $testRoot "$Label.stdout"
    $stderr = Join-Path $testRoot "$Label.stderr"
    $arguments = $Shortcut.Arguments + ' -NoBrowser -NoDialog -DesktopPath "' + $desktop + '"'
    $process = Start-Process -FilePath $Shortcut.TargetPath -ArgumentList $arguments `
        -WorkingDirectory $Shortcut.WorkingDirectory -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $stdout -RedirectStandardError $stderr -Wait
    return [pscustomobject]@{
        ExitCode = $process.ExitCode
        Output = Get-Content -LiteralPath $stdout -Raw
        Error = Get-Content -LiteralPath $stderr -Raw
    }
}

try {
    foreach ($file in $launcherFiles) {
        $source = Join-Path $PSScriptRoot $file
        Copy-Item -LiteralPath $source -Destination $fixtureScripts
    }
    '{"name":"creation-engine-platform"}' | Set-Content -LiteralPath (Join-Path $original "package.json") -Encoding ASCII
    'param([switch]$NoBrowser) if (!$NoBrowser) { throw "Browser must stay closed in the test" }; [Console]::WriteLine("start:" + (Split-Path -Parent $PSScriptRoot))' |
        Set-Content -LiteralPath (Join-Path $fixtureScripts "Start-CreationEngine.ps1") -Encoding ASCII
    '[Console]::WriteLine("stop:" + (Split-Path -Parent $PSScriptRoot))' |
        Set-Content -LiteralPath (Join-Path $fixtureScripts "Stop-CreationEngine.ps1") -Encoding ASCII
    $installer = Join-Path $fixtureScripts "Install-DesktopShortcuts.ps1"
    & $installer -DesktopPath $desktop -LauncherDirectory $launcher | Out-Null

    $startup = Get-InstalledShortcut $desktop Start
    $shutdown = Get-InstalledShortcut $desktop Stop
    $moved = Join-Path $desktop "造物引擎"
    $resolvedSource = (Resolve-Path -LiteralPath $original).Path
    $resolvedParent = (Resolve-Path -LiteralPath $desktop).Path
    if ($resolvedSource -ne $original -or $resolvedParent -ne $desktop) {
        throw "The fixture move must stay inside the test directory."
    }
    Move-Item -LiteralPath $resolvedSource -Destination $moved
    Assert-ShortcutBinding $startup $launcher Start
    Assert-ShortcutBinding $shutdown $launcher Stop
    $startResult = Invoke-TestShortcut $startup "after-move-start"
    $stopResult = Invoke-TestShortcut $shutdown "after-move-stop"
    if ($startResult.ExitCode -ne 0 -or $startResult.Output.Trim() -ne "start:$moved") {
        throw "The original Start shortcut did not use the moved project: $($startResult.Error)"
    }
    if ($stopResult.ExitCode -ne 0 -or $stopResult.Output.Trim() -ne "stop:$moved") {
        throw "The original Stop shortcut did not use the moved project: $($stopResult.Error)"
    }
    $registered = (Get-Content -LiteralPath (Join-Path $launcher "project-root.txt") -Encoding UTF8 -Raw).Trim()
    if ($registered -ne $moved) {
        throw "The launcher did not remember the recovered project directory."
    }

    # Force the missing-project path without touching any installed shortcut or live process.
    Rename-Item -LiteralPath $moved -NewName "Unavailable Project"
    $missing = Invoke-TestShortcut $startup "missing-project"
    $errorLog = Join-Path $launcher "launcher-error.log"
    if ($missing.ExitCode -eq 0 -or -not (Test-Path -LiteralPath $errorLog -PathType Leaf) -or
            (Get-Content -LiteralPath $errorLog -Encoding UTF8 -Raw) -notmatch "未找到造物引擎项目") {
        throw "The launcher did not report a missing project at its installed location."
    }
    Write-Output "Desktop shortcut relocation and missing-project regression passed."
}
finally {
    $resolved = (Resolve-Path -LiteralPath $testRoot -ErrorAction SilentlyContinue).Path
    if ($resolved -eq $testRoot -and (Split-Path -Parent $resolved) -eq $tempParent) {
        Remove-Item -LiteralPath $resolved -Recurse -Force
    }
}
