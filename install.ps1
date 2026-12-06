[CmdletBinding()]
param(
    [string]$GameDir = "",
    [string]$Ref = "main",
    [switch]$OpenSteamController,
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
        return ([System.Text.Encoding]::ASCII.GetString($bytes)).Contains("RotulusProxyInfo")
    }
    catch {
        return $false
    }
}

$tempRoot = $null
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    Write-Host "=== Rotulus Controller Installer ===" -ForegroundColor Cyan

    $distGameFiles = $null
    if (-not [string]::IsNullOrWhiteSpace($PSScriptRoot)) {
        $localDist = Join-Path $PSScriptRoot "dist\game-files"
        if ((Test-Path -LiteralPath (Join-Path $localDist "opengl32.dll")) -and
            (Test-Path -LiteralPath (Join-Path $localDist "mods\rotulus\rotulus_controller.dll"))) {
            $distGameFiles = $localDist
        }
    }

    if ($null -eq $distGameFiles) {
        $tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("rotulus_inst_" + [Guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Path $tempRoot -Force | Out-Null
        $zipPath = Join-Path $tempRoot "rotulus.zip"
        $extractDir = Join-Path $tempRoot "src"
        Write-Host "Downloading Rotulus ($Ref) from GitHub..."
        Invoke-WebRequest -Uri "https://github.com/AdamLeger0/Rotulus/archive/refs/heads/$Ref.zip" -OutFile $zipPath -UseBasicParsing
        Expand-Archive -LiteralPath $zipPath -DestinationPath $extractDir -Force
        $entry = Get-ChildItem -LiteralPath $extractDir -Recurse -Filter "rotulus_controller.dll" | Select-Object -First 1
        if ($null -eq $entry) {
            throw "Downloaded archive did not contain dist\game-files\mods\rotulus\rotulus_controller.dll."
        }
        $distGameFiles = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $entry.FullName))
        if (-not (Test-Path -LiteralPath (Join-Path $distGameFiles "opengl32.dll"))) {
            throw "Downloaded archive is missing opengl32.dll alongside mods\rotulus\."
        }
    }

    if ([string]::IsNullOrWhiteSpace($GameDir)) {
        $detected = Find-SteamExanimaFolder
        if ($detected) {
            $GameDir = $detected
        }
        elseif (-not $NonInteractive) {
            $promptDir = Read-Host "Steam Exanima folder not auto-detected. Paste path to folder containing Exanima.exe"
            if (-not [string]::IsNullOrWhiteSpace($promptDir)) {
                $GameDir = $promptDir.Trim().Trim('"')
            }
        }
    }

    if ([string]::IsNullOrWhiteSpace($GameDir)) {
        throw "No Exanima game folder provided."
    }

    $GameDir = [System.IO.Path]::GetFullPath($GameDir)
    if (-not (Test-Path -LiteralPath (Join-Path $GameDir "Exanima.exe"))) {
        throw "Exanima.exe not found in: $GameDir"
    }

    $targetGl = Join-Path $GameDir "opengl32.dll"
    if ((Test-Path -LiteralPath $targetGl) -and (-not (Test-IsRotulusOpenGLProxy -DllPath $targetGl))) {
        throw "A foreign opengl32.dll (e.g. ReShade) already exists in $GameDir. Remove or back it up first."
    }

    Copy-Item -LiteralPath (Join-Path $distGameFiles "opengl32.dll") -Destination $targetGl -Force
    $dstMod = Join-Path $GameDir "mods\rotulus"
    New-Item -ItemType Directory -Path $dstMod -Force | Out-Null
    foreach ($f in (Get-ChildItem -LiteralPath (Join-Path $distGameFiles "mods\rotulus") -File)) {
        Copy-Item -LiteralPath $f.FullName -Destination (Join-Path $dstMod $f.Name) -Force
    }

    Write-Host ""
    Write-Host "Installed Rotulus cleanly into: $GameDir" -ForegroundColor Green
    if (Test-Path -LiteralPath (Join-Path $GameDir "winmm.dll")) {
        Write-Host "  UEMM winmm.dll detected and left 100% untouched." -ForegroundColor Cyan
    }
    Write-Host "  1) In Steam -> Exanima -> Properties -> Controller: set 'Enable Steam Input'."
    Write-Host "  2) Choose the standard 'Gamepad' layout in Steam Controller Configurator."
    Write-Host "  3) Press F8 or Back + Start anytime in-game to pause/resume Rotulus."

    $openCfg = $OpenSteamController.IsPresent
    if ((-not $openCfg) -and (-not $NonInteractive)) {
        $ans = Read-Host "Open Exanima's Steam Controller Configurator now? [Y/n]"
        if ([string]::IsNullOrWhiteSpace($ans) -or ($ans.Trim().ToLowerInvariant() -in @("y", "yes"))) {
            $openCfg = $true
        }
    }
    if ($openCfg) {
        Start-Process "steam://controllerconfig/362490"
    }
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
