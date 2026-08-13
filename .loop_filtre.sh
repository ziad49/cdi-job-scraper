CFT="/Users/hatim/Library/Caches/ms-playwright/chromium-1223/chrome-mac-x64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
cd /Users/hatim/Desktop/alternance-scraper-main
for i in $(seq 1 25); do
  # Chrome up ?
  curl -s --max-time 5 http://localhost:9222/json/version >/dev/null 2>&1 || {
    pkill -f "Google Chrome for Testing" 2>/dev/null; lsof -ti :9222 2>/dev/null | xargs kill -9 2>/dev/null; sleep 3
    nohup "$CFT" --remote-debugging-port=9222 --user-data-dir="$(pwd)/.chromium-notion-setup" --disable-dev-shm-usage "about:blank" > .cft.log 2>&1 &
    sleep 8
  }
  OUT=$(.venv/bin/python filtre_niveau.py 2>&1)
  echo "=== iter $i ==="; echo "$OUT" | grep -E "À vérifier|Retirées|Chrome fermé" | tail -3
  # fini ?
  echo "$OUT" | grep -q "À vérifier : 0" && { echo "TERMINÉ"; break; }
  # si le script s'est terminé normalement (a tout traité) -> stop
  echo "$OUT" | grep -q "== Retirées" && REM=$(echo "$OUT"|grep -oE "Retirées \(Expirée\) : [0-9]+"|grep -oE "[0-9]+") 
  sleep 2
done
