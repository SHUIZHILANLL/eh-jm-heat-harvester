# 低频 E-H 批处理（由计划任务每 20 分钟触发一次）
# 目的：不再连续高压爬，而是"小批量、间隔跑"，把封禁概率压到最低
# 单次：200 页 ≈ 5000 画廊，rps 0.3
$ErrorActionPreference = 'Continue'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
Set-Location $PSScriptRoot

New-Item -ItemType Directory -Force -Path (Join-Path $PSScriptRoot 'logs') | Out-Null
$log = Join-Path $PSScriptRoot ("logs\batch-" + (Get-Date -Format 'yyyyMMdd-HHmm') + ".log")

# 单请求探测：全被封就直接跳过这一轮，不发任何批量请求
$ok = & python -c @"
import requests, re
pat = re.compile(r'banned due to|temporarily banned|excessive request rate', re.I)
ok = []
for p in (7903, 7905, 7906, 7908, 7909, 7910, 7911, 7912, 7894, 7898):
    pr = {'http': f'http://127.0.0.1:{p}', 'https': f'http://127.0.0.1:{p}'}
    try:
        r = requests.get('https://e-hentai.org/', proxies=pr, timeout=10,
                         headers={'User-Agent': 'Mozilla/5.0'})
        if r.status_code == 200 and len(r.text) > 3000 and not pat.search(r.text):
            ok.append(str(p))
    except Exception:
        pass
print(','.join(ok))
"@ 2>&1
"$(Get-Date -Format 'HH:mm:ss') 可用端口: $ok" | Tee-Object -FilePath $log -Append
if (-not $ok) { "全部封禁，跳过本轮" | Tee-Object -FilePath $log -Append; exit 0 }

& python -u (Join-Path $PSScriptRoot 'eh_crawler.py') --pages 200 --max-detail 0 `
    --rps 0.3 --anon --static-ports $ok --top 1 *>&1 |
    Select-Object -Last 4 | Tee-Object -FilePath $log -Append
