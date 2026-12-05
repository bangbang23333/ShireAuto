# 湿热一瞬间 (shireyishunjian.com) 每日签到自动化 —— PowerShell 版
#
# 机制（实测确认）：
#   站点是 Discuz! X5.0，PC 版在 /main/ 下；后台积分规则「每天登录」= 周期 每天 / 最多 1 次 / 人气 +2。
#   没有单独的签到按钮或签到接口：当天第一次以登录态请求站点（登录请求本身也算）就自动结算。
#
# 用法（注意：本文件必须以 UTF-8 with BOM 保存，否则 Windows PowerShell 5.1 会当成 GBK 读）：
#   .\shire_checkin.ps1
#   .\shire_checkin.ps1 -DryRun
#   .\shire_checkin.ps1 -UseCookie "0Xg2_2132_auth=xxxx"
#
param(
    [string]$User = "your_username",
    [string]$Pass = "your_password",
    [switch]$DryRun,
    [string]$UseCookie
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.Encoding]::UTF8

$Domain  = "www.shireyishunjian.com"
$Base    = "https://" + $Domain
$EdgeIps = @("104.21.32.1", "188.114.96.1", "162.159.140.1", "104.26.0.1", "172.64.80.1")
$Ua      = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
$Jar     = Join-Path $env:TEMP "shire_cookies.txt"
if (Test-Path $Jar) { Remove-Item $Jar -Force }

# ---------- 0) 选一个可用的 Cloudflare 边缘 IP（本机 DNS 被污染，必须直连 IP + 域名 SNI） ----------
$Edge = $null
foreach ($ip in $EdgeIps) {
    $probe = & curl.exe -sS -k -m 10 --resolve ("{0}:443:{1}" -f $Domain, $ip) -A $Ua -o NUL -w "%{http_code}" ($Base + "/main/forum.php") 2>$null
    if ($probe -eq "200") { $Edge = $ip; break }
}
if (-not $Edge) { throw "所有 Cloudflare 边缘 IP 都不通" }
$Resolve = "{0}:443:{1}" -f $Domain, $Edge
Write-Host "[net] 使用边缘 IP $Edge"

if ($UseCookie) {
    "# Netscape HTTP Cookie File" | Set-Content $Jar -Encoding ASCII
    ("{0}`tFALSE`t/`tTRUE`t0`t{1}" -f $Domain, $UseCookie) | Add-Content $Jar -Encoding ASCII
}

# ---------- 1) 登录（Discuz 顶部快捷登录表单；后端 UCenter 偶发 503，需重试） ----------
if (-not $UseCookie) {
    $ok = $false
    for ($attempt = 1; $attempt -le 5 -and -not $ok; $attempt++) {
        if (Test-Path $Jar) { Remove-Item $Jar -Force }
        $html = & curl.exe -sS -k -m 30 --resolve $Resolve -A $Ua -c $Jar -b $Jar ($Base + "/main/forum.php") -o - 2>$null | Out-String

        if ($html -match 'action=logout') { $ok = $true; Write-Host "[login] 当前已是登录态"; break }

        $m = [regex]::Match($html, 'name="formhash" value="([0-9a-f]+)"')
        if (-not $m.Success) { Write-Host "[login] 第 $attempt 次：首页没取到 formhash，重试"; continue }
        $fh = $m.Groups[1].Value

        $body = "formhash={0}&referer={1}&loginfield=username&username={2}&password={3}&questionid=0&answer=&cookietime=2592000&handlekey=ls&quickforward=yes" -f `
            $fh, [uri]::EscapeDataString($Base + "/main/"), $User, $Pass

        $code = & curl.exe -sS -k -m 30 --resolve $Resolve -A $Ua -c $Jar -b $Jar `
            -H "Content-Type: application/x-www-form-urlencoded" `
            -H ("Referer: " + $Base + "/main/forum.php") `
            --data-raw $body -o NUL -w "%{http_code}" `
            ($Base + "/main/member.php?mod=logging&action=login&loginsubmit=yes")

        $ok = [bool](Select-String -Path $Jar -Pattern "0Xg2_2132_auth" -SimpleMatch -Quiet)
        Write-Host ("[login] 第 {0} 次：HTTP {1}，auth cookie: {2}" -f $attempt, $code, $ok)
        if (-not $ok) { Start-Sleep -Milliseconds 800 }
    }
    if (-not $ok) { throw "登录失败：多次重试仍未拿到 0Xg2_2132_auth" }
}

# ---------- 2) 签到：打开首页（服务端在此结算「每天登录」） ----------
if (-not $DryRun) {
    foreach ($p in @("/", "/main/forum.php")) {
        $code = & curl.exe -sS -k -m 30 --resolve $Resolve -A $Ua -c $Jar -b $Jar -o NUL -w "%{http_code}" ($Base + $p)
        Write-Host ("[checkin] GET {0} -> HTTP {1}" -f $p, $code)
    }
}

# ---------- 3) 核对积分 ----------
$cred = & curl.exe -sS -k -m 30 --resolve $Resolve -A $Ua -c $Jar -b $Jar ($Base + "/main/home.php?mod=spacecp&ac=credit&op=base") -o - 2>$null | Out-String

function Get-Credit([string]$label, [string]$html) {
    $m = [regex]::Match($html, "<em>\s*" + $label + "\s*:?\s*</em>\s*([\d.]+)")
    if ($m.Success) { $m.Groups[1].Value } else { "-" }
}

$renqi    = Get-Credit "人气" $cred
$gongxian = Get-Credit "贡献" $cred
$jifen    = Get-Credit "积分" $cred

Write-Host ("-" * 56)
Write-Host ("人气={0}  贡献={1}  积分={2}" -f $renqi, $gongxian, $jifen)

$today = (Get-Date).ToString("yyyy-MM-dd")
$hit = $null
$rows = [regex]::Matches($cred, '<td>\s*(?:人气|贡献|积分)\s*<span class="xi1">([+\-]\d+)</span></td>\s*<td>[^<]*?(\d+)</td>\s*<td>([^<]+)</td>\s*<td>([\d\-: ]+)</td>')
$n = 0
foreach ($r in $rows) {
    if ($n -ge 5) { break }
    $reason = $r.Groups[3].Value.Trim()
    $time   = $r.Groups[4].Value.Trim()
    Write-Host ("  {0}  {1}  {2} -> {3}" -f $time, $reason, $r.Groups[1].Value, $r.Groups[2].Value)
    if (-not $hit -and $reason -eq "每天登录" -and $time.StartsWith($today)) { $hit = $r }
    $n++
}
Write-Host ("-" * 56)
if ($hit) {
    Write-Host ("今日已签到：{0} 人气{1}（当前 {2}）" -f $hit.Groups[4].Value.Trim(), $hit.Groups[1].Value, $renqi)
}
else {
    Write-Host "今日未见「每天登录」奖励记录"
}
