# 封禁惩罚期过后的保守恢复（由计划任务触发）
# 依据实测：这批 IP 合计只能承受约 2 请求/秒，超了全池被封。
# 所以列表 1 条分片 × 0.4 rps（≈0.8 请求/秒）+ favcount 2 端口 × 4 线程（≈1.2 请求/秒）
$ErrorActionPreference = 'Continue'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
Set-Location $PSScriptRoot

New-Item -ItemType Directory -Force -Path (Join-Path $PSScriptRoot 'logs') | Out-Null
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$log = Join-Path $PSScriptRoot "logs\resume-$stamp.log"

"=== 保守恢复 $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ===" | Tee-Object -FilePath $log -Append

& python -c "from proxy_pool import ensure_running; print('instance', ensure_running())" 2>&1 |
    Tee-Object -FilePath $log -Append

# 单请求探测：全部仍被封就不启动
$ok = & python -c @"
import requests, re
pat = re.compile(r'banned due to|temporarily banned|excessive request rate', re.I)
ok = []
for p in (7890, 7892, 7893, 7894, 7896, 7898):
    pr = {'http': f'http://127.0.0.1:{p}', 'https': f'http://127.0.0.1:{p}'}
    try:
        r = requests.get('https://e-hentai.org/', proxies=pr, timeout=15,
                         headers={'User-Agent': 'Mozilla/5.0'})
        if r.status_code == 200 and len(r.text) > 3000 and not pat.search(r.text):
            ok.append(str(p))
    except Exception:
        pass
print(','.join(ok))
"@ 2>&1
"可用端口: $ok" | Tee-Object -FilePath $log -Append
if (-not $ok) {
    "所有出口仍在封禁期，本次不启动" | Tee-Object -FilePath $log -Append
    exit 0
}

# 用可用端口起 favcount，列表只留一条分片
$ports = ($ok -split ',') | Where-Object { $_ -ne '7890' } | Select-Object -First 2
if (-not $ports) { $ports = @('7892', '7893') }
$portArg = ($ports -join ',')

"--- 启动 supervise：列表 rps 0.4 / favcount $portArg × 4 线程 ---" | Tee-Object -FilePath $log -Append
& python -u (Join-Path $PSScriptRoot 'supervise.py') --rounds 80 --crawl-pages 500 `
    --rps 0.4 --ports $portArg --threads 4 --backfill-rps 1.2 *>&1 |
    Tee-Object -FilePath $log -Append

"=== 结束 $(Get-Date -Format 'HH:mm:ss') ===" | Tee-Object -FilePath $log -Append
