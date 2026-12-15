#requires -Version 5.1
<#
.SYNOPSIS
    创建 NAS PhotoSync Windows 实机验收所需的测试目录和配置。

.DESCRIPTION
    读取 devtools/windows/config.win-e2e.example.yaml，替换 NAS、SSH 和测试
    目录占位符，生成独立的测试配置。脚本同时创建：

    - 模拟 SD 卡目录（含 DCIM 与 3 张假照片）；
    - 空卡目录（只有 DCIM，用于“无照片”测试）；
    - 普通 U 盘目录（没有 DCIM，用于“忽略 U 盘”测试）；
    - 隔离的账本、数据库、日志和本地缓存目录。

    所有测试数据都放在 -TestRoot 下，默认 D:\NAS PhotoSync\nas-photosync-win-test，
    不会写入生产配置、生产缓存或 NAS 生产照片目录。

.PARAMETER TestRoot
    测试数据根目录。默认 D:\NAS PhotoSync\nas-photosync-win-test。

.PARAMETER ConfigPath
    生成的测试配置路径。默认 <TestRoot>\config.yaml。

.PARAMETER NasHost
    NAS 主机名或 IP。默认占位符 YOUR_NAS_HOST。

.PARAMETER NasPort
    NAS SSH 端口，默认 22。

.PARAMETER NasUser
    NAS SSH 用户名。默认占位符 YOUR_NAS_USER。

.PARAMETER KeyPath
    SSH 私钥路径。默认 %USERPROFILE%\.ssh\id_ed25519。

.PARAMETER KnownHosts
    known_hosts 路径。默认 %USERPROFILE%\.ssh\known_hosts。

.PARAMETER RemoteRoot
    NAS 上的隔离测试根目录。默认 /volume1/.nas-photosync/win-e2e。

.PARAMETER Force
    覆盖已存在的测试配置。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File devtools\windows\setup-win-e2e.ps1 `
        -NasHost 192.168.1.10 -NasUser NAS_USER

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File devtools\windows\setup-win-e2e.ps1 `
        -TestRoot "D:\NAS PhotoSync\NAS PhotoSync Win Test" -Force
#>
[CmdletBinding()]
param(
    [string]$TestRoot = 'D:\NAS PhotoSync\nas-photosync-win-test',
    [string]$ConfigPath = '',
    [string]$NasHost = 'YOUR_NAS_HOST',
    [int]$NasPort = 22,
    [string]$NasUser = 'YOUR_NAS_USER',
    [string]$KeyPath = "$env:USERPROFILE\.ssh\id_ed25519",
    [string]$KnownHosts = "$env:USERPROFILE\.ssh\known_hosts",
    [string]$RemoteRoot = '/volume1/.nas-photosync/win-e2e',
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$RemoteRoot = $RemoteRoot.TrimEnd('/')

function Convert-ToYamlPath {
    param([string]$Path)
    return $Path.Replace('\', '/')
}

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$TemplatePath = Join-Path $PSScriptRoot 'config.win-e2e.example.yaml'

if (-not (Test-Path -LiteralPath $TemplatePath)) {
    throw "找不到配置模板: $TemplatePath"
}

if ([string]::IsNullOrWhiteSpace($ConfigPath)) {
    $ConfigPath = Join-Path $TestRoot 'config.yaml'
}

if ((Test-Path -LiteralPath $ConfigPath) -and (-not $Force)) {
    throw "测试配置已存在: $ConfigPath。如需覆盖请加 -Force。"
}

# 创建隔离的测试目录，避免污染生产缓存、账本和日志
$Directories = @(
    $TestRoot,
    (Join-Path $TestRoot 'state\ledger'),
    (Join-Path $TestRoot 'state\outbox'),
    (Join-Path $TestRoot 'logs'),
    (Join-Path $TestRoot 'cache'),
    (Join-Path $TestRoot 'local cache'),
    (Join-Path $TestRoot 'SD_CARD\DCIM\100NIKON'),
    (Join-Path $TestRoot 'EMPTY_CARD\DCIM'),
    (Join-Path $TestRoot 'USB_DRIVE\Documents')
)
foreach ($Directory in $Directories) {
    New-Item -ItemType Directory -Force -Path $Directory | Out-Null
}

# 生成假照片。没有真实 EXIF 时会回退到文件修改时间。
$PhotoDir = Join-Path $TestRoot 'SD_CARD\DCIM\100NIKON'
foreach ($Index in 1..3) {
    $FileName = 'DSC_{0:D4}.JPG' -f $Index
    $FilePath = Join-Path $PhotoDir $FileName
    $Content = "NAS PhotoSync Windows e2e fake jpeg $Index"
    [System.IO.File]::WriteAllBytes(
        $FilePath,
        [System.Text.Encoding]::UTF8.GetBytes($Content)
    )
}

# 普通 U 盘测试目录：没有 DCIM，不应触发同步
$UsbReadme = Join-Path $TestRoot 'USB_DRIVE\Documents\readme.txt'
[System.IO.File]::WriteAllText(
    $UsbReadme,
    "This directory simulates a normal USB drive without DCIM.",
    [System.Text.UTF8Encoding]::new($false)
)

$TestRootYaml = Convert-ToYamlPath (Resolve-Path -LiteralPath $TestRoot).Path
$KeyPathYaml = Convert-ToYamlPath $KeyPath
$KnownHostsYaml = Convert-ToYamlPath $KnownHosts

$Content = Get-Content -LiteralPath $TemplatePath -Raw -Encoding UTF8
$Content = $Content.Replace('__NAS_HOST__', $NasHost)
$Content = $Content.Replace('__NAS_PORT__', [string]$NasPort)
$Content = $Content.Replace('__NAS_USER__', $NasUser)
$Content = $Content.Replace('__KEY_PATH__', $KeyPathYaml)
$Content = $Content.Replace('__KNOWN_HOSTS__', $KnownHostsYaml)
$Content = $Content.Replace('__TEST_ROOT__', $TestRootYaml)
$Content = $Content.Replace('__REMOTE_ROOT__', $RemoteRoot)

if ($Content -match '__[A-Z0-9_]+__') {
    throw '配置模板中仍有未替换的占位符，请检查脚本参数。'
}

$Utf8NoBom = [System.Text.UTF8Encoding]::new($false)
$ConfigDirectory = Split-Path -Parent $ConfigPath
if (-not [string]::IsNullOrWhiteSpace($ConfigDirectory)) {
    New-Item -ItemType Directory -Force -Path $ConfigDirectory | Out-Null
}
[System.IO.File]::WriteAllText($ConfigPath, $Content, $Utf8NoBom)

if (($NasHost -eq 'YOUR_NAS_HOST') -or ($NasUser -eq 'YOUR_NAS_USER')) {
    Write-Warning 'NAS 主机或用户仍是占位符，请修改配置后再执行真实同步。'
}

Write-Host ''
Write-Host 'Windows 测试环境已创建。' -ForegroundColor Green
Write-Host "  项目目录: $RepoRoot"
Write-Host "  测试配置: $ConfigPath"
Write-Host "  测试数据: $TestRoot"
Write-Host ''
Write-Host '下一步：'
Write-Host "  1. 确认 SSH: ssh -p $NasPort -i `"$KeyPath`" $NasUser@$NasHost echo ok"
$HostKeyPattern = if ($NasPort -eq 22) {
    $NasHost
} else {
    "[$NasHost]:$NasPort"
}
Write-Host "  2. 确认主机密钥: ssh-keygen -F `"$HostKeyPattern`" -f `"$KnownHosts`""
Write-Host "  3. 运行自动化检查: powershell -ExecutionPolicy Bypass -File devtools\windows\run-win-smoke.ps1 -TestRoot `"$TestRoot`""
Write-Host "  4. 按 docs\dev\test-plans\windows-test-plan.md 逐项执行实机验收"
Write-Host ''
