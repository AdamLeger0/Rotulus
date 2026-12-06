[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA "Rotulus"),
    [string]$ModDir = "",
    [string]$Ref = "main",
    [switch]$NoPath,
    [switch]$NoShortcuts,
    [switch]$DesktopShortcut,
    [switch]$ForceConfig,
    [switch]$AutoStart,
    [switch]$NonInteractive
)

$ErrorActionPreference = "Stop"
$isRemoteIex = [string]::IsNullOrWhiteSpace($PSCommandPath)

function Test-UnsafeInstallDir {
    param([string]$TargetDir)

    $full = [System.IO.Path]::GetFullPath($TargetDir)
    $lower = $full.ToLowerInvariant()
    if ($lower -match '(^|[\\/])game-files([\\/]|$)') {
        return "Refusing to install inside protected game-files directory: $full"
    }

    $protectedFiles = @("Exanima.exe", "winmm.dll", "exanima_coop.dll", "coop_launcher.dll")
    foreach ($name in $protectedFiles) {
        if (Test-Path -LiteralPath (Join-Path $full $name)) {
            return "Refusing to install into game or co-op mod directory containing $name`: $full"
        }
    }
    return $null
}

function Probe-PythonCandidate {
    param(
        [string]$Executable,
        [string[]]$PrefixArgs = @()
    )

    $probeCode = "import sys; print('{}.{}.{}|{}'.format(sys.version_info[0], sys.version_info[1], sys.version_info[2], sys.executable))"
    $oldEap = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        $output = & $Executable @PrefixArgs -c $probeCode 2>$null
        $exitCode = $LASTEXITCODE
    }
    catch {
        return $null
    }
    finally {
        $ErrorActionPreference = $oldEap
    }

    if ($exitCode -ne 0 -or -not $output) {
        return $null
    }

    $line = ($output | Select-Object -Last 1).ToString().Trim()
    if ($line -notmatch '^(\d+)\.(\d+)\.(\d+)\|(.+)$') {
        return $null
    }

    $major = [int]$Matches[1]
    $minor = [int]$Matches[2]
    $versionText = "$major.$minor.$($Matches[3])"
    $resolvedExe = $Matches[4].Trim()

    if ($resolvedExe -like "*WindowsApps*") {
        return $null
    }
    if (($major -lt 3) -or ($major -eq 3 -and $minor -lt 11)) {
        return $null
    }
    if (-not (Test-Path -LiteralPath $resolvedExe)) {
        return $null
    }

    return [PSCustomObject]@{
        Executable = $resolvedExe
        Version    = $versionText
    }
}

function Find-Python311Plus {
    $candidates = New-Object System.Collections.Generic.List[object]

    $pyCmd = Get-Command "py" -ErrorAction SilentlyContinue
    if ($pyCmd -and ($pyCmd.Source -notlike "*WindowsApps*")) {
        $candidates.Add(@{ Exe = $pyCmd.Source; Args = @("-3") })
    }

    foreach ($cmdName in @("python", "python3")) {
        $cmd = Get-Command $cmdName -ErrorAction SilentlyContinue
        if ($cmd -and ($cmd.Source -notlike "*WindowsApps*")) {
            $candidates.Add(@{ Exe = $cmd.Source; Args = @() })
        }
    }

    $globRoots = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python3*\python.exe"),
        (Join-Path $env:ProgramFiles "Python3*\python.exe")
    )
    foreach ($pattern in $globRoots) {
        $pyFiles = Get-ChildItem -Path $pattern -ErrorAction SilentlyContinue | Sort-Object FullName -Descending
        foreach ($item in $pyFiles) {
            $candidates.Add(@{ Exe = $item.FullName; Args = @() })
        }
    }

    foreach ($cand in $candidates) {
        $found = Probe-PythonCandidate -Executable $cand.Exe -PrefixArgs $cand.Args
        if ($null -ne $found) {
            return $found
        }
    }
    return $null
}

function Copy-DirectoryFiltered {
    param(
        [string]$SourceDir,
        [string]$DestDir
    )

    New-Item -ItemType Directory -Path $DestDir -Force | Out-Null
    $items = Get-ChildItem -LiteralPath $SourceDir -Force
    foreach ($item in $items) {
        if ($item.PSIsContainer) {
            if ($item.Name -eq "__pycache__") {
                continue
            }
            Copy-DirectoryFiltered -SourceDir $item.FullName -DestDir (Join-Path $DestDir $item.Name)
        }
        else {
            if ($item.Extension -eq ".pyc") {
                continue
            }
            Copy-Item -LiteralPath $item.FullName -Destination (Join-Path $DestDir $item.Name) -Force
        }
    }
}

function Add-UserPathEntry {
    param([string]$Entry)

    $normalizedTarget = $Entry.TrimEnd('\')
    $currentUserPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $parts = @()
    if (-not [string]::IsNullOrWhiteSpace($currentUserPath)) {
        $parts = $currentUserPath -split ';' | Where-Object { -not [string]::IsNullOrWhiteSpace($_) }
    }

    $exists = $false
    foreach ($p in $parts) {
        if ($p.Trim().TrimEnd('\').ToLowerInvariant() -eq $normalizedTarget.ToLowerInvariant()) {
            $exists = $true
            break
        }
    }

    if (-not $exists) {
        $newUserPath = if ($parts.Count -gt 0) { ($parts + $Entry) -join ';' } else { $Entry }
        [Environment]::SetEnvironmentVariable("Path", $newUserPath, "User")
    }

    $sessionParts = ($env:Path -split ';') | Where-Object { -not [string]::IsNullOrWhiteSpace($_) }
    $inSession = $false
    foreach ($p in $sessionParts) {
        if ($p.Trim().TrimEnd('\').ToLowerInvariant() -eq $normalizedTarget.ToLowerInvariant()) {
            $inSession = $true
            break
        }
    }
    if (-not $inSession) {
        $env:Path = "$env:Path;$Entry"
    }
}

function New-WindowsShortcut {
    param(
        [object]$Shell,
        [string]$ShortcutPath,
        [string]$TargetPath,
        [string]$Arguments = "",
        [string]$WorkingDirectory = "",
        [string]$Description = "",
        [int]$WindowStyle = 1,
        [string]$IconLocation = ""
    )

    $shortcut = $Shell.CreateShortcut($ShortcutPath)
    $shortcut.TargetPath = $TargetPath
    if (-not [string]::IsNullOrWhiteSpace($Arguments)) {
        $shortcut.Arguments = $Arguments
    }
    if (-not [string]::IsNullOrWhiteSpace($WorkingDirectory)) {
        $shortcut.WorkingDirectory = $WorkingDirectory
    }
    if (-not [string]::IsNullOrWhiteSpace($Description)) {
        $shortcut.Description = $Description
    }
    if (-not [string]::IsNullOrWhiteSpace($IconLocation)) {
        $shortcut.IconLocation = $IconLocation
    }
    $shortcut.WindowStyle = $WindowStyle
    $shortcut.Save()
}

$tempRoot = $null
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

    $InstallDir = [System.IO.Path]::GetFullPath($InstallDir)
    if (-not [string]::IsNullOrWhiteSpace($ModDir)) {
        $ModDir = [System.IO.Path]::GetFullPath($ModDir).TrimEnd('\')
    }
    $unsafeMsg = Test-UnsafeInstallDir -TargetDir $InstallDir
    if ($unsafeMsg) {
        throw $unsafeMsg
    }

    Write-Host "=== Rotulus Installer ===" -ForegroundColor Cyan

    # 1. Locate Python 3.11+
    $pythonInfo = Find-Python311Plus
    if ($null -eq $pythonInfo) {
        $wingetCmd = Get-Command "winget" -ErrorAction SilentlyContinue
        if ((-not $NonInteractive) -and ($null -ne $wingetCmd)) {
            $reply = Read-Host "Python 3.11+ is required. Install Python 3.12 automatically via winget? [Y/n]"
            if ([string]::IsNullOrWhiteSpace($reply) -or $reply.Trim().ToLowerInvariant() -in @("y", "yes")) {
                Write-Host "Installing Python 3.12 via winget..." -ForegroundColor Yellow
                & $wingetCmd.Source install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
                if ($LASTEXITCODE -ne 0) {
                    throw "winget failed to install Python 3.12 (exit code $LASTEXITCODE). Install Python 3.11+ from https://www.python.org/downloads/windows/ and check 'Add python.exe to PATH', then re-run this installer."
                }
                $pythonInfo = Find-Python311Plus
            }
        }
    }

    if ($null -eq $pythonInfo) {
        throw "Python 3.11 or newer was not found. Install it from https://www.python.org/downloads/windows/ (check 'Add python.exe to PATH'), then re-run this installer."
    }

    Write-Host "Using Python $($pythonInfo.Version): $($pythonInfo.Executable)" -ForegroundColor Green

    # 2. Acquire Rotulus source (local repo or GitHub archive)
    $sourceRoot = $null
    if (-not [string]::IsNullOrWhiteSpace($PSScriptRoot)) {
        $localPyproject = Join-Path $PSScriptRoot "pyproject.toml"
        $localMain = Join-Path $PSScriptRoot "rotulus\__main__.py"
        if ((Test-Path -LiteralPath $localPyproject) -and (Test-Path -LiteralPath $localMain)) {
            $sourceRoot = $PSScriptRoot
            Write-Host "Installing from local repository: $sourceRoot"
        }
    }

    if ($null -eq $sourceRoot) {
        $tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("rotulus_install_" + [Guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Path $tempRoot -Force | Out-Null
        $zipPath = Join-Path $tempRoot "rotulus.zip"
        $extractDir = Join-Path $tempRoot "src"

        $branchUrl = "https://github.com/AdamLeger0/Rotulus/archive/refs/heads/$Ref.zip"
        $tagUrl = "https://github.com/AdamLeger0/Rotulus/archive/refs/tags/$Ref.zip"
        Write-Host "Downloading Rotulus ($Ref) from GitHub..."
        try {
            Invoke-WebRequest -Uri $branchUrl -OutFile $zipPath -UseBasicParsing
        }
        catch {
            Write-Host "Branch archive unavailable, trying tag '$Ref'..." -ForegroundColor Yellow
            Invoke-WebRequest -Uri $tagUrl -OutFile $zipPath -UseBasicParsing
        }

        Expand-Archive -LiteralPath $zipPath -DestinationPath $extractDir -Force
        $entryFile = Get-ChildItem -LiteralPath $extractDir -Recurse -Filter "__main__.py" |
            Where-Object { $_.FullName -like "*\rotulus\__main__.py" } |
            Select-Object -First 1
        if ($null -eq $entryFile) {
            throw "Downloaded archive did not contain rotulus\__main__.py."
        }
        $sourceRoot = Split-Path -Parent (Split-Path -Parent $entryFile.FullName)
    }

    # 3. Copy files into $InstallDir
    $appDir = Join-Path $InstallDir "app"
    $binDir = Join-Path $InstallDir "bin"
    New-Item -ItemType Directory -Path $appDir -Force | Out-Null
    New-Item -ItemType Directory -Path $binDir -Force | Out-Null

    $destPackage = Join-Path $appDir "rotulus"
    if (Test-Path -LiteralPath $destPackage) {
        Remove-Item -LiteralPath $destPackage -Recurse -Force
    }
    Copy-DirectoryFiltered -SourceDir (Join-Path $sourceRoot "rotulus") -DestDir $destPackage

    foreach ($dirName in @("config", "docs")) {
        $srcSub = Join-Path $sourceRoot $dirName
        if (Test-Path -LiteralPath $srcSub) {
            $dstSub = Join-Path $appDir $dirName
            if (Test-Path -LiteralPath $dstSub) {
                Remove-Item -LiteralPath $dstSub -Recurse -Force
            }
            Copy-DirectoryFiltered -SourceDir $srcSub -DestDir $dstSub
        }
    }

    foreach ($fileName in @("README.md", "pyproject.toml", "uninstall.ps1")) {
        $srcFile = Join-Path $sourceRoot $fileName
        if (Test-Path -LiteralPath $srcFile) {
            Copy-Item -LiteralPath $srcFile -Destination (Join-Path $appDir $fileName) -Force
        }
    }

    $srcUninstaller = Join-Path $sourceRoot "uninstall.ps1"
    if (Test-Path -LiteralPath $srcUninstaller) {
        Copy-Item -LiteralPath $srcUninstaller -Destination (Join-Path $InstallDir "uninstall.ps1") -Force
    }

    # Record installed version metadata for the in-app auto-updater
    $installedVersion = "0.3.0"
    $initPyPath = Join-Path $appDir "rotulus\__init__.py"
    if (Test-Path -LiteralPath $initPyPath) {
        $initText = Get-Content -LiteralPath $initPyPath -Raw
        if ($initText -match '__version__\s*=\s*"([^"]+)"') {
            $installedVersion = $Matches[1]
        }
    }
    $installedCommit = ""
    if (Test-Path -LiteralPath (Join-Path $sourceRoot ".git")) {
        $gitCmd = Get-Command "git" -ErrorAction SilentlyContinue
        if ($null -ne $gitCmd) {
            try {
                $shaOut = & $gitCmd.Source -C $sourceRoot rev-parse --short=12 HEAD 2>$null
                if ($LASTEXITCODE -eq 0 -and $shaOut) {
                    $installedCommit = ($shaOut | Select-Object -Last 1).ToString().Trim()
                }
            }
            catch { }
        }
    }
    if ([string]::IsNullOrWhiteSpace($installedCommit)) {
        try {
            $commitResp = Invoke-RestMethod -Uri "https://api.github.com/repos/AdamLeger0/Rotulus/commits/$Ref" -Headers @{ "User-Agent" = "Rotulus-Installer" } -TimeoutSec 4
            if ($commitResp -and $commitResp.sha) {
                $installedCommit = $commitResp.sha.Substring(0, [Math]::Min(12, $commitResp.sha.Length))
            }
        }
        catch { }
    }
    $metaJson = @{
        version    = $installedVersion
        commit     = $installedCommit
        source     = "branch"
        updated_at = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    } | ConvertTo-Json
    [System.IO.File]::WriteAllText((Join-Path $appDir ".rotulus_version.json"), $metaJson, (New-Object System.Text.UTF8Encoding($false)))

    # 4. Write CLI wrapper & helper batch launchers
    $cliPyPath = Join-Path $binDir "rotulus_cli.py"
    $cliPyContent = @'
from __future__ import annotations

import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from rotulus.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main())
'@
    [System.IO.File]::WriteAllText($cliPyPath, $cliPyContent, (New-Object System.Text.UTF8Encoding($false)))

    $rotulusCmdPath = Join-Path $binDir "rotulus.cmd"
    $rotulusCmdContent = "@echo off`r`nsetlocal`r`n`"$($pythonInfo.Executable)`" `"%~dp0rotulus_cli.py`" %*`r`nexit /b %ERRORLEVEL%`r`n"
    Set-Content -LiteralPath $rotulusCmdPath -Value $rotulusCmdContent -Encoding ASCII

    $pyDir = Split-Path -Parent $pythonInfo.Executable
    $pywCandidate = Join-Path $pyDir "pythonw.exe"
    $pywExe = if (Test-Path -LiteralPath $pywCandidate) { $pywCandidate } else { $pythonInfo.Executable }

    $hubCmdPath = Join-Path $binDir "rotulus-hub.cmd"
    $hubCmdContent = "@echo off`r`nsetlocal`r`nstart `"`" `"$pywExe`" `"%~dp0rotulus_cli.py`" gui %*`r`n"
    Set-Content -LiteralPath $hubCmdPath -Value $hubCmdContent -Encoding ASCII

    $startCmdPath = Join-Path $binDir "rotulus-start.cmd"
    $startCmdContent = "@echo off`r`nsetlocal`r`ntitle Rotulus - Exanima Controller Sidecar`r`necho Starting Rotulus controller sidecar... Press Ctrl+C to stop.`r`ncall `"%~dp0rotulus.cmd`" run`r`nif errorlevel 1 pause`r`n"
    Set-Content -LiteralPath $startCmdPath -Value $startCmdContent -Encoding ASCII

    $diagCmdPath = Join-Path $binDir "rotulus-diagnose.cmd"
    $diagArgs = if (-not [string]::IsNullOrWhiteSpace($ModDir)) { "diagnose --mod-dir `"$ModDir`"" } else { "diagnose" }
    $diagCmdContent = "@echo off`r`nsetlocal`r`ncall `"%~dp0rotulus.cmd`" $diagArgs`r`npause`r`n"
    Set-Content -LiteralPath $diagCmdPath -Value $diagCmdContent -Encoding ASCII

    $launchCoopCmdPath = $null
    if (-not [string]::IsNullOrWhiteSpace($ModDir)) {
        $launchCoopCmdPath = Join-Path $binDir "rotulus-launch-coop.cmd"
        $launchCoopCmdContent = "@echo off`r`nsetlocal`r`ntitle Rotulus + Exanima Co-op`r`ncall `"%~dp0rotulus.cmd`" launch-coop --mod-dir `"$ModDir`" --start-sidecar --exit-when-done`r`nif errorlevel 1 pause`r`n"
        Set-Content -LiteralPath $launchCoopCmdPath -Value $launchCoopCmdContent -Encoding ASCII
    }

    # 5. Update User PATH
    if (-not $NoPath) {
        Add-UserPathEntry -Entry $binDir
        Write-Host "Added to User PATH: $binDir"
    }

    # 6. Initialize and validate persistent config
    $initArgs = @("init-config")
    if ($ForceConfig) {
        $initArgs += "--force"
    }
    & $rotulusCmdPath @initArgs
    if ($LASTEXITCODE -ne 0) {
        throw "rotulus init-config failed with exit code $LASTEXITCODE."
    }

    & $rotulusCmdPath "validate-config"
    if ($LASTEXITCODE -ne 0) {
        throw "rotulus validate-config failed with exit code $LASTEXITCODE."
    }

    if (-not [string]::IsNullOrWhiteSpace($ModDir)) {
        & $rotulusCmdPath "diagnose" "--mod-dir" $ModDir
        if ($LASTEXITCODE -ne 0) {
            throw "rotulus diagnose --mod-dir failed with exit code $LASTEXITCODE."
        }
    }

    # 7. Create Start Menu (and optional Desktop) shortcuts
    if (-not $NoShortcuts) {
        $programsDir = [Environment]::GetFolderPath("Programs")
        $startMenuDir = Join-Path $programsDir "Rotulus"
        New-Item -ItemType Directory -Path $startMenuDir -Force | Out-Null

        $icoCandidate = Join-Path $appDir "rotulus\assets\rotulus.ico"
        $iconLoc = if (Test-Path -LiteralPath $icoCandidate) { "$icoCandidate,0" } else { "" }

        $shell = New-Object -ComObject WScript.Shell
        New-WindowsShortcut -Shell $shell `
            -ShortcutPath (Join-Path $startMenuDir "Rotulus Hub.lnk") `
            -TargetPath $pywExe `
            -Arguments "`"$cliPyPath`" gui" `
            -WorkingDirectory $InstallDir `
            -Description "Launch Rotulus Hub (Singleplayer, Multiplayer, Controller Settings & Updates)" `
            -IconLocation $iconLoc

        New-WindowsShortcut -Shell $shell `
            -ShortcutPath (Join-Path $startMenuDir "Start Rotulus (CLI).lnk") `
            -TargetPath $startCmdPath `
            -WorkingDirectory $InstallDir `
            -Description "Start the Rotulus controller sidecar in a console window" `
            -IconLocation $iconLoc

        New-WindowsShortcut -Shell $shell `
            -ShortcutPath (Join-Path $startMenuDir "Rotulus Diagnostics.lnk") `
            -TargetPath $diagCmdPath `
            -WorkingDirectory $InstallDir `
            -Description "Inspect connected controller, focus state, and Steam Input" `
            -IconLocation $iconLoc

        $configTarget = if (-not [string]::IsNullOrWhiteSpace($env:ROTULUS_CONFIG_PATH)) {
            $env:ROTULUS_CONFIG_PATH
        } else {
            "%APPDATA%\ExanimaCoop\controller\config.toml"
        }
        New-WindowsShortcut -Shell $shell `
            -ShortcutPath (Join-Path $startMenuDir "Edit Rotulus Config.lnk") `
            -TargetPath "notepad.exe" `
            -Arguments "`"$configTarget`"" `
            -Description "Edit Rotulus controller configuration"

        $uninstallerDest = Join-Path $InstallDir "uninstall.ps1"
        if (Test-Path -LiteralPath $uninstallerDest) {
            New-WindowsShortcut -Shell $shell `
                -ShortcutPath (Join-Path $startMenuDir "Uninstall Rotulus.lnk") `
                -TargetPath "powershell.exe" `
                -Arguments "-NoProfile -ExecutionPolicy Bypass -File `"$uninstallerDest`" -Pause" `
                -WorkingDirectory $env:USERPROFILE `
                -Description "Uninstall Rotulus" `
                -IconLocation $iconLoc
        }

        if ($null -ne $launchCoopCmdPath) {
            New-WindowsShortcut -Shell $shell `
                -ShortcutPath (Join-Path $startMenuDir "Launch Exanima Co-op + Rotulus.lnk") `
                -TargetPath $launchCoopCmdPath `
                -WorkingDirectory $InstallDir `
                -Description "Launch Exanima Co-op.exe together with Rotulus" `
                -IconLocation $iconLoc
        }

        $createDesktop = $DesktopShortcut.IsPresent
        if ((-not $createDesktop) -and (-not $NonInteractive)) {
            $deskReply = Read-Host "Create a Desktop shortcut for Rotulus Hub? [Y/n]"
            if ([string]::IsNullOrWhiteSpace($deskReply) -or ($deskReply.Trim().ToLowerInvariant() -in @("y", "yes"))) {
                $createDesktop = $true
            }
        }

        if ($createDesktop) {
            $desktopDir = [Environment]::GetFolderPath("Desktop")
            New-WindowsShortcut -Shell $shell `
                -ShortcutPath (Join-Path $desktopDir "Rotulus Hub.lnk") `
                -TargetPath $pywExe `
                -Arguments "`"$cliPyPath`" gui" `
                -WorkingDirectory $InstallDir `
                -Description "Launch Rotulus Hub (Singleplayer, Multiplayer, Controller Settings & Updates)" `
                -IconLocation $iconLoc
        }
        Write-Host "Created Start Menu shortcuts in: $startMenuDir"
    }

    $shouldEnableAutoStart = $AutoStart.IsPresent
    if ((-not $shouldEnableAutoStart) -and (-not $NonInteractive) -and (-not $NoShortcuts)) {
        $autoReply = Read-Host "Start Rotulus automatically in the background when you sign in to Windows (works automatically for both Steam and Exanima Co-op.exe)? [y/N]"
        if (-not [string]::IsNullOrWhiteSpace($autoReply) -and ($autoReply.Trim().ToLowerInvariant() -in @("y", "yes"))) {
            $shouldEnableAutoStart = $true
        }
    }

    if ($shouldEnableAutoStart -and (-not $NoShortcuts)) {
        $startupDir = [Environment]::GetFolderPath("Startup")
        New-Item -ItemType Directory -Path $startupDir -Force | Out-Null
        $startupShell = New-Object -ComObject WScript.Shell
        $startupShortcut = Join-Path $startupDir "Rotulus Background Sidecar.lnk"
        New-WindowsShortcut -Shell $startupShell `
            -ShortcutPath $startupShortcut `
            -TargetPath $pywExe `
            -Arguments "`"$cliPyPath`" run" `
            -WorkingDirectory $pyDir `
            -Description "Rotulus controller sidecar (background)" `
            -WindowStyle 7
        Write-Host "Enabled background auto-start shortcut: $startupShortcut"
    }

    $steamLaunchOption = (& $rotulusCmdPath "steam-launch-option" | Select-Object -Last 1).ToString().Trim()

    $cfgDisplay = if (-not [string]::IsNullOrWhiteSpace($env:ROTULUS_CONFIG_PATH)) {
        $env:ROTULUS_CONFIG_PATH
    } else {
        Join-Path $env:APPDATA "ExanimaCoop\controller\config.toml"
    }

    Write-Host ""
    Write-Host "Rotulus installed successfully!" -ForegroundColor Green
    Write-Host "  Install folder : $InstallDir"
    Write-Host "  Config file    : $cfgDisplay"
    Write-Host ""
    Write-Host "Steam Launch Option (paste into Steam -> Exanima -> Properties -> Launch Options):" -ForegroundColor Cyan
    Write-Host "  $steamLaunchOption"
    Write-Host ""
    Write-Host "Next steps:" -ForegroundColor Cyan
    Write-Host "  rotulus gui        (or open 'Rotulus Hub' from Start Menu / Desktop)"
    Write-Host "  rotulus diagnose"
    Write-Host "  rotulus run"
    if (-not $NoPath) {
        Write-Host ""
        Write-Host "Note: If 'rotulus' is not recognized in an already-open terminal, open a new terminal window." -ForegroundColor Yellow
    }
}
catch {
    Write-Host "ERROR: $_" -ForegroundColor Red
    if ($isRemoteIex) {
        return
    }
    exit 1
}
finally {
    if ($null -ne $tempRoot -and (Test-Path -LiteralPath $tempRoot)) {
        Remove-Item -LiteralPath $tempRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
