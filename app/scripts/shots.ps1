#Requires -Version 7
<#
.SYNOPSIS
    验收截图 12 张（硬断言 + 哈希去重 + 干净演示态）。

.DESCRIPTION
    这张脚本唯一的价值是「证明某张图真的是那个页面」，所以规则比上一版硬：

    1. 每张图拍之前必须先 `Find-Node` 命中该页的**签名控件/文案**；命中不了直接 FAIL，
       不截、不兜底、不拿当前页凑数。
    2. 拍完算 SHA256；任意两张相同 → FAIL（同一张图不可能同时是两个页面）。
    3. 01 必须先「清数据 + 冷启动」到登录页；用演示账号 demo_show 现场登录一次，
       后面所有页面都建立在这次真实登录上。
    4. 09 朋友圈从生活页「她的日常 → 看全部」点进去，不用 deep link 兜底。
    5. 11 资料编辑页从「我 → 关于我 → 编辑」点进去。

    产物：docs/app/screenshots/1.3.0/{01..12}-*.png + shots-report.txt

.PARAMETER Reset
    拍 01 前清 App 数据（pm clear），默认 $true。不清就不叫干净登录页。

.EXAMPLE
    .\scripts\shots.ps1
    .\scripts\shots.ps1 -Reset:$false
#>

param(
    [string]$Package = 'com.fourteen.aigirlfriend',
    [string]$DirectSession = '十四',
    [string]$GroupSession = '周五晚饭局',
    [switch]$Reset = $true,
    [int]$SettleSec = 2
)

. (Join-Path $PSScriptRoot 'adb.ps1')

$AppDir = Split-Path $PSScriptRoot -Parent
$RepoRoot = Split-Path $AppDir -Parent
$ShotDir = Join-Path $RepoRoot (Join-Path 'docs/app/screenshots' '1.4.1')
if (Test-Path $ShotDir) { Get-ChildItem $ShotDir -Filter '*.png' | Remove-Item -Force }
if (-not (Test-Path $ShotDir)) { New-Item -ItemType Directory -Force $ShotDir | Out-Null }
$ReportPath = Join-Path $ShotDir 'shots-report.txt'

$script:Rows = @()
$script:Failures = 0

function Read-Credentials {
    # 截图只认演示账号（.demo.env）。冒烟用 .smoke.env 的测试账号，两者不许混。
    $path = Join-Path $AppDir '.demo.env'
    $map = @{}
    if (Test-Path $path) {
        foreach ($line in Get-Content $path) {
            if ($line -match '^\s*#' -or [string]::IsNullOrWhiteSpace($line)) { continue }
            if ($line -match '^\s*([^=]+)=(.*)$') { $map[$Matches[1].Trim()] = $Matches[2].Trim() }
        }
    }
    $name = if ($map['DEMO_USERNAME']) { $map['DEMO_USERNAME'] } else { 'demo_show' }
    if ($name -eq 'smoke_bot') { throw '演示账号不能是冒烟测试账号 smoke_bot' }
    $password = $map['DEMO_PASSWORD']
    if (-not $password) { throw '缺少 DEMO_PASSWORD：请在 app/.demo.env 填写演示账号密码（该文件不入库）' }
    return [pscustomobject]@{
        Username = $name
        Password = $password
    }
}

<#
    硬断言：页面上必须出现全部签名文本（AND）。失败即抛，不许静默截当前页。
#>
function Assert-Page {
    param([string]$Name, [string[]]$Signatures, [int]$TimeoutSec = 12)

    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    $missing = @($Signatures)
    while ((Get-Date) -lt $deadline) {
        $texts = @(Dump-Ui | ForEach-Object { $_.Text }) -join "`u{241F}"
        $missing = @($Signatures | Where-Object { -not $texts.Contains($_) })
        if ($missing.Count -eq 0) { return }
        Start-Sleep -Milliseconds 700
    }
    throw "[$Name] 页面签名缺失：$($missing -join ' / ')"
}

<# 截图 + SHA256 记录；同名/同哈希由 Invoke-Capture 统一校验。 #>
function Save-Shot {
    param([string]$Name, [string]$Note = '')
    $file = Screenshot -Name $Name -OutDir $ShotDir
    if (-not (Test-Path $file)) { throw "[$Name] 截图文件未落盘" }
    $hash = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash
    $size = (Get-Item -LiteralPath $file).Length
    $script:Rows += [pscustomobject]@{
        File = "$Name.png"
        SHA256 = $hash
        Bytes = $size
        Note = $Note
    }
    Write-Host ("[OK] {0}.png  {1}  {2}" -f $Name, $hash.Substring(0, 12), $Note) -ForegroundColor Green
    return $file
}

<# 断言 → 截图。断言失败即整轮 FAIL。 #>
function Invoke-Capture {
    param([string]$Name, [string[]]$Signatures, [string]$Note = '')
    Assert-Page -Name $Name -Signatures $Signatures
    [void](Save-Shot -Name $Name -Note $Note)
}

function Tap-Required {
    param([string]$Text, [string]$What, [int]$Retries = 4)
    if (-not (Tap-Text -Text $Text -Retries $Retries -DelaySec 1)) {
        throw "找不到入口「$Text」（$What）"
    }
    Start-Sleep -Seconds $SettleSec
}

# ─────────────────────────── 连接 / 干净起点 ───────────────────────────

if (-not (Connect-Adb -Retries 3)) {
    Write-Host '设备未 online：先 adb connect 或启动 MuMu。' -ForegroundColor Red
    exit 1
}

if ($Reset) {
    Write-Host '清 App 数据（pm clear），确保 01 是真正的登录页…' -ForegroundColor Cyan
    Invoke-Adb @('shell', 'pm', 'clear', $Package) | Out-Null
    Start-Sleep -Seconds 1
}

Stop-App -Package $Package
Start-Sleep -Seconds 1
Launch-App -Package $Package
Start-Sleep -Seconds 5

# 01 登录页：必须真的有「登录」按钮 + 新 Hero 文案「你来了」
Invoke-Capture '01-login' @('你来了', '进去') '未登录态首屏'

# 现场登录演示账号，后面所有页面都建立在这条真实会话上
$cred = Read-Credentials
Write-Host ("登录演示账号：{0}" -f $cred.Username) -ForegroundColor Cyan
$fields = @(Dump-Ui | Where-Object { $_.Class -like '*EditText*' })
if ($fields.Count -lt 2) { throw '登录表单输入框不足 2 个' }
Tap $fields[0].X $fields[0].Y
Start-Sleep -Milliseconds 500
Input-Text $cred.Username
Tap $fields[1].X $fields[1].Y
Start-Sleep -Milliseconds 500
Input-Text $cred.Password
[void](Tap-Text -Text '进去' -Retries 3 -DelaySec 1)
# 新账号首次登录会进同意书页：勾选并同意
if (Wait-For-Text '用户协议与隐私' -TimeoutSec 3) {
    [void](Tap-Text -Text '我已阅读并同意上述内容' -Retries 2 -DelaySec 1)
    Start-Sleep -Milliseconds 400
    [void](Tap-Text -Text '同意并进入' -Retries 2 -DelaySec 1)
}
if (-not (Wait-For-Text '消息' -TimeoutSec 25)) { throw '登录后没进首页' }
Start-Sleep -Seconds 3

# 02 消息页：presence 卡（她现在 / 去找她）+ 会话列表
Invoke-Capture '02-messages' @('消息', '搜索') '消息会话列表'

# 03 单聊：真实新风格对话（精确匹配会话名，避免命中群副标题里的「十四、小满」）
if (-not (Tap-Text -Text $DirectSession -Exact -Retries 4 -DelaySec 1)) { throw "找不到会话「$DirectSession」" }
Start-Sleep -Seconds $SettleSec
Assert-Page -Name '03-direct-chat' -Signatures @($DirectSession)
Invoke-Capture '03-direct-chat' @($DirectSession) "单聊 $DirectSession"

# 04 多人会话
Go-Back
Start-Sleep -Seconds $SettleSec
Tap-Required $GroupSession '消息页群会话行'
Assert-Page -Name '04-group' -Signatures @($GroupSession)
Invoke-Capture '04-group' @($GroupSession) "群 $GroupSession"
Go-Back
Start-Sleep -Seconds $SettleSec

# 05 发现页（微信式分组：她的生活 / 她的日常）——生活不再是底部 Tab
Tap-Required '发现' '底部 tab'
Invoke-Capture '05-discover' @('发现', '朋友圈', '她的生活') '发现页'

# 06 她的生活：从发现页第一行进（栈页，带返回）
Tap-Required '她的生活' '发现页第一行'
Invoke-Capture '06-life' @('她的生活', '此刻', '今天') '她的生活（栈页）'
Go-Back
Start-Sleep -Seconds $SettleSec

# 07 她的日常（朋友圈）：从发现页第二行进，不用深链
Tap-Required '朋友圈' '发现页第一行'
Invoke-Capture '07-moments' @('十四') '朋友圈（从发现页进入）'
Go-Back
Start-Sleep -Seconds $SettleSec

# 08 角色页：Hero（信息卡 + 正在陪你的人）
Tap-Required '通讯录' '底部 tab'
Invoke-Capture '08-character' @('她们', '群聊') '通讯录页'

# 12 创建角色：点右上角「+」（accessibilityLabel=创建角色）进「带一个她回来」
$createNode = $null
for ($i = 0; $i -lt 4 -and $null -eq $createNode; $i++) {
    $createNode = Find-Node -Text '创建角色' -UseDesc
    if ($null -eq $createNode) { Start-Sleep -Seconds 1 }
}
if ($null -eq $createNode) { throw "找不到入口「创建角色」（通讯录右上角加号）" }
Tap $createNode.X $createNode.Y
Start-Sleep -Seconds $SettleSec
Invoke-Capture '12-create-role' @('带一个她回来') '创建角色页'
Go-Back
Start-Sleep -Seconds $SettleSec

# 09 我页：只有资料摘要卡 + 唯一的设置入口
Tap-Required '我' '底部 tab'
Invoke-Capture '09-me' @('关于我', '她记得的', '编辑') '我页（资料摘要卡）'

# 11 资料编辑：我 → 编辑
Tap-Required '编辑' '关于我摘要卡右侧编辑'
Invoke-Capture '11-profile-edit' @('我是谁', '保存') '关于我编辑页'
Go-Back
Start-Sleep -Seconds $SettleSec

# 10 设置页：我 → 设置（在「状态中心」下方，需上滑露出）
Swipe 450 1300 450 500 300
Start-Sleep -Seconds $SettleSec
Tap-Required '设置' '我页设置入口'
Invoke-Capture '10-settings' @('显示', '动效与提醒', '关于') '设置页'
Go-Back
Start-Sleep -Seconds 1

# ─────────────────────────── 去重与汇总 ───────────────────────────

$dupes = $script:Rows | Group-Object SHA256 | Where-Object { $_.Count -gt 1 }
$report = @()
$report += "验收截图报告  $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
$report += "包名 $Package / 设备 $(Get-AdbDevice) / 目录 $ShotDir"
$report += ''
foreach ($row in $script:Rows) {
    $report += ("{0}`t{1}`t{2} B`t{3}" -f $row.File, $row.SHA256, $row.Bytes, $row.Note)
}
$report += ''
if ($dupes) {
    foreach ($d in $dupes) {
        $names = ($d.Group | ForEach-Object { $_.File }) -join ', '
        $report += "FAIL 重复图：$names 哈希相同 $($d.Name)"
    }
} else {
    $report += "OK 共 $($script:Rows.Count) 张，SHA256 全不重复"
}
$report | Set-Content -LiteralPath $ReportPath -Encoding UTF8
$report | ForEach-Object { Write-Host $_ }

if ($dupes) {
    Write-Host "`n有重复图，验收不通过。" -ForegroundColor Red
    exit 1
}
if ($script:Rows.Count -lt 12) {
    Write-Host "`n只拍到 $($script:Rows.Count) 张，少于 12 张。" -ForegroundColor Red
    exit 1
}
Write-Host "`n12 张全部命中页面签名且互不重复。" -ForegroundColor Green
exit 0


