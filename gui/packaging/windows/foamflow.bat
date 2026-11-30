@echo off
rem FoamFlow Studio - Windows launcher
rem Starts the app, waits for the port, opens the desktop window (or the browser).
setlocal
set "HERE=%~dp0"
set "PY=%HERE%FoamFlow Studio.exe"
if not exist "%PY%" (
  echo "FoamFlow Studio.exe" is missing next to this file. Re-extract the zip.
  pause
  exit /b 1
)
set "FOAMFLOW_GUI_DIR=%HERE%_internal\gui"
if not defined FOAMGUI_WORKSPACE set "FOAMGUI_WORKSPACE=%LOCALAPPDATA%\FoamFlow Studio\workspace"
"%PY%" %*
if errorlevel 1 pause
endlocal
