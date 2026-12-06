@echo off
setlocal EnableExtensions

set "NON_INTERACTIVE=0"
for %%A in (%*) do (
    if /I "%%~A"=="-NonInteractive" set "NON_INTERACTIVE=1"
)

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set "RC=%ERRORLEVEL%"

if "%NON_INTERACTIVE%"=="0" (
    echo.
    pause
)

exit /b %RC%

