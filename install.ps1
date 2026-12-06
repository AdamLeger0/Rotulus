[CmdletBinding()]
param(
    [string]$GameDir = "",
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA "Rotulus"),
    [string]$Ref = "main",
    [switch]$SkipManager,
    [switch]$NoPath,
    [switch]$NoShortcuts,
    [switch]$DesktopShortcut,
    [switch]$NonInteractive
)

$ErrorActionPreference = "Stop"
$isRemoteIex = [string]::IsNullOrWhiteSpace($PSCommandPath)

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
                if (-not [string]::IsNullOrWhiteSpace($p) -and -not $libRoots.Contains($p)) {
                    $libRoots.Add($p)
                }
            }
        }
    }

    foreach ($lib in $libRoots) {
        $cand = Join-Path $lib "steamapps\common\Exanima"
        if (Test-Path -LiteralPath (Join-Path $cand "Exanima.exe")) {
            return $cand
        }
    }
    return $null
}

function Test-IsRotulusOpenGLProxy {
    param([string]$DllPath)
    if (-not (Test-Path -LiteralPath $DllPath)) { return $false }
    try {
        $bytes = [System.IO.File]::ReadAllBytes($DllPath)
        $ascii = [System.Text.Encoding]::ASCII.GetString($bytes)
        return $ascii.Contains("RotulusProxyInfo")
    }
    catch {
        return $false
    }
}

function Find-Python311Plus {
    $candidates = New-Object System.Collections.Generic.List[object]
    $pyCmd = Get-Command "py" -ErrorAction SilentlyContinue
    if ($pyCmd -and ($pyCmd.Source -notlike "*WindowsApps*")) {
        $candidates.Add(@{ Exe = $pyCmd.Source; Args = @("-3") })
    }
    foreach ($name in @("python", "python3")) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd -and ($cmd.Source -notlike "*WindowsApps*")) {
            $candidates.Add(@{ Exe = $cmd.Source; Args = @() })
        }
    }
    foreach ($pattern in @(
        (Join-Path $env:LOCALAPPDATA "Programs\Python\Python3*\python.exe"),
        (Join-Path $env:ProgramFiles "Python3*\python.exe")
    )) {
        foreach ($item in (Get-ChildItem -Path $pattern -ErrorAction SilentlyContinue | Sort-Object FullName -Descending)) {
            $candidates.Add(@{ Exe = $item.FullName; Args = @() })
        }
    }

    $probeCode = "import sys; print('{}.{}|{}'.format(sys.version_info[0], sys.version_info[1], sys.executable))"
    foreach ($cand in $candidates) {
        $oldEap = $ErrorActionPreference
        try {
            $ErrorActionPreference = "Continue"
            $out = & $cand.Exe @($cand.Args) -c $probeCode 2>$null
            $rc = $LASTEXITCODE
        }
        catch {
            $rc = 1
        }
        finally {
            $ErrorActionPreference = $oldEap
        }
        if ($rc -eq 0 -and $out) {
            $line = ($out | Select-Object -Last 1).ToString().Trim()
            if ($line -match '^(\d+)\.(\d+)\|(.+)$') {
                $maj = [int]$Matches[1]; $min = [int]$Matches[2]; $exe = $Matches[3].Trim()
                if ($exe -notlike "*WindowsApps*" -and (($maj -gt 3) -or ($maj -eq 3 -and $min -ge 11)) -and (Test-Path -LiteralPath $exe)) {
                    return [PSCustomObject]@{ Executable = $exe; Version = "$maj.$min" }
                }
            }
        }
    }
    return $null
}

function Copy-DirectoryFiltered {
    param([string]$SourceDir, [string]$DestDir)
    New-Item -ItemType Directory -Path $DestDir -Force | Out-Null
    foreach ($item in (Get-ChildItem -LiteralPath $SourceDir -Force)) {
        if ($item.PSIsContainer) {
            if ($item.Name -eq "__pycache__") { continue }
            Copy-DirectoryFiltered -SourceDir $item.FullName -DestDir (Join-Path $DestDir $item.Name)
        }
        elseif ($item.Extension -ne ".pyc") {
            Copy-Item -LiteralPath $item.FullName -Destination (Join-Path $DestDir $item.Name) -Force
        }
    }
}

function Add-UserPathEntry {
    param([string]$Entry)
    $norm = $Entry.TrimEnd('\').ToLowerInvariant()
    $cur = [Environment]::GetEnvironmentVariable("Path", "User")
    $parts = @()
    if (-not [string]::IsNullOrWhiteSpace($cur)) {
        $parts = $cur -split ';' | Where-Object { -not [string]::IsNullOrWhiteSpace($_) }
    }
    foreach ($p in $parts) {
        if ($p.Trim().TrimEnd('\').ToLowerInvariant() -eq $norm) { return }
    }
    $updated = if ($parts.Count -gt 0) { ($parts + $Entry) -join ';' } else { $Entry }
    [Environment]::SetEnvironmentVariable("Path", $updated, "User")
    $env:Path = "$env:Path;$Entry"
}

function New-WindowsShortcut {
    param(
        [object]$Shell,
        [string]$ShortcutPath,
        [string]$TargetPath,
        [string]$Arguments = "",
        [string]$WorkingDirectory = "",
        [string]$Description = "",
        [string]$IconLocation = ""
    )
    $s = $Shell.CreateShortcut($ShortcutPath)
    $s.TargetPath = $TargetPath
    if ($Arguments) { $s.Arguments = $Arguments }
    if ($WorkingDirectory) { $s.WorkingDirectory = $WorkingDirectory }
    if ($Description) { $s.Description = $Description }
    if ($IconLocation) { $s.IconLocation = $IconLocation }
    $s.Save()
}

$tempRoot = $null
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $InstallDir = [System.IO.Path]::GetFullPath($InstallDir)

    Write-Host "=== Rotulus v2.0 Installer ===" -ForegroundColor Cyan

    # 1. Acquire source (local repo or GitHub zip)
    $sourceRoot = $null
    if (-not [string]::IsNullOrWhiteSpace($PSScriptRoot)) {
        if ((Test-Path -LiteralPath (Join-Path $PSScriptRoot "dist\game-files\opengl32.dll")) -and
            (Test-Path -LiteralPath (Join-Path $PSScriptRoot "dist\game-files\mods\rotulus\rotulus_controller.dll"))) {
            $sourceRoot = $PSScriptRoot
            Write-Host "Installing from local repository: $sourceRoot"
        }
    }

    if ($null -eq $sourceRoot) {
        $tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("rotulus_inst_" + [Guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Path $tempRoot -Force | Out-Null
        $zipPath = Join-Path $tempRoot "rotulus.zip"
        $extractDir = Join-Path $tempRoot "src"
        Write-Host "Downloading Rotulus ($Ref) from GitHub..."
        Invoke-WebRequest -Uri "https://github.com/AdamLeger0/Rotulus/archive/refs/heads/$Ref.zip" -OutFile $zipPath -UseBasicParsing
        Expand-Archive -LiteralPath $zipPath -DestinationPath $extractDir -Force
        $entry = Get-ChildItem -LiteralPath $extractDir -Recurse -Filter "rotulus_controller.dll" | Select-Object -First 1
        if ($null -eq $entry) {
            throw "Downloaded archive does not contain prebuilt dist\game-files\mods\rotulus\rotulus_controller.dll."
        }
        # <src>/dist/game-files/mods/rotulus/rotulus_controller.dll
        $sourceRoot = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $entry.FullName))))
    }

    $distGameFiles = Join-Path $sourceRoot "dist\game-files"

    # 2. Deploy native mod directly into Steam Exanima (works with ZERO Python!)
    if ([string]::IsNullOrWhiteSpace($GameDir)) {
        $detected = Find-SteamExanimaFolder
        if ($detected) {
            $GameDir = $detected
        }
        elseif (-not $NonInteractive) {
            $promptDir = Read-Host "Steam Exanima folder not auto-detected. Paste path to folder containing Exanima.exe (or leave blank to skip)"
            if (-not [string]::IsNullOrWhiteSpace($promptDir)) {
                $GameDir = $promptDir.Trim().Trim('"')
            }
        }
    }

    if (-not [string]::IsNullOrWhiteSpace($GameDir)) {
        $GameDir = [System.IO.Path]::GetFullPath($GameDir)
        if (-not (Test-Path -LiteralPath (Join-Path $GameDir "Exanima.exe"))) {
            throw "Exanima.exe not found in: $GameDir"
        }
        $targetGl = Join-Path $GameDir "opengl32.dll"
        if ((Test-Path -LiteralPath $targetGl) -and (-not (Test-IsRotulusOpenGLProxy -DllPath $targetGl))) {
            throw "A foreign opengl32.dll (e.g. ReShade) already exists in $GameDir. Remove/back it up first."
        }
        Copy-Item -LiteralPath (Join-Path $distGameFiles "opengl32.dll") -Destination $targetGl -Force
        $dstMod = Join-Path $GameDir "mods\rotulus"
        New-Item -ItemType Directory -Path $dstMod -Force | Out-Null
        foreach ($f in (Get-ChildItem -LiteralPath (Join-Path $distGameFiles "mods\rotulus") -File)) {
            Copy-Item -LiteralPath $f.FullName -Destination (Join-Path $dstMod $f.Name) -Force
        }
        Write-Host "Installed native controller mod into: $GameDir" -ForegroundColor Green
        if (Test-Path -LiteralPath (Join-Path $GameDir "winmm.dll")) {
            Write-Host "  UEMM winmm.dll detected and left 100% untouched." -ForegroundColor Cyan
        }
    }
    else {
        Write-Host "Skipped game folder deployment (you can click Install inside Rotulus Manager anytime)." -ForegroundColor Yellow
    }

    # 3. Install Rotulus Manager GUI & game-files cache if Python 3.11+ is available
    $pythonInfo = if ($SkipManager) { $null } else { Find-Python311Plus }
    if ($null -ne $pythonInfo -and (-not $SkipManager)) {
        $appDir = Join-Path $InstallDir "app"
        $binDir = Join-Path $InstallDir "bin"
        $gfDir = Join-Path $InstallDir "game-files"
        New-Item -ItemType Directory -Path $appDir -Force | Out-Null
        New-Item -ItemType Directory -Path $binDir -Force | Out-Null

        Copy-DirectoryFiltered -SourceDir (Join-Path $sourceRoot "rotulus") -DestDir (Join-Path $appDir "rotulus")
        Copy-DirectoryFiltered -SourceDir $distGameFiles -DestDir $gfDir
        foreach ($fn in @("README.md", "pyproject.toml", "uninstall.ps1")) {
            $sf = Join-Path $sourceRoot $fn
            if (Test-Path -LiteralPath $sf) { Copy-Item -LiteralPath $sf -Destination (Join-Path $appDir $fn) -Force }
        }
        if (Test-Path -LiteralPath (Join-Path $sourceRoot "uninstall.ps1")) {
            Copy-Item -LiteralPath (Join-Path $sourceRoot "uninstall.ps1") -Destination (Join-Path $InstallDir "uninstall.ps1") -Force
        }

        $meta = @{ version = "2.0.0"; commit = ""; source = "branch"; updated_at = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ") } | ConvertTo-Json
        [System.IO.File]::WriteAllText((Join-Path $appDir ".rotulus_version.json"), $meta, (New-Object System.Text.UTF8Encoding($false)))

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

        $pyDir = Split-Path -Parent $pythonInfo.Executable
        $pywCand = Join-Path $pyDir "pythonw.exe"
        $pywExe = if (Test-Path -LiteralPath $pywCand) { $pywCand } else { $pythonInfo.Executable }

        Set-Content -LiteralPath (Join-Path $binDir "rotulus.cmd") -Value "@echo off`r`nsetlocal`r`n`"$($pythonInfo.Executable)`" `"%~dp0rotulus_cli.py`" %*`r`nexit /b %ERRORLEVEL%`r`n" -Encoding ASCII
        Set-Content -LiteralPath (Join-Path $binDir "rotulus-hub.cmd") -Value "@echo off`r`nsetlocal`r`nstart `"`" `"$pywExe`" `"%~dp0rotulus_cli.py`" gui %*`r`n" -Encoding ASCII

        if (-not $NoPath) {
            Add-UserPathEntry -Entry $binDir
        }

        if (-not $NoShortcuts) {
            $startMenu = Join-Path ([Environment]::GetFolderPath("Programs")) "Rotulus"
            New-Item -ItemType Directory -Path $startMenu -Force | Out-Null
            $icoPath = Join-Path $appDir "rotulus\assets\rotulus.ico"
            $iconLoc = if (Test-Path -LiteralPath $icoPath) { "$icoPath,0" } else { "" }
            $sh = New-Object -ComObject WScript.Shell
            New-WindowsShortcut -Shell $sh -ShortcutPath (Join-Path $startMenu "Rotulus Manager.lnk") -TargetPath $pywExe -Arguments "`"$cliPyPath`" gui" -WorkingDirectory $InstallDir -Description "Open Rotulus Exanima Controller & Co-op Manager" -IconLocation $iconLoc
            $uninst = Join-Path $InstallDir "uninstall.ps1"
            if (Test-Path -LiteralPath $uninst) {
                New-WindowsShortcut -Shell $sh -ShortcutPath (Join-Path $startMenu "Uninstall Rotulus.lnk") -TargetPath "powershell.exe" -Arguments "-NoProfile -ExecutionPolicy Bypass -File `"$uninst`" -Pause" -WorkingDirectory $env:USERPROFILE -Description "Uninstall Rotulus" -IconLocation $iconLoc
            }

            $makeDesk = $DesktopShortcut.IsPresent
            if ((-not $makeDesk) -and (-not $NonInteractive)) {
                $ans = Read-Host "Create a Desktop shortcut for Rotulus Manager? [Y/n]"
                if ([string]::IsNullOrWhiteSpace($ans) -or $ans.Trim().ToLowerInvariant() -in @("y", "yes")) {
                    $makeDesk = $true
                }
            }
            if ($makeDesk) {
                New-WindowsShortcut -Shell $sh -ShortcutPath (Join-Path ([Environment]::GetFolderPath("Desktop")) "Rotulus Manager.lnk") -TargetPath $pywExe -Arguments "`"$cliPyPath`" gui" -WorkingDirectory $InstallDir -Description "Open Rotulus Exanima Controller & Co-op Manager" -IconLocation $iconLoc
            }
        }
        Write-Host "Installed Rotulus Manager GUI into: $InstallDir" -ForegroundColor Green
    }
    elseif (-not $SkipManager) {
        Write-Host "Python 3.11+ not found — skipped optional Rotulus Manager GUI (native controller mod in Exanima still works with zero Python!)." -ForegroundColor Yellow
    }

    Write-Host ""
    Write-Host "Done! Press F8 or Back + Start anytime in-game to pause/resume controller input." -ForegroundColor Cyan
}
catch {
    Write-Host "ERROR: $_" -ForegroundColor Red
    if ($isRemoteIex) { return }
    exit 1
}
finally {
    if ($null -ne $tempRoot -and (Test-Path -LiteralPath $tempRoot)) {
        Remove-Item -LiteralPath $tempRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
