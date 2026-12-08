# 明早自动恢复采集
# 做三件事：重新启用三个任务 → 跑一轮列表批次 → 跑一轮 favcount
$ErrorActionPreference = 'Continue'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
Set-Location $PSScriptRoot

New-Item -ItemType Directory -Force -Path (Join-Path $PSScriptRoot 'logs') | Out-Null
$log = Join-Path $PSScriptRoot ("logs\wake-" + (Get-Date -Format 'yyyyMMdd-HHmm') + ".log")

"=== 自动恢复 $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ===" | Tee-Object -FilePath $log -Append

foreach ($t in 'eh_batch20', 'eh_favcount15', 'eh_stack_daily') {
    schtasks /Change /TN $t /ENABLE 2>&1 | Select-Object -First 1 | Tee-Object -FilePath $log -Append
}

& python -c "from proxy_pool import ensure_running; print('instance', ensure_running())" 2>&1 |
    Tee-Object -FilePath $log -Append

# 立刻跑一轮（不等下一个周期）
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'batch_crawl.ps1') *>&1 |
    Select-Object -Last 3 | Tee-Object -FilePath $log -Append

& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'favcount_batch.ps1') *>&1 |
    Select-Object -Last 3 | Tee-Object -FilePath $log -Append

"=== 恢复完成 ===" | Tee-Object -FilePath $log -Append
