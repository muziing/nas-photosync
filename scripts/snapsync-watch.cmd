@echo off
rem SnapSync 本地 watch 启动脚本（Windows）
rem
rem 用途：
rem   在项目仓库根目录运行 `uv run snapsync watch`，等待相机 SD 卡插入，
rem   同步一次后退出。脚本不硬编码用户路径，可在任意路径下双击或从终端运行。
rem
rem 用法：
rem   scripts\snapsync-watch.cmd
rem   scripts\snapsync-watch.cmd --timeout 600
rem   scripts\snapsync-watch.cmd --mount-point E:\ --no-eject

chcp 65001 >nul
setlocal

rem 解析项目目录：脚本位于 <项目根>\scripts\ 下
cd /d "%~dp0.."
if errorlevel 1 (
    echo 错误: 无法进入项目目录。
    pause
    exit /b 1
)

if not exist "pyproject.toml" (
    echo 错误: 当前目录不是 SnapSync 项目根目录。
    pause
    exit /b 1
)

where uv >nul 2>nul
if errorlevel 1 (
    echo 错误: 未找到 uv。
    echo 请先安装 uv（https://docs.astral.sh/uv/），然后重新运行本脚本。
    pause
    exit /b 127
)

uv run snapsync watch %*
set "WATCH_EXIT=%ERRORLEVEL%"
if not "%WATCH_EXIT%"=="0" (
    echo.
    echo snapsync watch 退出码: %WATCH_EXIT%
    echo 可参考 docs\user\commands.md 的“退出码”说明排查问题。
    pause
)
exit /b %WATCH_EXIT%
