# 封禁冷却后的保守续跑（由计划任务在冷却结束时触发）
# 参数刻意压低：单线程、低 rps、只用探测得到的可用端口
$ErrorActionPreference = 'Continue'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
Set-Location $PSScriptRoot

New-Item -ItemType Directory -Force -Path (Join-Path $PSScriptRoot 'logs') | Out-Null
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$log = Join-Path $PSScriptRoot "logs\resume-$stamp.log"

function Say($m) { $m | Tee-Object -FilePath $log -Append }

Say "=== 保守续跑 $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ==="
& python -c "from proxy_pool import ensure_running; print('instance', ensure_running())" 2>&1 | Tee-Object -FilePath $log -Append

# 1) 先探测还有哪些出口没被封
Say "--- 端口封禁探测 ---"
& python -c @"
import requests, re
BAN = re.compile(r'temporarily banned|excessive pageloads', re.I)
ok = []
for p in (7890, 7891, 7892, 7893, 7894, 7896, 7898):
    pr = {'http': f'http://127.0.0.1:{p}', 'https': f'http://127.0.0.1:{p}'}
    try:
        r = requests.get('https://e-hentai.org/', proxies=pr, timeout=20,
                         headers={'User-Agent': 'Mozilla/5.0'})
        st = 'BANNED' if BAN.search(r.text) else ('OK' if r.status_code == 200 else f'HTTP{r.status_code}')
    except Exception as e:
        st = 'FAIL'
    print(f'  {p}: {st}')
    if st == 'OK':
        ok.append(str(p))
print('可用端口:', ','.join(ok) if ok else '无')
open('logs/ok_ports.txt', 'w').write(','.join(ok))
"@ 2>&1 | Tee-Object -FilePath $log -Append

$ports = (Get-Content (Join-Path $PSScriptRoot 'logs\ok_ports.txt') -ErrorAction SilentlyContinue)
if (-not $ports) { Say "所有出口仍在封禁，放弃本次续跑"; exit 0 }

# 2) 保守列表爬取（只跑 300 页，rps 1.0）
Say "--- 列表爬取 300 页 (rps 1.0) ---"
& python -u (Join-Path $PSScriptRoot 'eh_crawler.py') --pages 300 --max-detail 0 --rps 1.0 *>&1 |
    Select-Object -Last 5 | Tee-Object -FilePath $log -Append

# 3) 保守 favcount（单线程、0.7 rps、只用可用端口）
Say "--- favcount 补采 (ports=$ports, threads=1, rps=0.7) ---"
& python -u (Join-Path $PSScriptRoot 'backfill.py') --ports $ports --threads 1 --rps 0.7 *>&1 |
    Select-Object -Last 6 | Tee-Object -FilePath $log -Append

Say "=== 续跑结束 $(Get-Date -Format 'HH:mm:ss') ==="
