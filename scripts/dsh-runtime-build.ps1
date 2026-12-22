<#
.SYNOPSIS
    构建 dsh-runtime-arm64 运行时包（Windows 入口，转发到 WSL 里的 .sh）。

.DESCRIPTION
    对齐上游 dsh-go：tooling/setup-toolchain.sh -> runtime/build-runtime.sh arm64-v8a
    -> dsh-runtime-arm64.tar.zst + sha256。

    前置：已安装 WSL（含 bash、git、zstd）。Windows 本体不直跑上游 shell 脚本。
    修剪后的 third_party/dsh-go 若缺构建上下文，用环境变量 DSH_GO_SRC 指向完整 checkout。

    诚实记录：指南正文的 `source tooling/env.sh` 在上游当前 HEAD 不存在；环境变量由
    setup-toolchain.sh 自身导出。

.EXAMPLE
    # 默认走 third_party/dsh-go
    pwsh -File scripts/dsh-runtime-build.ps1

.EXAMPLE
    # 指向完整上游 checkout
    $env:DSH_GO_SRC = "/tmp/dsh-go"
    pwsh -File scripts/dsh-runtime-build.ps1 arm64-v8a
#>

param(
    [string]$Arch = "arm64-v8a"
)

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot

# Windows 路径 -> WSL 挂载路径（D:\Desktop\ai-girlfriend -> /mnt/d/Desktop/ai-girlfriend）
$wslRoot = $repoRoot -replace '^([A-Za-z]):', { "/mnt/$($_.Groups[1].Value.ToLower())" } -replace '\\', '/'
$shPath = Join-Path $PSScriptRoot "dsh-runtime-build.sh"
$wslSh = $shPath -replace '^([A-Za-z]):', { "/mnt/$($_.Groups[1].Value.ToLower())" } -replace '\\', '/'

if (-not (Get-Command wsl -ErrorAction SilentlyContinue)) {
    Write-Error "未找到 WSL。请在 WSL/Linux CI 上运行：bash scripts/dsh-runtime-build.sh $Arch"
    exit 1
}

$srcArg = if ($env:DSH_GO_SRC) { "DSH_GO_SRC=$env:DSH_GO_SRC" } else { "" }

Write-Host "[dsh-runtime-build] arch=$Arch"
if ($srcArg) { Write-Host "[dsh-runtime-build] DSH_GO_SRC=$env:DSH_GO_SRC" }

wsl bash -lc "cd '$wslRoot' && $srcArg bash '$wslSh' '$Arch'"
if ($LASTEXITCODE -ne 0) {
    Write-Error "runtime 构建失败（exit $LASTEXITCODE）"
    exit $LASTEXITCODE
}

Write-Host "[dsh-runtime-build] 产物：build/dsh-runtime/dsh-runtime-$Arch.tar.zst"
