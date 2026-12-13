@echo off
rem NAS PhotoSync 本地 watch 启动脚本（Windows）
rem
rem 用途：
rem   在项目仓库根目录运行 `uv run nasphotosync watch`，等待相机 SD 卡插入，
rem   同步一次后退出。脚本不硬编码用户路径，可在任意路径下双击或从终端运行。
rem
rem 用法：
rem   scripts\nas-photosync-watch.cmd
rem   scripts\nas-photosync-watch.cmd --timeout 600
rem   scripts\nas-photosync-watch.cmd --mount-point E:\ --no-eject

chcp 65001 >nul
setlocal

rem 解析项目目录：脚本位于 <项目根>\scripts\ 下
cd /d "%~dp0.."
if errorlevel 1 (
    echo Error / 错误: 无法进入项目目录 (cannot enter the project directory).
    pause
    exit /b 1
)

if not exist "pyproject.toml" (
    echo Error / 错误: 当前目录不是 NAS PhotoSync 项目根目录 (not the project root).
    pause
    exit /b 1
)

where uv >nul 2>nul
if errorlevel 1 (
    echo Error / 错误: 未找到 uv (uv not found).
    echo Install uv ^(https://docs.astral.sh/uv/^), then run this script again.
    pause
    exit /b 127
)

uv run nasphotosync watch %*
set "WATCH_EXIT=%ERRORLEVEL%"
if not "%WATCH_EXIT%"=="0" (
    echo.
    echo nasphotosync watch exit code / 退出码: %WATCH_EXIT%
    echo See docs\user\commands.md ^(exit codes^) for help.
    pause
)
exit /b %WATCH_EXIT%
