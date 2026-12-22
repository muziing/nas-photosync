@echo off
rem NAS PhotoSync local watch launcher (Windows)
rem
rem Purpose:
rem   Run `uv run nasphotosync watch` from the repository root, wait for a
rem   camera SD card, sync once, and exit. No hard-coded user paths; works
rem   from any directory when double-clicked or run from a terminal.
rem
rem Usage:
rem   scripts\nas-photosync-watch.cmd
rem   scripts\nas-photosync-watch.cmd --timeout 600
rem   scripts\nas-photosync-watch.cmd --mount-point E:\ --no-eject
rem
rem Notes:
rem   This file is intentionally pure ASCII and does not change the console
rem   code page. The Python CLI writes Unicode output through the Windows
rem   console API, so Chinese CLI messages do not depend on chcp.

setlocal

rem Resolve project root: this script lives in <project root>\scripts\
cd /d "%~dp0.."
if errorlevel 1 (
    echo Error: cannot enter the project directory.
    pause
    exit /b 1
)

if not exist "pyproject.toml" (
    echo Error: current directory is not the NAS PhotoSync project root.
    pause
    exit /b 1
)

where uv >nul 2>nul
if errorlevel 1 (
    echo Error: uv not found.
    echo Install uv ^(https://docs.astral.sh/uv/^), then run this script again.
    pause
    exit /b 127
)

uv run nasphotosync watch %*
set "WATCH_EXIT=%ERRORLEVEL%"
if not "%WATCH_EXIT%"=="0" (
    echo.
    echo nasphotosync watch exit code: %WATCH_EXIT%
    echo See docs\user\commands.md ^(exit codes^) for help.
    pause
)
exit /b %WATCH_EXIT%
