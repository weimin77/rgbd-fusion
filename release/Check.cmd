@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
echo [1/2] Checking local runtime...
runtime\python.exe -B -X utf8 -m unittest -q test_fusion
if errorlevel 1 goto failed
call settings.cmd
echo [2/2] Checking SSH and board files on %BOARD%...
runtime\python.exe -B -X utf8 app.py --host "%BOARD%" --check-board
if errorlevel 1 goto failed
echo Ready. Close this window and run Start.cmd.
goto done
:failed
echo Check failed. See QUICKSTART.txt.
:done
popd
pause
