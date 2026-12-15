#Requires -Version 7
<#
.SYNOPSIS
    阻塞等待 MuMu 模拟器 adb 设备 online。

.DESCRIPTION
    先 adb connect 127.0.0.1:16416（可用 AGF_ADB_DEVICE 覆盖），
    再轮询设备状态直到 device 或超时。
    online 退出码 0；超时 / adb 缺失退出码 1。

.PARAMETER TimeoutSec
    最长等待秒数，默认 300。

.PARAMETER NoConnect
    跳过 connect，只等待已建立的连接。
#>

param(
    [int]$TimeoutSec = 300,
    [switch]$NoConnect
)

. (Join-Path $PSScriptRoot 'adb.ps1')

if (-not (Test-AdbPresent)) {
    Write-Host "adb 不存在：$(Get-AdbExe)" -ForegroundColor Red
    exit 1
}

if (-not $NoConnect) {
    Write-Host "连接 $(Get-AdbDevice) ..." -ForegroundColor Cyan
    & (Get-AdbExe) connect (Get-AdbDevice) | Out-Null
}

Write-Host "等待设备 online（超时 ${TimeoutSec}s）..." -ForegroundColor Cyan
$deadline = (Get-Date).AddSeconds($TimeoutSec)
while ((Get-Date) -lt $deadline) {
    $lines = & (Get-AdbExe) devices
    $escaped = [regex]::Escape((Get-AdbDevice))
    foreach ($line in $lines) {
        if ($line -match "^\s*$escaped\s+device\s*$") {
            Write-Host "设备 online：$(Get-AdbDevice)" -ForegroundColor Green
            Invoke-Adb shell getprop ro.build.version.release | ForEach-Object { Write-Host "Android $_" }
            exit 0
        }
    }
    Start-Sleep -Seconds 2
}

Write-Host "等待超时：$(Get-AdbDevice) 未 online" -ForegroundColor Red
& (Get-AdbExe) devices | Out-String | Write-Host
exit 1
