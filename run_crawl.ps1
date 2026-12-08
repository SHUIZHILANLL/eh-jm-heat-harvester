# 静默冷却后的温和续跑（由计划任务触发）
# 关键：低速率 + 自适应降速，被封就停下等，不硬切节点
$ErrorActionPreference = 'Continue'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
Set-Location $PSScriptRoot

New-Item -ItemType Directory -Force -Path (Join-Path $PSScriptRoot 'logs') | Out-Null
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$log = Join-Path $PSScriptRoot "logs\crawl-gentle-$stamp.log"

"=== 温和续跑 $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ===" | Tee-Object -FilePath $log -Append

& python -c "from proxy_pool import ensure_running; print('instance', ensure_running())" 2>&1 |
    Tee-Object -FilePath $log -Append

# 先单次探测：确认至少一个出口能拿到正常首页
$ok = & python -c @"
import requests, re
BAN = re.compile(r'temporarily banned|excessive|banned due to', re.I)
for p in (7890, 7891, 7892, 7893, 7894, 7896, 7898):
    pr = {'http': f'http://127.0.0.1:{p}', 'https': f'http://127.0.0.1:{p}'}
    try:
        r = requests.get('https://e-hentai.org/', proxies=pr, timeout=20,
                         headers={'User-Agent': 'Mozilla/5.0'})
        if r.status_code == 200 and not BAN.search(r.text) and len(r.text) > 3000:
            print(p); break
    except Exception:
        pass
"@ 2>&1
"首个可用端口: $ok" | Tee-Object -FilePath $log -Append
if (-not $ok) { "所有出口仍在惩罚窗口，退出" | Tee-Object -FilePath $log -Append; exit 0 }

# 列表：rps 0.5（约 2 秒一页），自适应降速
"--- 列表温和爬取 (rps 0.5, 1500 游标) ---" | Tee-Object -FilePath $log -Append
& python -u (Join-Path $PSScriptRoot 'eh_crawler.py') --pages 1500 --max-detail 0 --rps 0.5 *>&1 |
    Select-Object -Last 8 | Tee-Object -FilePath $log -Append

# 新抓到的画廊补 favcount：单线程、0.8 rps
"--- 新数据补 favcount (单通道, 0.8 rps) ---" | Tee-Object -FilePath $log -Append
& python -u (Join-Path $PSScriptRoot 'backfill.py') --ports 7891,7892 --threads 1 --rps 0.8 *>&1 |
    Select-Object -Last 6 | Tee-Object -FilePath $log -Append

"=== 结束 $(Get-Date -Format 'HH:mm:ss') ===" | Tee-Object -FilePath $log -Append
