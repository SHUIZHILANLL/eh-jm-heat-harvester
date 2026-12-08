# 每日快照任务启动器（供 Windows 计划任务调用）
#   .\run_daily.ps1                 标准每日运行
#   .\run_daily.ps1 --refresh-days 7 --limit 300   透传参数给 daily.py
param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Args = @())

$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
Set-Location $PSScriptRoot

New-Item -ItemType Directory -Force -Path (Join-Path $PSScriptRoot 'logs') | Out-Null
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$runner = Join-Path $PSScriptRoot "logs\runner-$stamp.log"

"=== run_daily $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') args=$($Args -join ' ') ===" | Tee-Object -FilePath $runner

# 实例没起就先起（用 Python Popen，比 clash_run.ps1 的 Start-Process+重定向更可靠，不会挂住）
& python -c "from proxy_pool import ensure_running,sys; sys.exit(0 if ensure_running() else 1)" 2>&1 |
    Tee-Object -FilePath $runner -Append

& python -u (Join-Path $PSScriptRoot 'daily.py') @Args 2>&1 | Tee-Object -FilePath $runner -Append
$code = $LASTEXITCODE
"=== 退出码 $code ===" | Tee-Object -FilePath $runner -Append
exit $code
