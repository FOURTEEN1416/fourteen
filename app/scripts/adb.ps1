#Requires -Version 7
<#
.SYNOPSIS
    MuMu Player 12 + adb 通用包装（纯 PowerShell，不依赖 Maestro）。

.DESCRIPTION
    - adb 绝对路径默认指向 MuMu 自带 adb，可用环境变量 AGF_ADB_EXE 覆盖。
    - 默认设备串口 127.0.0.1:16416（MuMu 实例 index=1），可用 AGF_ADB_DEVICE 覆盖。
    - 所有函数通过 dot-source 引入：
        . (Join-Path $PSScriptRoot 'adb.ps1')
    - 定位以 uiautomator dump 文本/描述为主，坐标仅作兜底。
    - adb 子命令统一走字符串数组 splat，避免 -p/-s 等参数被 PowerShell 绑定器拦截。
#>

$Script:AdbExe = $env:AGF_ADB_EXE
if (-not $Script:AdbExe -or -not (Test-Path $Script:AdbExe)) {
    $Script:AdbExe = 'D:\Program Files\Netease\MuMu Player 12\shell\adb.exe'
}
$Script:Device = if ($env:AGF_ADB_DEVICE) { $env:AGF_ADB_DEVICE } else { '127.0.0.1:16416' }

function Get-AdbExe { return $Script:AdbExe }
function Get-AdbDevice { return $Script:Device }

function Test-AdbPresent {
    return (Test-Path $Script:AdbExe)
}

<# 底层 adb 调用：自动带 -s <device>，参数以数组传入，原样透传。 #>
function Invoke-Adb {
    param([string[]]$AdbArgs)
    & $Script:AdbExe -s $Script:Device @AdbArgs
}

<# 连接设备串口；连上并 online 返回 $true。 #>
function Connect-Adb {
    param([int]$Retries = 3, [int]$RetryDelaySec = 2)

    if (-not (Test-AdbPresent)) {
        Write-Warning "adb 不存在：$Script:AdbExe"
        return $false
    }

    for ($i = 1; $i -le $Retries; $i++) {
        & $Script:AdbExe connect $Script:Device | Out-Null
        if (Wait-Device -TimeoutSec 5) { return $true }
        Start-Sleep -Seconds $RetryDelaySec
    }
    return $false
}

<# 阻塞等待设备进入 device 状态（online）。 #>
function Wait-Device {
    param([int]$TimeoutSec = 30)

    if (-not (Test-AdbPresent)) { return $false }

    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    $escaped = [regex]::Escape($Script:Device)
    while ((Get-Date) -lt $deadline) {
        $lines = & $Script:AdbExe devices
        foreach ($line in $lines) {
            if ($line -match "^\s*$escaped\s+device\s*$") { return $true }
        }
        Start-Sleep -Seconds 1
    }
    return $false
}

<# 当前前台包名（dumpsys window 解析 mCurrentFocus / mFocusedApp）。 #>
function Get-FocusedPackage {
    $line = (Invoke-Adb @('shell', 'dumpsys', 'window')) |
        Select-String -Pattern 'mCurrentFocus|mFocusedApp' |
        Select-Object -First 1
    if ($line -match '([a-zA-Z0-9_.]+)/') { return $Matches[1] }
    return $null
}

function Tap {
    param([int]$X, [int]$Y)
    Invoke-Adb @('shell', 'input', 'tap', "$X", "$Y") | Out-Null
}

function Swipe {
    param([int]$X1, [int]$Y1, [int]$X2, [int]$Y2, [int]$DurationMs = 300)
    Invoke-Adb @('shell', 'input', 'swipe', "$X1", "$Y1", "$X2", "$Y2", "$DurationMs") | Out-Null
}

<#
    向焦点输入框灌入文本。
    注意：adb input text 对非 ASCII 支持有限，冒烟文案建议用 ASCII。
    空格转 %s，shell 元字符反斜杠转义。
#>
function Input-Text {
    param([string]$Text)

    if ($null -eq $Text -or $Text.Length -eq 0) { return }

    $escaped = $Text
    $escaped = $escaped -replace '\\', '\\\\'
    $escaped = $escaped -replace '(%)(?=\d{2})', '%%'
    $escaped = $escaped -replace ' ', '%s'
    $escaped = $escaped -replace "`",\\`""
    $escaped = $escaped -replace '&', '\&'
    $escaped = $escaped -replace '<', '\<'
    $escaped = $escaped -replace '>', '\>'
    $escaped = $escaped -replace '\(', '\('
    $escaped = $escaped -replace '\)', '\)'

    Invoke-Adb @('shell', 'input', 'text', $escaped) | Out-Null
}

<# 返回键。 #>
function Go-Back {
    Invoke-Adb @('shell', 'input', 'keyevent', '4') | Out-Null
}

<# 截图落盘到 $OutDir，文件名 $Name.png（非法字符替换为下划线），返回本地路径。 #>
function Screenshot {
    param([string]$Name, [string]$OutDir)

    if (-not (Test-Path $OutDir)) {
        New-Item -ItemType Directory -Force $OutDir | Out-Null
    }
    $safe = ($Name -replace '[^\w\-.]+', '_')
    $file = Join-Path $OutDir "$safe.png"
    $remote = '/sdcard/agf_smoke_shot.png'

    Invoke-Adb @('shell', 'screencap', '-p', $remote) | Out-Null
    & $Script:AdbExe -s $Script:Device pull $remote $file | Out-Null
    return $file
}

<# 安装 APK（-Apk 传入时调用）。 #>
function Install-Apk {
    param([string]$ApkPath)
    & $Script:AdbExe -s $Script:Device install -r $ApkPath
    return $LASTEXITCODE
}

function Launch-App {
    param([string]$Package = 'com.fourteen.aigirlfriend', [string]$Activity)
    if ($Activity) {
        Invoke-Adb @('shell', 'am', 'start', '-n', "$Package/$Activity") | Out-Null
    } else {
        Invoke-Adb @('shell', 'monkey', '-p', $Package, '-c', 'android.intent.category.LAUNCHER', '1') | Out-Null
    }
}

function Stop-App {
    param([string]$Package = 'com.fourteen.aigirlfriend')
    Invoke-Adb @('shell', 'am', 'force-stop', $Package) | Out-Null
}

<#
    uiautomator dump 并解析为节点数组：
    Text / Desc / Class / Clickable / Bounds / X / Y（中心点）。
#>
function Dump-Ui {
    param([string]$RemoteXml = '/sdcard/agf_ui.xml')

    Invoke-Adb @('shell', 'uiautomator', 'dump', $RemoteXml) | Out-Null

    $local = Join-Path $env:TEMP ("agf_ui_{0}.xml" -f ([guid]::NewGuid().ToString('N')))
    & $Script:AdbExe -s $Script:Device pull $RemoteXml $local | Out-Null
    if (-not (Test-Path $local)) { return @() }

    [xml]$xml = Get-Content $local -Raw -Encoding UTF8
    Remove-Item $local -Force -ErrorAction SilentlyContinue

    $nodes = @()
    foreach ($n in $xml.SelectNodes('//node')) {
        $b = [string]$n.bounds
        $cx = $null; $cy = $null
        if ($b -match '\[(\d+),(\d+)\]\[(\d+),(\d+)\]') {
            $cx = [int](([int]$Matches[1] + [int]$Matches[3]) / 2)
            $cy = [int](([int]$Matches[2] + [int]$Matches[4]) / 2)
        }
        $nodes += [pscustomobject]@{
            Text      = [string]$n.text
            Desc      = [string]$n.'content-desc'
            Class     = [string]$n.class
            Clickable = ([string]$n.clickable -eq 'true')
            Bounds    = $b
            X         = $cx
            Y         = $cy
        }
    }
    return $nodes
}

<# 按文本（默认包含匹配，-Exact 精确）找第一个节点；找不到返回 $null。 #>
function Find-Node {
    param([string]$Text, [switch]$Exact, [switch]$UseDesc)

    foreach ($node in (Dump-Ui)) {
        $hay = if ($UseDesc) { $node.Desc } else { $node.Text }
        if ([string]::IsNullOrEmpty($hay)) { continue }
        $hit = if ($Exact) { $hay -eq $Text } else { $hay.Contains($Text) }
        if ($hit) { return $node }
    }
    return $null
}

<# 页面上是否存在指定文本（轮询等待）。 #>
function Wait-For-Text {
    param([string]$Text, [int]$TimeoutSec = 15, [switch]$Exact)

    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        if ($null -ne (Find-Node -Text $Text -Exact:$Exact)) { return $true }
        Start-Sleep -Seconds 1
    }
    return $false
}

<#
    按文本点击；重试若干次。文本定位失败且给了兜底坐标时，点兜底坐标。
    返回是否点到（文本点到 $true；兜底点到 $true；都失败 $false）。
#>
function Tap-Text {
    param(
        [string]$Text,
        [int]$Retries = 3,
        [int]$DelaySec = 1,
        [int]$FallbackX,
        [int]$FallbackY,
        [switch]$Exact
    )

    for ($i = 1; $i -le $Retries; $i++) {
        $node = Find-Node -Text $Text -Exact:$Exact
        if ($null -ne $node -and $null -ne $node.X) {
            Tap $node.X $node.Y
            return $true
        }
        Start-Sleep -Seconds $DelaySec
    }

    if ($PSBoundParameters.ContainsKey('FallbackX') -and $PSBoundParameters.ContainsKey('FallbackY')) {
        Tap $FallbackX $FallbackY
        return $true
    }
    return $false
}

<# 找输入框（EditText）节点。 #>
function Find-EditText {
    foreach ($node in (Dump-Ui)) {
        if ($node.Class -like '*EditText*') { return $node }
    }
    return $null
}

<# 轮询等待页面出现任意输入框（EditText）；微信式输入栏无占位文字时用它。 #>
function Wait-For-EditText {
    param([int]$TimeoutSec = 15)

    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        if ($null -ne (Find-EditText)) { return $true }
        Start-Sleep -Seconds 1
    }
    return $false
}
