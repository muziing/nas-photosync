#requires -Version 5.1
<#
.SYNOPSIS
    运行 NAS PhotoSync Windows 跨平台功能冒烟测试。

.DESCRIPTION
    本脚本只负责统一 Windows 控制台/管道 UTF-8 编码并调用共享的 Python
    功能冒烟入口 devtools/smoke/functional_smoke.py，不重复实现业务流程。

    默认只测试 local 后端，不访问真实 NAS 或真实 SD 卡；可用 -Backends
    选择 local,sftp,webdav，用 -RealCard 指定真实盘符做只读检查。
    所有隔离与清理规则与 Linux 入口完全一致。

.PARAMETER TestRoot
    测试根目录；默认由 Python 入口创建临时目录。若指定，必须为空或不存在。

.PARAMETER Backends
    逗号分隔的后端列表：local,sftp,webdav。

.PARAMETER RealCard
    可选的真实 SD 卡盘符或路径，只执行 inspect/preview/dry-run 只读检查。

.PARAMETER SftpConfig
    只读读取 destination.sftp 连接字段的现有配置文件路径。

.PARAMETER SftpRemoteRoot
    NAS 上的全新 SFTP 隔离根目录，必须包含 smoke。

.PARAMETER WebdavConfig
    只读读取 destination.webdav 连接字段的现有配置文件路径。

.PARAMETER WebdavRemoteRoot
    WebDAV 逻辑隔离根目录，必须包含 smoke。

.PARAMETER CommandTimeout
    单条命令超时秒数；0 使用脚本默认值。

.PARAMETER Keep
    结束后保留本地与远程测试目录用于排障。

.PARAMETER VerboseOutput
    输出每个子命令的完整 stdout/stderr。

.PARAMETER ExtraArgs
    额外参数原样传给 devtools/smoke/functional_smoke.py。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File devtools\smoke\windows\run-win-functional-smoke.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File devtools\smoke\windows\run-win-functional-smoke.ps1 `
        -Backends local,sftp,webdav -RealCard E:\
#>
[CmdletBinding()]
param(
    [string]$TestRoot = '',
    [string]$Backends = 'local',
    [string]$RealCard = '',
    [string]$SftpConfig = '',
    [string]$SftpRemoteRoot = '',
    [string]$WebdavConfig = '',
    [string]$WebdavRemoteRoot = '',
    [double]$CommandTimeout = 0,
    [switch]$Keep,
    [switch]$VerboseOutput,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$ExtraArgs = @()
)

$ErrorActionPreference = 'Stop'

# 统一当前进程的原生管道编码，避免 Windows 中文环境按本地代码页解码 Python 输出。
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding = $Utf8NoBom
[Console]::InputEncoding = $Utf8NoBom
$OutputEncoding = $Utf8NoBom
$env:PYTHONUTF8 = '1'

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Error '未找到 uv，请先安装 uv 并将其加入 PATH。'
    exit 127
}
if ($CommandTimeout -lt 0) {
    Write-Error '-CommandTimeout 不能为负数。'
    exit 2
}

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
$Arguments = @('run', 'python', 'devtools/smoke/functional_smoke.py', '--backends', $Backends)
if ($TestRoot -ne '') {
    $Arguments += @('--test-root', $TestRoot)
}
if ($RealCard -ne '') {
    $Arguments += @('--real-card', $RealCard)
}
if ($SftpConfig -ne '') {
    $Arguments += @('--sftp-config', $SftpConfig)
}
if ($SftpRemoteRoot -ne '') {
    $Arguments += @('--sftp-remote-root', $SftpRemoteRoot)
}
if ($WebdavConfig -ne '') {
    $Arguments += @('--webdav-config', $WebdavConfig)
}
if ($WebdavRemoteRoot -ne '') {
    $Arguments += @('--webdav-remote-root', $WebdavRemoteRoot)
}
if ($CommandTimeout -gt 0) {
    $Arguments += @('--command-timeout', [string]$CommandTimeout)
}
if ($Keep) {
    $Arguments += '--keep'
}
if ($VerboseOutput) {
    $Arguments += '--verbose'
}
if ($ExtraArgs.Count -gt 0) {
    $Arguments += $ExtraArgs
}

Push-Location $RepoRoot
try {
    & uv @Arguments
    $Code = $LASTEXITCODE
    if ($null -eq $Code) {
        $Code = 0
    }
} finally {
    Pop-Location
}
exit $Code
