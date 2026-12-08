# 独立 mihomo 实例启停器（不干扰 Clash Verge 的 7897）
#   .\clash_run.ps1 up      启动（7890 混合端口 + 9090 API，带随机 secret）
#   .\clash_run.ps1 down    停止
#   .\clash_run.ps1 status  查看
param([ValidateSet('up', 'down', 'status')][string]$Action = 'status')

$ErrorActionPreference = 'Stop'
$run = Join-Path $PSScriptRoot 'clash_run'
$cfg = Join-Path $run 'config.yaml'
$sec = Join-Path $run 'secret.txt'
$exe = 'C:\Program Files\Clash Verge\verge-mihomo.exe'

function Get-Inst {
    Get-CimInstance Win32_Process -Filter "Name='verge-mihomo.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like '*clash_run*' }
}

function Get-Secret { if (Test-Path $sec) { (Get-Content $sec -Raw).Trim() } else { '' } }

switch ($Action) {
    'up' {
        if (Get-Inst) { "已在运行 (pid $((Get-Inst).ProcessId))"; break }
        if (-not (Test-Path $cfg)) { "缺少 $cfg"; exit 2 }
        Start-Process -FilePath $exe -ArgumentList '-d', $run, '-f', $cfg -WindowStyle Hidden `
            -RedirectStandardOutput (Join-Path $run 'out.log') `
            -RedirectStandardError  (Join-Path $run 'err.log')
        $ok = $false
        for ($i = 0; $i -lt 30; $i++) {
            Start-Sleep -Milliseconds 400
            try {
                $h = @{ Authorization = "Bearer $(Get-Secret)" }
                $v = Invoke-RestMethod 'http://127.0.0.1:9090/version' -Headers $h -TimeoutSec 2
                "已启动  $($v.version)   混合端口 7890   API 127.0.0.1:9090"
                "secret: $(Get-Secret)"
                $ok = $true; break
            } catch { }
        }
        if (-not $ok) { "启动失败，看 $run\err.log"; exit 3 }
    }
    'down' {
        $p = Get-Inst
        if (-not $p) { "未在运行"; break }
        $p | ForEach-Object { Stop-Process -Id $_.ProcessId -Force; "已停止 pid $($_.ProcessId)" }
        Start-Sleep -Milliseconds 800
        if (Get-Inst) { "仍有残留进程" } else { "端口 7890/9090 已释放" }
    }
    'status' {
        $p = Get-Inst
        if ($p) {
            "运行中  pid=$($p.ProcessId)"
            Get-NetTCPConnection -LocalPort 7890, 9090 -State Listen -ErrorAction SilentlyContinue |
                Select-Object LocalAddress, LocalPort | Format-Table -Auto
            try {
                $v = Invoke-RestMethod 'http://127.0.0.1:9090/version' -Headers @{ Authorization = "Bearer $(Get-Secret)" } -TimeoutSec 2
                "API: $($v.version)   当前出口组: $((Invoke-RestMethod 'http://127.0.0.1:9090/proxies/三毛机场2.0' -Headers @{ Authorization = "Bearer $(Get-Secret)" } -TimeoutSec 2).now)"
            } catch { 'API 无响应（secret 不匹配？）' }
        } else { "未在运行  →  .\clash_run.ps1 up" }
    }
}
