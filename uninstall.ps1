[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA "Rotulus"),
    [switch]$NoPath,
    [switch]$NoShortcuts,
    [switch]$PurgeConfig,
    [switch]$NonInteractive,
    [switch]$Pause
)

$ErrorActionPreference = "Stop"

function Remove-UserPathEntry {
    param([string]$Entry)

    $normalizedTarget = $Entry.TrimEnd('\').ToLowerInvariant()
    $currentUserPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if ([string]::IsNullOrWhiteSpace($currentUserPath)) {
        return
    }

    $kept = New-Object System.Collections.Generic.List[string]
    $changed = $false
    foreach ($part in ($currentUserPath -split ';')) {
        if ([string]::IsNullOrWhiteSpace($part)) {
            continue
        }
        if ($part.Trim().TrimEnd('\').ToLowerInvariant() -eq $normalizedTarget) {
            $changed = $true
            continue
        }
        $kept.Add($part)
    }

    if ($changed) {
        [Environment]::SetEnvironmentVariable("Path", ($kept -join ';'), "User")
        Write-Host "Removed from User PATH: $Entry"
    }
}

try {
    $InstallDir = [System.IO.Path]::GetFullPath($InstallDir).TrimEnd('\')
    $currentLoc = [System.IO.Path]::GetFullPath((Get-Location).Path).TrimEnd('\')
    if ($currentLoc.Equals($InstallDir, [System.StringComparison]::OrdinalIgnoreCase) -or
        $currentLoc.StartsWith(($InstallDir + '\'), [System.StringComparison]::OrdinalIgnoreCase)) {
        Set-Location -LiteralPath $env:USERPROFILE
    }

    Write-Host "=== Rotulus Uninstaller ===" -ForegroundColor Cyan

    if (-not $NoPath) {
        Remove-UserPathEntry -Entry (Join-Path $InstallDir "bin")
    }

    if (-not $NoShortcuts) {
        $startMenuDir = Join-Path ([Environment]::GetFolderPath("Programs")) "Rotulus"
        if (Test-Path -LiteralPath $startMenuDir) {
            Remove-Item -LiteralPath $startMenuDir -Recurse -Force
            Write-Host "Removed Start Menu folder: $startMenuDir"
        }

        $desktopDir = [Environment]::GetFolderPath("Desktop")
        foreach ($lnkName in @("Rotulus Hub.lnk", "Start Rotulus.lnk", "Launch Exanima Co-op + Rotulus.lnk")) {
            $lnkPath = Join-Path $desktopDir $lnkName
            if (Test-Path -LiteralPath $lnkPath) {
                Remove-Item -LiteralPath $lnkPath -Force
                Write-Host "Removed Desktop shortcut: $lnkPath"
            }
        }

        $startupShortcut = Join-Path ([Environment]::GetFolderPath("Startup")) "Rotulus Background Sidecar.lnk"
        if (Test-Path -LiteralPath $startupShortcut) {
            Remove-Item -LiteralPath $startupShortcut -Force
            Write-Host "Removed Startup shortcut: $startupShortcut"
        }
    }

    if (Test-Path -LiteralPath $InstallDir) {
        Remove-Item -LiteralPath $InstallDir -Recurse -Force
        Write-Host "Removed installation folder: $InstallDir"
    }
    else {
        Write-Host "Installation folder not found (already removed): $InstallDir"
    }

    $configDir = Join-Path $env:APPDATA "ExanimaCoop\controller"
    if ($PurgeConfig) {
        if (Test-Path -LiteralPath $configDir) {
            Remove-Item -LiteralPath $configDir -Recurse -Force
            Write-Host "Removed configuration folder: $configDir"
        }
    }
    else {
        Write-Host "Preserved configuration and logs at: $configDir"
        Write-Host "(Re-run with -PurgeConfig to delete saved controller settings.)"
    }

    Write-Host "Rotulus uninstalled cleanly." -ForegroundColor Green
    Write-Host "If you set a Steam Launch Option for Exanima, remember to clear it in Steam -> Properties -> Launch Options." -ForegroundColor Yellow
}
catch {
    Write-Host "ERROR: $_" -ForegroundColor Red
    if ($Pause -and (-not $NonInteractive)) {
        Read-Host "Press Enter to exit" | Out-Null
    }
    exit 1
}

if ($Pause -and (-not $NonInteractive)) {
    Read-Host "Press Enter to exit" | Out-Null
}
