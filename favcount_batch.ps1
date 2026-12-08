# 低频 favcount 批处理（每 15 分钟一次）
# 自动探测可用端口，只对未补收藏数的画廊发请求
$ErrorActionPreference = 'Continue'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
Set-Location $PSScriptRoot

New-Item -ItemType Directory -Force -Path (Join-Path $PSScriptRoot 'logs') | Out-Null
$log = Join-Path $PSScriptRoot ("logs\fav-" + (Get-Date -Format 'yyyyMMdd-HHmm') + ".log")

$pending = & python -c "import sqlite3;c=sqlite3.connect('eh.db');print(c.execute('select count(*) from gallery where detail_ts=0').fetchone()[0])" 2>&1
"$(Get-Date -Format 'HH:mm:ss') 待补 $pending" | Tee-Object -FilePath $log -Append
if ([int]$pending -le 0) { "无待补，跳过" | Tee-Object -FilePath $log -Append; exit 0 }

$ok = & python -c @"
import requests, re
pat = re.compile(r'banned due to|temporarily banned|excessive request rate', re.I)
ok = []
for p in (7906, 7908, 7909, 7910, 7911, 7912, 7903, 7905):
    pr = {'http': f'http://127.0.0.1:{p}', 'https': f'http://127.0.0.1:{p}'}
    try:
        r = requests.get('https://e-hentai.org/', proxies=pr, timeout=10,
                         headers={'User-Agent': 'Mozilla/5.0'})
        if r.status_code == 200 and len(r.text) > 3000 and not pat.search(r.text):
            ok.append(str(p))
    except Exception:
        pass
print(','.join(ok) or 'none')
"@ 2>&1
"可用端口: $ok" | Tee-Object -FilePath $log -Append
if ($ok -eq 'none' -or -not $ok) { "全部封禁，跳过" | Tee-Object -FilePath $log -Append; exit 0 }

& python -u (Join-Path $PSScriptRoot 'backfill.py') --ports $ok --threads 3 --rps 1.2 *>&1 |
    Select-Object -Last 3 | Tee-Object -FilePath $log -Append
