@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
call settings.cmd
runtime\python.exe -B -X utf8 app.py --host "%BOARD%" --port "%PORT%" --open-browser
if errorlevel 1 pause
popd
