CFT="/Users/hatim/Library/Caches/ms-playwright/chromium-1223/chrome-mac-x64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
cd /Users/hatim/Desktop/alternance-scraper-main
for i in $(seq 1 40); do
  curl -s --max-time 5 http://localhost:9222/json/version >/dev/null 2>&1 || {
    pkill -f "Google Chrome for Testing" 2>/dev/null; lsof -ti :9222|xargs kill -9 2>/dev/null; sleep 3
    nohup "$CFT" --remote-debugging-port=9222 --user-data-dir="$(pwd)/.chromium-notion-setup" --disable-dev-shm-usage "about:blank" > .cft.log 2>&1 &
    sleep 8
  }
  .venv/bin/python apply_ft.py >> .ft_stream.log 2>&1
  grep -q "== RÉSUMÉ" .ft_stream.log && tail -1 .ft_stream.log | grep -q "RÉSUMÉ" && break
  # fini si plus rien à traiter
  .venv/bin/python -c "import json,os,requests; from dotenv import load_dotenv; load_dotenv('.env')" 2>/dev/null
  sleep 2
done
