@echo off
REM Thin wrapper around build.ps1 for double-click / CI usage.
REM Usage: build.bat [-OneFile] [-Clean] [-SkipDeps] [-Name Name]

setlocal
set SCRIPT_DIR=%~dp0
powershell -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT_DIR%build.ps1" %*
exit /b %ERRORLEVEL%
