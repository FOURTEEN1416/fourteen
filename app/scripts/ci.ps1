#Requires -Version 7
<#
.SYNOPSIS
    CI 入口：类型检查 → 前端单测 → 后端 pytest，顺序执行，任一步失败即非零退出。

.DESCRIPTION
    在仓库根 D:\Desktop\ai-girlfriend 下执行：
      1. app/  npx tsc --noEmit
      2. app/  npm test -- --ci   （Jest / jest-expo）
      3. repo/ python -m pytest tests/app_v1 -q

    Python 解释器优先复用仓库内 .venv-verify\Scripts\python.exe；
    不存在则回退系统 python，并在报告中标注 pytest 是否可用。

.PARAMETER SkipPytest
    跳过后端 pytest（仅跑前端两步）。

.PARAMETER SkipJest
    跳过 Jest。
#>

param(
    [switch]$SkipPytest,
    [switch]$SkipJest
)

$AppDir = Split-Path $PSScriptRoot -Parent
$RepoRoot = Split-Path $AppDir -Parent

$script:FailedSteps = @()

function Invoke-CiStep {
    param(
        [string]$Name,
        [scriptblock]$Block
    )

    Write-Host "`n=== $Name ===" -ForegroundColor Cyan
    # 捕获块内全部输出，避免原生命令 stdout 污染函数返回值（布尔被数组化）。
    $blockOutput = (& $Block 2>&1 | Out-String)
    $code = $LASTEXITCODE
    if ($blockOutput) { Write-Host $blockOutput }

    if ($code -ne 0) {
        $script:FailedSteps += [pscustomobject]@{ Step = $Name; ExitCode = $code }
        Write-Host "[FAIL] $Name（exit=$code）" -ForegroundColor Red
        return $false
    }
    Write-Host "[PASS] $Name" -ForegroundColor Green
    return $true
}

# ---------- 1. 类型检查 ----------
Push-Location $AppDir
$tscOk = Invoke-CiStep 'tsc --noEmit' {
    npx tsc --noEmit
}
Pop-Location

if (-not $tscOk) {
    Write-Host "`nCI 中止：类型检查未通过。" -ForegroundColor Red
    exit 1
}

# ---------- 2. Jest ----------
if (-not $SkipJest) {
    Push-Location $AppDir
    $jestOk = Invoke-CiStep 'jest --ci' {
        npm test -- --ci
    }
    Pop-Location

    if (-not $jestOk) {
        Write-Host "`nCI 中止：前端单测未通过。" -ForegroundColor Red
        exit 1
    }
}

# ---------- 3. 后端 pytest ----------
if (-not $SkipPytest) {
    $venvPy = Join-Path $RepoRoot '.venv-verify\Scripts\python.exe'
    if (Test-Path $venvPy) {
        $python = $venvPy
    } else {
        $python = 'python'
    }
    Write-Host "pytest 解释器：$python" -ForegroundColor DarkGray

    Push-Location $RepoRoot
    $pytestOk = Invoke-CiStep 'pytest tests/app_v1 -q' {
        & $python -m pytest tests/app_v1 -q
    }
    Pop-Location

    if (-not $pytestOk) {
        Write-Host "`nCI 中止：后端 pytest 未通过。" -ForegroundColor Red
        exit 1
    }
}

Write-Host "`n=== CI 全部通过 ===" -ForegroundColor Green
exit 0
