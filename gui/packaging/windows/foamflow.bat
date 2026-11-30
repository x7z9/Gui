@echo off
rem FoamFlow Studio - Windows launcher
rem Starts the app, waits for the port, opens the desktop window (or the browser).
setlocal
set "HERE=%~dp0"
set "PY=%HERE%foamflow.exe"
if not exist "%PY%" (
  echo foamflow.exe is missing next to this file. Re-extract the zip.
  pause
  exit /b 1
)
set "FOAMFLOW_GUI_DIR=%HERE%_internal\gui"
if not defined FOAMFLOW_WORKSPACE set "FOAMFLOW_WORKSPACE=%LOCALAPPDATA%\FoamFlow Studio\workspace"
"%PY%" %*
if errorlevel 1 pause
endlocal
