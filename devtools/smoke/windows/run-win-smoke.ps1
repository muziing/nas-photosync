#requires -Version 5.1
<#
.SYNOPSIS
    运行 NAS PhotoSync Windows 自动化冒烟检查。

.DESCRIPTION
    执行不访问真实 NAS、不读取真实 SD 卡的检查：

    - uv 环境与依赖同步；
    - nas_photosync.cli 导入；
    - ZoneInfo 时区数据；
    - watch 子命令帮助；
    - Windows 上完整 pytest 测试套件；
    - 可选 ruff / mypy 检查。

    所有输出同时写入 <TestRoot>\logs\smoke-*.log，便于回填验收记录。
    真实 SD 卡与 NAS 测试请按 docs\dev\test-plans\windows-test-plan.md 手工执行。

.PARAMETER TestRoot
    测试数据根目录，默认 <系统临时目录>\nas-photosync-win-test。

.PARAMETER IncludeLint
    额外运行 ruff check、ruff format --check 与 mypy。

.PARAMETER KeepPythonEnv
    不把子进程 PYTHONUTF8 强制设为 1，用于在清除全局 UTF-8 环境变量后验证测试自洽。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File devtools\smoke\windows\run-win-smoke.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File devtools\smoke\windows\run-win-smoke.ps1 -IncludeLint
#>
[CmdletBinding()]
param(
    [string]$TestRoot = (Join-Path ([System.IO.Path]::GetTempPath()) 'nas-photosync-win-test'),
    [switch]$IncludeLint,
    [switch]$KeepPythonEnv
)

$ErrorActionPreference = 'Continue'

# 统一当前进程的原生管道编码：PowerShell 读取 Python 等 UTF-8 输出时按
# [Console]::OutputEncoding 解码，否则中文 Windows 上仍会先按 CP936 乱码。
$script:Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding = $script:Utf8NoBom
[Console]::InputEncoding = $script:Utf8NoBom
$OutputEncoding = $script:Utf8NoBom
if (-not $KeepPythonEnv) {
    $env:PYTHONUTF8 = '1'
}

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
$LogDir = Join-Path $TestRoot 'logs'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$Stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$script:LogPath = Join-Path $LogDir "smoke-$Stamp.log"
$script:Failures = New-Object System.Collections.Generic.List[string]

function Write-SmokeLog {
    param(
        [AllowEmptyString()]
        [string]$Line = ''
    )
    # 单一写入路径：始终 UTF-8 无 BOM、LF 行尾，避免 Add-Content 与
    # Tee-Object 在 PowerShell 5.1/7 下混用不同编码。
    [System.IO.File]::AppendAllText(
        $script:LogPath,
        $Line + "`n",
        $script:Utf8NoBom
    )
}

function Invoke-Step {
    param(
        [string]$Name,
        [scriptblock]$Command
    )

    Write-Host ''
    Write-Host "==> $Name" -ForegroundColor Cyan
    Write-SmokeLog ''
    Write-SmokeLog "==> $Name"

    $global:LASTEXITCODE = 0
    & $Command 2>&1 | ForEach-Object {
        if ($_ -is [System.Management.Automation.ErrorRecord]) {
            $Line = $_.Exception.Message
        } else {
            $Line = [string]$_
        }
        Write-Host $Line
        Write-SmokeLog $Line
    }
    $Code = $LASTEXITCODE
    if ($null -eq $Code) {
        $Code = 0
    }

    if ($Code -ne 0) {
        $Message = "FAIL ($Code): $Name"
        Write-Host $Message -ForegroundColor Red
        Write-SmokeLog $Message
        $script:Failures.Add("$Name (exit $Code)")
    } else {
        $Message = "PASS: $Name"
        Write-Host $Message -ForegroundColor Green
        Write-SmokeLog $Message
    }
}

$PythonUtf8Display = if ($null -eq $env:PYTHONUTF8) { '<unset>' } else { $env:PYTHONUTF8 }
$LogHeader = @(
    'NAS PhotoSync Windows 冒烟检查'
    ("时间: " + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))
    ("PowerShell 版本: " + $PSVersionTable.PSVersion.ToString())
    ("控制台输出编码: " + [Console]::OutputEncoding.WebName)
    ("PYTHONUTF8: " + $PythonUtf8Display)
    ("项目目录: " + $RepoRoot)
    ("日志文件: " + $script:LogPath)
)
foreach ($HeaderLine in $LogHeader) {
    Write-SmokeLog $HeaderLine
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host '错误: 未找到 uv，请先安装 uv 并将其加入 PATH。' -ForegroundColor Red
    Write-SmokeLog 'FAIL (127): 未找到 uv'
    exit 127
}

Push-Location $RepoRoot
try {
    foreach ($HeaderLine in $LogHeader) {
        Write-Host $HeaderLine
    }

    Invoke-Step 'uv 版本' { uv --version }
    Invoke-Step 'uv sync' { uv sync --quiet }
    Invoke-Step '导入 nas_photosync.cli' {
        uv run python -c "import nas_photosync.cli"
    }
    Invoke-Step 'ZoneInfo Asia/Shanghai' {
        uv run python -c "from zoneinfo import ZoneInfo; ZoneInfo('Asia/Shanghai')"
    }
    Invoke-Step 'watch 子命令帮助' { uv run nasphotosync watch --help }
    Invoke-Step 'Windows pytest' { uv run pytest -q --no-cov }

    if ($IncludeLint) {
        Invoke-Step 'ruff check' { uv run ruff check src tests }
        Invoke-Step 'ruff format --check' { uv run ruff format --check src tests }
        Invoke-Step 'mypy src' { uv run mypy src }
    }
} finally {
    Pop-Location
}

Write-Host ''
if ($script:Failures.Count -eq 0) {
    $Summary = '自动化冒烟检查全部通过。'
    Write-Host $Summary -ForegroundColor Green
    Write-SmokeLog ''
    Write-SmokeLog $Summary
    Write-Host "日志: $script:LogPath"
    exit 0
}

$Summary = '以下检查未通过：'
Write-Host $Summary -ForegroundColor Red
Write-SmokeLog ''
Write-SmokeLog $Summary
foreach ($Failure in $script:Failures) {
    Write-Host "  - $Failure" -ForegroundColor Red
    Write-SmokeLog ("  - " + $Failure)
}
Write-Host "完整日志: $script:LogPath"
Write-Host '请把失败信息记录到验收记录，不要直接修改测试绕过问题。'
exit 1
