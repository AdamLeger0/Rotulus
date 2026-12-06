[CmdletBinding()]
param(
    [string]$GameDir = "",
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA "Rotulus"),
    [switch]$NoPath,
    [switch]$NoShortcuts,
    [switch]$PurgeConfig,
    [switch]$NonInteractive,
    [switch]$Pause
)

$ErrorActionPreference = "Stop"

function Find-SteamExanimaFolder {
    $steamRoots = New-Object System.Collections.Generic.List[string]
    foreach ($regPath in @(
        "HKCU:\Software\Valve\Steam",
        "HKLM:\SOFTWARE\WOW6432Node\Valve\Steam",
        "HKLM:\SOFTWARE\Valve\Steam"
    )) {
        if (Test-Path $regPath) {
            try {
                $props = Get-ItemProperty -Path $regPath -ErrorAction SilentlyContinue
                foreach ($val in @($props.SteamPath, $props.InstallPath)) {
                    if (-not [string]::IsNullOrWhiteSpace($val) -and (Test-Path -LiteralPath $val)) {
                        $steamRoots.Add($val)
                    }
                }
            }
            catch { }
        }
    }
    $libRoots = New-Object System.Collections.Generic.List[string]
    foreach ($root in $steamRoots) {
        if (-not $libRoots.Contains($root)) { $libRoots.Add($root) }
        $vdf = Join-Path $root "steamapps\libraryfolders.vdf"
        if (Test-Path -LiteralPath $vdf) {
            $text = Get-Content -LiteralPath $vdf -Raw -ErrorAction SilentlyContinue
            foreach ($m in [regex]::Matches($text, '"path"\s+"([^"]+)"')) {
                $p = $m.Groups[1].Value -replace '\\\\', '\'
                if (-not [string]::IsNullOrWhiteSpace($p) -and -not $libRoots.Contains($p)) { $libRoots.Add($p) }
            }
        }
    }
    foreach ($lib in $libRoots) {
        $cand = Join-Path $lib "steamapps\common\Exanima"
        if (Test-Path -LiteralPath (Join-Path $cand "Exanima.exe")) { return $cand }
    }
    return $null
}

function Test-IsRotulusOpenGLProxy {
    param([string]$DllPath)
    if (-not (Test-Path -LiteralPath $DllPath)) { return $false }
    try {
        $bytes = [System.IO.File]::ReadAllBytes($DllPath)
        return ([System.Text.Encoding]::ASCII.GetString($bytes)).Contains("RotulusProxyInfo")
    }
    catch { return $false }
}

function Remove-UserPathEntry {
    param([string]$Entry)
    $norm = $Entry.TrimEnd('\').ToLowerInvariant()
    $cur = [Environment]::GetEnvironmentVariable("Path", "User")
    if ([string]::IsNullOrWhiteSpace($cur)) { return }
    $kept = New-Object System.Collections.Generic.List[string]
    $changed = $false
    foreach ($p in ($cur -split ';')) {
        if ([string]::IsNullOrWhiteSpace($p)) { continue }
        if ($p.Trim().TrimEnd('\').ToLowerInvariant() -eq $norm) { $changed = $true; continue }
        $kept.Add($p)
    }
    if ($changed) {
        [Environment]::SetEnvironmentVariable("Path", ($kept -join ';'), "User")
    }
}

try {
    $InstallDir = [System.IO.Path]::GetFullPath($InstallDir).TrimEnd('\')
    $curLoc = [System.IO.Path]::GetFullPath((Get-Location).Path).TrimEnd('\')
    if ($curLoc.Equals($InstallDir, [System.StringComparison]::OrdinalIgnoreCase) -or
        $curLoc.StartsWith(($InstallDir + '\'), [System.StringComparison]::OrdinalIgnoreCase)) {
        Set-Location -LiteralPath $env:USERPROFILE
    }

    Write-Host "=== Rotulus Uninstaller ===" -ForegroundColor Cyan

    if ([string]::IsNullOrWhiteSpace($GameDir)) {
        $detected = Find-SteamExanimaFolder
        if ($detected) { $GameDir = $detected }
    }

    if (-not [string]::IsNullOrWhiteSpace($GameDir)) {
        $GameDir = [System.IO.Path]::GetFullPath($GameDir)
        $gl = Join-Path $GameDir "opengl32.dll"
        if (Test-IsRotulusOpenGLProxy -DllPath $gl) {
            Remove-Item -LiteralPath $gl -Force
            Write-Host "Removed Rotulus opengl32.dll from: $GameDir"
        }
        $modDir = Join-Path $GameDir "mods\rotulus"
        if (Test-Path -LiteralPath $modDir) {
            Remove-Item -LiteralPath $modDir -Recurse -Force
            Write-Host "Removed mods\rotulus from: $GameDir"
        }
        $modsParent = Join-Path $GameDir "mods"
        if ((Test-Path -LiteralPath $modsParent) -and ((Get-ChildItem -LiteralPath $modsParent -Force | Measure-Object).Count -eq 0)) {
            Remove-Item -LiteralPath $modsParent -Force
        }
    }

    if (-not $NoPath) {
        Remove-UserPathEntry -Entry (Join-Path $InstallDir "bin")
    }

    if (-not $NoShortcuts) {
        $startMenu = Join-Path ([Environment]::GetFolderPath("Programs")) "Rotulus"
        if (Test-Path -LiteralPath $startMenu) { Remove-Item -LiteralPath $startMenu -Recurse -Force }
        $desk = Join-Path ([Environment]::GetFolderPath("Desktop")) "Rotulus Manager.lnk"
        if (Test-Path -LiteralPath $desk) { Remove-Item -LiteralPath $desk -Force }
    }

    if (Test-Path -LiteralPath $InstallDir) {
        Remove-Item -LiteralPath $InstallDir -Recurse -Force
        Write-Host "Removed Manager directory: $InstallDir"
    }

    $cfgDir = Join-Path $env:APPDATA "Rotulus"
    if ($PurgeConfig) {
        if (Test-Path -LiteralPath $cfgDir) {
            Remove-Item -LiteralPath $cfgDir -Recurse -Force
            Write-Host "Removed configuration folder: $cfgDir"
        }
    }
    else {
        Write-Host "Preserved configuration at: $cfgDir (pass -PurgeConfig to delete)"
    }

    Write-Host "Rotulus uninstalled cleanly." -ForegroundColor Green
}
catch {
    Write-Host "ERROR: $_" -ForegroundColor Red
    if ($Pause -and (-not $NonInteractive)) { Read-Host "Press Enter to exit" | Out-Null }
    exit 1
}

if ($Pause -and (-not $NonInteractive)) { Read-Host "Press Enter to exit" | Out-Null }
