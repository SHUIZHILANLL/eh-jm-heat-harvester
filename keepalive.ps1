# 保活脚本：确保 monitor.py 与 dashboard.py 在跑（每 5 分钟由计划任务调用）
$ErrorActionPreference = 'Continue'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
Set-Location $PSScriptRoot

New-Item -ItemType Directory -Force -Path (Join-Path $PSScriptRoot 'logs') | Out-Null
$log = Join-Path $PSScriptRoot 'logs\keepalive.log'
function Say($m) {
    $line = "$(Get-Date -Format 'MM-dd HH:mm:ss') $m"
    Add-Content -Path $log -Value $line -Encoding utf8
}

# 1) 仪表盘：8770 不监听就拉起
$dash = Test-NetConnection -ComputerName 127.0.0.1 -Port 8770 -InformationLevel Quiet -WarningAction SilentlyContinue
if (-not $dash) {
    Start-Process -FilePath "python" -ArgumentList "-u", "dashboard.py", "--port", "8770" `
        -WorkingDirectory $PSScriptRoot -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $PSScriptRoot 'logs\dashboard.out.log') `
        -RedirectStandardError (Join-Path $PSScriptRoot 'logs\dashboard.err.log')
    Say "拉起 dashboard"
}

# 2) 监控：没有 monitor.py 进程就拉起（它内部有单实例/文件锁）
$mon = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -match 'monitor\.py' }
if (-not $mon) {
    Start-Process -FilePath "python" -ArgumentList "-u", "monitor.py", "--interval", "30", "--stats-every", "10" `
        -WorkingDirectory $PSScriptRoot -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $PSScriptRoot 'logs\monitor.out.log') `
        -RedirectStandardError (Join-Path $PSScriptRoot 'logs\monitor.err.log')
    Say "拉起 monitor"
}

# 3) 代理实例：四个 API 都不通就调用 start_instances.py
$alive = 0
foreach ($p in 9090, 9091, 9092, 9093) {
    if (Test-NetConnection -ComputerName 127.0.0.1 -Port $p -InformationLevel Quiet -WarningAction SilentlyContinue) { $alive++ }
}
if ($alive -lt 2) {
    & python (Join-Path $PSScriptRoot 'start_instances.py') 2>&1 | Out-Null
    Say "拉起代理实例（可用 API 数 $alive）"
}
