#Requires -Version 7
<#
.SYNOPSIS
    真机冒烟编排（MuMu + adb）。测试账号与演示账号彻底分开。

.DESCRIPTION
    规矩（1.3.0 打回之后的版本）：
      1. 冒烟只用**测试账号**（默认 smoke_bot），绝不用演示账号 demo_show；
         传 demo_show 进来会直接 FAIL，避免 `smoke-xx` 再次污染演示会话。
      2. 冒烟文案带本次 runId，跑完调用真实 API 把该账号的单聊线程 reset 掉，
         测试账号在云端也是干净的。
      3. 每步 PASS / FAIL / SKIP，截图落 scripts/out/<时间戳>/。

    覆盖：
      冷启动 → 登录 → 单聊发 2 条 → 重启校验持久化 → 群会话发 1 条 →
      生活页 → 我页 → 清理测试线程

.PARAMETER Apk
    可选：先 adb install -r。

.EXAMPLE
    .\scripts\smoke.ps1
    .\scripts\smoke.ps1 -Apk ..\release\唯一的你-1.3.0.apk
#>

param(
    [string]$Apk,
    [string]$Package = 'com.fourteen.aigirlfriend',
    [string]$DirectSession = '十四',
    [string]$GroupSession = '周五晚饭局',
    [int]$StepTimeoutSec = 20
)

. (Join-Path $PSScriptRoot 'adb.ps1')

$AppDir = Split-Path $PSScriptRoot -Parent
$Stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$RunId = Get-Date -Format 'HHmmss'
$OutDir = Join-Path $PSScriptRoot (Join-Path 'out' $Stamp)
if (-not (Test-Path $OutDir)) { New-Item -ItemType Directory -Force $OutDir | Out-Null }

$script:Results = @()

function Add-Result {
    param([string]$Step, [string]$Status, [string]$Detail = '')
    $script:Results += [pscustomobject]@{ Step = $Step; Status = $Status; Detail = $Detail }
    $color = switch ($Status) { 'PASS' { 'Green' } 'FAIL' { 'Red' } default { 'Yellow' } }
    Write-Host "[$Status] $Step" -ForegroundColor $color
    if ($Detail) { Write-Host "       $Detail" -ForegroundColor $color }
}

function Invoke-Step {
    param([string]$Name, [scriptblock]$Action)
    try {
        $detail = & $Action
        Add-Result -Step $Name -Status 'PASS' -Detail ([string]$detail)
    } catch {
        Add-Result -Step $Name -Status 'FAIL' -Detail $_.Exception.Message
    }
}

function Read-SmokeEnv {
    $path = Join-Path $AppDir '.smoke.env'
    if (-not (Test-Path $path)) {
        $template = @'
# 真机冒烟凭据（本地文件，不入库）
# 只填【测试账号】。演示账号 demo_show 不许写在这里：截图会露出测试串。
# SMOKE_API_BASE 留空时回退环境变量 AGF_API_BASE；生产地址不入源码，请在本文件或环境变量填写。

SMOKE_API_BASE=
SMOKE_USERNAME=
SMOKE_PASSWORD=
'@
        Set-Content -Path $path -Value $template -Encoding UTF8
    }
    $map = @{}
    foreach ($line in Get-Content $path) {
        if ($line -match '^\s*#' -or [string]::IsNullOrWhiteSpace($line)) { continue }
        if ($line -match '^\s*([^=]+)=(.*)$') { $map[$Matches[1].Trim()] = $Matches[2].Trim() }
    }
    $password = $map['SMOKE_PASSWORD']
    if (-not $password) { throw '缺少 SMOKE_PASSWORD：请在 app/.smoke.env 填写测试账号密码（该文件不入库）' }
    $apiBase = if ($map['SMOKE_API_BASE']) { $map['SMOKE_API_BASE'] } else { $env:AGF_API_BASE }
    if (-not $apiBase) { throw '缺少 SMOKE_API_BASE：请在 app/.smoke.env 或环境变量 AGF_API_BASE 填写服务器地址（该文件不入库）' }
    return [pscustomobject]@{
        ApiBase  = $apiBase
        Username = if ($map['SMOKE_USERNAME']) { $map['SMOKE_USERNAME'] } else { 'smoke_bot' }
        Password = $password
    }
}

<# 用测试账号登一次 API，返回 token；失败抛。 #>
function Get-ApiToken {
    param([string]$ApiBase, [string]$Username, [string]$Password)
    $body = @{ login = $Username; password = $Password } | ConvertTo-Json
    $res = Invoke-RestMethod -Method Post -Uri "$ApiBase/api/auth/login" -Body $body -ContentType 'application/json'
    return $res.access_token
}

<# 把测试账号的单聊线程全部 reset，跑完不留测试串。 #>
function Clear-TestThreads {
    param([string]$ApiBase, [string]$Token)
    $headers = @{ Authorization = "Bearer $Token" }
    $boot = Invoke-RestMethod -Uri "$ApiBase/api/app/v1/bootstrap" -Headers $headers
    $cleared = @()
    foreach ($ch in $boot.characters) {
        try {
            Invoke-RestMethod -Method Post -Uri "$ApiBase/api/app/v1/chat/$($ch.id)/reset" -Headers $headers -Body '{}' -ContentType 'application/json' | Out-Null
            $cleared += $ch.id
        } catch {
            Write-Host "  reset $($ch.id) 失败：$($_.Exception.Message)" -ForegroundColor Yellow
        }
    }
    return ($cleared -join ', ')
}

function Send-Message {
    param([string]$Text)
    $field = Find-EditText
    if ($null -eq $field) { throw '未找到输入框（EditText）' }
    Tap $field.X $field.Y
    Start-Sleep -Milliseconds 600
    Input-Text $Text
    Start-Sleep -Milliseconds 300
    if (-not (Tap-Text -Text '发送' -Retries 2 -DelaySec 1)) { throw '未找到「发送」按钮' }
    Start-Sleep -Seconds 1
}

# ---------- 0. 设备 + 账号纪律 ----------
Write-Host "`n=== 真机冒烟 $Stamp ===" -ForegroundColor Cyan
$env = Read-SmokeEnv

if ($env.Username -eq 'demo_show') {
    Add-Result -Step '账号纪律' -Status 'FAIL' -Detail 'SMOKE_USERNAME 不能是演示账号 demo_show（测试串会进截图）'
} else {
    Add-Result -Step '账号纪律' -Status 'PASS' -Detail "测试账号 $($env.Username)（演示账号 demo_show 不参与冒烟）"
}

if (-not (Test-AdbPresent)) {
    Add-Result -Step 'adb 就绪' -Status 'FAIL' -Detail "adb 不存在：$(Get-AdbExe)"
} elseif (-not (Connect-Adb -Retries 3)) {
    Add-Result -Step 'adb 就绪' -Status 'FAIL' -Detail "设备 $(Get-AdbDevice) 未 online"
} else {
    Add-Result -Step 'adb 就绪' -Status 'PASS' -Detail "device $(Get-AdbDevice) online"
}

# ---------- 1. 安装 ----------
if ($Apk) {
    Invoke-Step '安装 APK' {
        if (-not (Test-Path $Apk)) { throw "APK 不存在：$Apk" }
        $code = Install-Apk $Apk
        if ($code -ne 0) { throw "adb install 返回码 $code" }
        "已安装 $Apk"
    }
}

# ---------- 2. 冷启动 ----------
Invoke-Step '冷启动 App / 等首页' {
    Invoke-Adb @('shell', 'pm', 'clear', $Package) | Out-Null
    Start-Sleep -Seconds 1
    Launch-App -Package $Package
    if (-not (Wait-For-Text '你来了' -TimeoutSec $StepTimeoutSec)) {
        throw '首屏「你来了」未出现（超时）'
    }
    [void](Screenshot '01-login' $OutDir)
    "前台包：$(Get-FocusedPackage)"
}

# ---------- 3. 登录测试账号 ----------
Invoke-Step '登录测试账号' {
    $fields = @(Dump-Ui | Where-Object { $_.Class -like '*EditText*' })
    if ($fields.Count -lt 2) { throw '登录表单输入框不足 2 个' }
    Tap $fields[0].X $fields[0].Y
    Start-Sleep -Milliseconds 400
    Input-Text $env.Username
    Tap $fields[1].X $fields[1].Y
    Start-Sleep -Milliseconds 400
    Input-Text $env.Password
    if (-not (Tap-Text -Text '进去' -Retries 2)) { throw '未找到「进去」按钮' }
    # 新注册测试账号首次登录会进同意书页：勾选并同意
    if (Wait-For-Text '用户协议与隐私' -TimeoutSec 3) {
        if (-not (Tap-Text -Text '我已阅读并同意上述内容' -Retries 2 -DelaySec 1)) { throw '未找到同意勾选框' }
        Start-Sleep -Milliseconds 400
        if (-not (Tap-Text -Text '同意并进入' -Retries 2 -DelaySec 1)) { throw '未找到「同意并进入」按钮' }
    }
    if (-not (Wait-For-Text '消息' -TimeoutSec $StepTimeoutSec)) { throw '登录后未进入首页' }
    [void](Screenshot '02-home' $OutDir)
    "已登录 $($env.Username)"
}

# ---------- 4. 单聊 ----------
Invoke-Step '进单聊' {
    # 测试账号第一次进来可能没有会话，先从消息页 presence 卡「去找她」进
    # 会话列表的群行副标题会带「十四、小满」，必须精确匹配会话名，避免误进群聊
    if (-not (Tap-Text -Text $DirectSession -Exact -Retries 2 -DelaySec 1)) {
        if (-not (Tap-Text -Text '去找她' -Retries 2 -DelaySec 1)) { throw '进不了单聊（无会话行也无 presence 入口）' }
    }
    if (-not (Wait-For-EditText -TimeoutSec $StepTimeoutSec)) { throw '单聊输入框未出现' }
    [void](Screenshot '03-direct' $OutDir)
    '已进入单聊'
}

Invoke-Step '单聊发 2 条' {
    Send-Message "smoke-$RunId-a"
    Send-Message "smoke-$RunId-b"
    [void](Screenshot '04-direct-sent' $OutDir)
    "已发送 smoke-$RunId-a / smoke-$RunId-b"
}

# ---------- 5. 重启后持久化 ----------
Invoke-Step '重启后消息仍在' {
    Stop-App -Package $Package
    Start-Sleep -Seconds 1
    Launch-App -Package $Package
    if (-not (Wait-For-Text '消息' -TimeoutSec $StepTimeoutSec)) { throw '重启后首页未出现' }
    if (-not (Tap-Text -Text $DirectSession -Exact -Retries 2 -DelaySec 1)) {
        if (-not (Tap-Text -Text '去找她' -Retries 2 -DelaySec 1)) { throw '重启后进不了单聊' }
    }
    if (-not (Wait-For-Text 'smoke-' -TimeoutSec $StepTimeoutSec)) { throw '重启后找不到刚发的消息' }
    [void](Screenshot '05-relaunch' $OutDir)
    '消息持久化 OK'
}

# ---------- 6. 群会话 ----------
Invoke-Step '群会话发送 1 条' {
    Go-Back
    Start-Sleep -Seconds 1
    if (-not (Tap-Text -Text $GroupSession -Retries 3 -DelaySec 1)) { throw "群会话「$GroupSession」未定位到" }
    if (-not (Wait-For-EditText -TimeoutSec $StepTimeoutSec)) { throw '群输入框未出现' }
    Send-Message "smoke-$RunId-g"
    Start-Sleep -Seconds 3
    [void](Screenshot '06-group' $OutDir)
    "群 $GroupSession"
}

# ---------- 7. 生活页 / 我页 ----------
Invoke-Step '生活页' {
    Go-Back
    Start-Sleep -Seconds 1
    if (-not (Tap-Text -Text '发现' -Retries 3 -Exact)) { throw '「发现」tab 未定位到' }
    Start-Sleep -Milliseconds 800
    if (-not (Tap-Text -Text '她的生活' -Retries 3 -Exact)) { throw '发现页「她的生活」未定位到' }
    if (-not (Wait-For-Text '此刻' -TimeoutSec $StepTimeoutSec)) { throw '生活页签名缺失' }
    [void](Screenshot '07-life' $OutDir)
    '生活页 OK'
}

Invoke-Step '我页' {
    Go-Back
    Start-Sleep -Seconds 1
    if (-not (Tap-Text -Text '我' -Retries 3 -Exact)) { throw '「我」tab 未定位到' }
    if (-not (Wait-For-Text '关于我' -TimeoutSec $StepTimeoutSec)) { throw '我页签名缺失' }
    [void](Screenshot '08-me' $OutDir)
    '我页 OK'
}

# ---------- 8. 清理测试账号线程 ----------
Invoke-Step '清理测试账号线程（不留 smoke 串）' {
    $token = Get-ApiToken -ApiBase $env.ApiBase -Username $env.Username -Password $env.Password
    $cleared = Clear-TestThreads -ApiBase $env.ApiBase -Token $token
    "已 reset：$cleared"
}

# ---------- 汇总 ----------
Write-Host "`n=== 汇总 ===" -ForegroundColor Cyan
$script:Results | Format-Table -AutoSize -Property Step, Status, Detail | Out-String | Write-Host

$failed = $script:Results | Where-Object { $_.Status -eq 'FAIL' }
if ($failed) {
    Write-Host "`n失败步骤：" -ForegroundColor Red
    $failed | ForEach-Object { Write-Host (" - {0}: {1}" -f $_.Step, $_.Detail) -ForegroundColor Red }
    Write-Host "`n截图目录：$OutDir"
    exit 1
}

Write-Host "`n全部通过。截图目录：$OutDir" -ForegroundColor Green
exit 0