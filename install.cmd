@echo off
rem NineGates one-click installer. Double-click, or run from a terminal:
rem   install.cmd                 runtime, engines, client entries, checks
rem   install.cmd -DryRun         list what would be fetched; touch nothing
rem   install.cmd -Models         model step, one licence group at a time
rem   install.cmd -Mirror D:\pkgs take the same files from a local folder
setlocal
set "LMV_PS=powershell.exe"
where pwsh.exe >nul 2>nul && set "LMV_PS=pwsh.exe"
%LMV_PS% -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0install\install.ps1" %*
set "LMV_RC=%ERRORLEVEL%"
echo(
if "%~1"=="" pause
exit /b %LMV_RC%
