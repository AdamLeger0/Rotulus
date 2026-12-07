[CmdletBinding()]
param(
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot = Split-Path -Parent $scriptDir
$genDir = Join-Path $scriptDir "generated"
$buildDir = Join-Path $scriptDir "build"
$distRoot = Join-Path $repoRoot "dist\game-files"
$distModDir = Join-Path $distRoot "mods\rotulus"

New-Item -ItemType Directory -Path $genDir -Force | Out-Null
New-Item -ItemType Directory -Path $buildDir -Force | Out-Null
New-Item -ItemType Directory -Path $distModDir -Force | Out-Null

Write-Host "[1/4] Generating opengl32.dll export stubs..." -ForegroundColor Cyan
python (Join-Path $scriptDir "generate_opengl32_proxy.py") $genDir
if ($LASTEXITCODE -ne 0) { throw "Proxy generation failed ($LASTEXITCODE)" }

$vcSearchRoots = @(
    "C:\Program Files\Microsoft Visual Studio\2022",
    "C:\Program Files (x86)\Microsoft Visual Studio\2019"
)
$vcvars = $null
foreach ($root in $vcSearchRoots) {
    if (Test-Path -LiteralPath $root) {
        $found = Get-ChildItem -Path $root -Recurse -Filter "vcvars64.bat" -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($null -ne $found) {
            $vcvars = $found.FullName
            break
        }
    }
}
if ($null -eq $vcvars) {
    throw "Could not find vcvars64.bat (Visual Studio Build Tools x64 required)."
}
Write-Host "Using MSVC toolchain: $vcvars"

$proxyAsm = Join-Path $genDir "opengl32_exports.asm"
$proxyAsmObj = Join-Path $buildDir "opengl32_exports.obj"
$proxyCpp = Join-Path $scriptDir "opengl32_proxy.cpp"
$proxyDef = Join-Path $genDir "opengl32.def"
$proxyOut = Join-Path $distRoot "opengl32.dll"

$ctrlCpp = Join-Path $scriptDir "rotulus_controller.cpp"
$cfgCpp = Join-Path $scriptDir "rotulus_config.cpp"
$bkCpp = Join-Path $scriptDir "rotulus_backends.cpp"
$engCpp = Join-Path $scriptDir "rotulus_engine.cpp"
$bridgeCpp = Join-Path $scriptDir "rotulus_exanima_bridge.cpp"
$ctrlDef = Join-Path $scriptDir "rotulus_controller.def"
$ctrlOut = Join-Path $distModDir "rotulus_controller.dll"

$testCpp = Join-Path $scriptDir "tests\test_engine.cpp"
$testExe = Join-Path $buildDir "rotulus_native_tests.exe"

$batchLines = @(
    "@echo off",
    "call `"$vcvars`" >nul || exit /b 1",
    "echo [2/4] Assembling and linking opengl32.dll proxy...",
    "ml64.exe /nologo /c /Fo`"$proxyAsmObj`" `"$proxyAsm`" || exit /b 1",
    "cl.exe /nologo /std:c++17 /O2 /EHsc /W4 /MT /DNDEBUG /I`"$scriptDir`" /Fo`"$buildDir\\`" `"$proxyCpp`" `"$proxyAsmObj`" /link /DLL /DEF:`"$proxyDef`" /OUT:`"$proxyOut`" /IMPLIB:`"$buildDir\opengl32.lib`" kernel32.lib || exit /b 1",
    "echo [3/4] Compiling rotulus_controller.dll...",
    "cl.exe /nologo /std:c++17 /O2 /EHsc /W4 /MT /DNDEBUG /I`"$scriptDir`" /Fo`"$buildDir\\`" `"$ctrlCpp`" `"$cfgCpp`" `"$bkCpp`" `"$engCpp`" `"$bridgeCpp`" /link /DLL /DEF:`"$ctrlDef`" /OUT:`"$ctrlOut`" /IMPLIB:`"$buildDir\rotulus_controller.lib`" kernel32.lib user32.lib ole32.lib advapi32.lib bcrypt.lib || exit /b 1",
    "echo [4/4] Compiling native C++ unit tests...",
    "cl.exe /nologo /std:c++17 /O2 /EHsc /W4 /MT /I`"$scriptDir`" /Fo`"$buildDir\\`" `"$testCpp`" `"$cfgCpp`" `"$bkCpp`" `"$engCpp`" `"$bridgeCpp`" /link /OUT:`"$testExe`" kernel32.lib user32.lib ole32.lib bcrypt.lib || exit /b 1"
)
$cmdFile = Join-Path $buildDir "run_build.cmd"
Set-Content -LiteralPath $cmdFile -Value ($batchLines -join "`r`n") -Encoding ASCII

cmd.exe /c "`"$cmdFile`""
if ($LASTEXITCODE -ne 0) {
    throw "Native C++ build failed with exit code $LASTEXITCODE"
}

if (-not $SkipTests) {
    Write-Host "Running C++ unit tests..." -ForegroundColor Cyan
    & $testExe
    if ($LASTEXITCODE -ne 0) {
        throw "Native C++ unit tests failed with exit code $LASTEXITCODE"
    }
}

Write-Host "Native build complete:" -ForegroundColor Green
Write-Host "  $proxyOut"
Write-Host "  $ctrlOut"
