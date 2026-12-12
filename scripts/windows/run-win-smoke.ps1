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

    所有输出同时写入 <TestRoot>\logs\smoke-*.log，便于回填 Phase 8
    会话日志。真实 SD 卡与 NAS 测试请按 docs\dev\test-plans\windows-test-plan.md 手工执行。

.PARAMETER TestRoot
    测试数据根目录，默认 D:\NAS PhotoSync\nas-photosync-win-test。

.PARAMETER IncludeLint
    额外运行 ruff check、ruff format --check 与 mypy。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\windows\run-win-smoke.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\windows\run-win-smoke.ps1 -IncludeLint
#>
[CmdletBinding()]
param(
    [string]$TestRoot = 'D:\NAS PhotoSync\nas-photosync-win-test',
    [switch]$IncludeLint
)

$ErrorActionPreference = 'Continue'

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$LogDir = Join-Path $TestRoot 'logs'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$Stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$script:LogPath = Join-Path $LogDir "smoke-$Stamp.log"
$script:Failures = New-Object System.Collections.Generic.List[string]

function Invoke-Step {
    param(
        [string]$Name,
        [scriptblock]$Command
    )

    Write-Host ''
    Write-Host "==> $Name" -ForegroundColor Cyan
    Add-Content -LiteralPath $script:LogPath -Value "`n==> $Name" -Encoding UTF8

    & $Command 2>&1 | Tee-Object -FilePath $script:LogPath -Append
    $Code = $LASTEXITCODE
    if ($null -eq $Code) {
        $Code = 0
    }

    if ($Code -ne 0) {
        Write-Host "FAIL ($Code): $Name" -ForegroundColor Red
        $script:Failures.Add("$Name (exit $Code)")
    } else {
        Write-Host "PASS: $Name" -ForegroundColor Green
    }
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host '错误: 未找到 uv，请先安装 uv 并将其加入 PATH。' -ForegroundColor Red
    exit 127
}

$env:PYTHONUTF8 = '1'

Push-Location $RepoRoot
try {
    Write-Host "NAS PhotoSync Windows 冒烟检查" -ForegroundColor White
    Write-Host "项目目录: $RepoRoot"
    Write-Host "日志文件: $script:LogPath"

    Invoke-Step 'uv 版本' { uv --version }
    Invoke-Step 'uv sync' { uv sync --quiet }
    Invoke-Step '导入 nas_photosync.cli' {
        uv run python -c "import nas_photosync.cli"
    }
    Invoke-Step 'ZoneInfo Asia/Shanghai' {
        uv run python -c "from zoneinfo import ZoneInfo; ZoneInfo('Asia/Shanghai')"
    }
    Invoke-Step 'watch 子命令帮助' { uv run nasphotosync watch --help }
    Invoke-Step 'Windows pytest' { uv run pytest -q }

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
    Write-Host '自动化冒烟检查全部通过。' -ForegroundColor Green
    Write-Host "日志: $script:LogPath"
    exit 0
}

Write-Host '以下检查未通过：' -ForegroundColor Red
foreach ($Failure in $script:Failures) {
    Write-Host "  - $Failure" -ForegroundColor Red
}
Write-Host "完整日志: $script:LogPath"
Write-Host '请把失败信息记录到 Phase 8 会话日志，不要直接修改测试绕过问题。'
exit 1
