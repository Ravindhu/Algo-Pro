@echo off
REM ==========================================================================
REM install.bat - Windows entry point. A thin shim: the work is in
REM scripts\ops\launch.py, THE ONE LAUNCHER (plan: docs\IMPLEMENTATION_PLAN_2026-12-02_ONE_LAUNCHER.md).
REM
REM   install.bat              update repo, install, upgrade gates, setup, sync, start
REM   install.bat --scheduled  start only (scheduled jobs): no pull, no upgrade, no engine
REM
REM Only Python 3.11+ is needed beforehand, to create .venv. Keys are entered in the
REM dashboard (owner login, 2FA), not in a .env file by hand. Never starts the engine.
REM Stop everything:  .venv\Scripts\python.exe scripts\ops\launch.py --stop
REM ==========================================================================
setlocal EnableExtensions
cd /d "%~dp0"

set "SCHED=0"
if /i "%~1"=="--scheduled" set "SCHED=1"

echo.
echo   My Trading System - one launcher
echo   ==============================

set "PYCMD="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 set "PYCMD=py -3"
if defined PYCMD goto have_python
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 set "PYCMD=python"
if not defined PYCMD goto no_python

:have_python
if exist ".venv\Scripts\python.exe" goto venv_ready
echo   creating .venv (first run only)
%PYCMD% -m venv .venv
if errorlevel 1 goto fail

:venv_ready
".venv\Scripts\python.exe" scripts\ops\launch.py %*
if errorlevel 1 goto fail
goto done

:no_python
echo   [FAIL] Python 3.11 or newer was not found.
echo          Install it from https://www.python.org/downloads/windows/
echo          Tick "Add python.exe to PATH", then run install.bat again.
goto fail

:fail
echo.
echo   [FAIL] Stopped. Read the message above, fix it, then run install.bat again.

:done
echo.
if "%SCHED%"=="1" goto end_quiet
pause
:end_quiet
endlocal
