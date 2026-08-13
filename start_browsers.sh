#!/usr/bin/env bash
# start_browsers.sh — Initialise toutes les sessions playwright-cli.
#
# Architecture : un Chrome DebugProfile visible par agent.
#   - Onglet 1 : session WTTJ  (playwright-cli -s=<agent>-wttj attach --cdp)
#   - Onglet 2 : session HelloWork (playwright-cli -s=<agent>-hellowork attach --cdp + tab-new)
#
# Usage:
#   bash start_browsers.sh          # démarre tout
#   bash start_browsers.sh codex    # raccourci pour bash start_browsers.sh all codex
#   bash start_browsers.sh claude   # raccourci pour bash start_browsers.sh all claude
#   bash start_browsers.sh wttj     # WTTJ uniquement (Chrome déjà lancé)
#   bash start_browsers.sh hellowork # HelloWork uniquement (Chrome déjà lancé)
#   bash start_browsers.sh save     # sauvegarde les sessions
#
# RÈGLES CRITIQUES (WTTJ + HelloWork) :
#   JAMAIS `playwright-cli -s=<agent>-wttj open <url>`
#   JAMAIS `playwright-cli -s=<agent>-hellowork open <url>`
#   Toujours naviguer via run-code : playwright-cli -s=SESSION run-code "async page => { await page.goto('<url>') }"

set -euo pipefail

# All process boundaries use UTF-8. PowerShell exports the same values through
# WSLENV; these defaults also protect direct Bash/WSL launches.
export LANG="${LANG:-C.UTF-8}"
export LC_ALL="${LC_ALL:-C.UTF-8}"
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8

export NVM_DIR="$HOME/.nvm"

if [ -s "$NVM_DIR/nvm.sh" ]; then
    . "$NVM_DIR/nvm.sh"
    nvm use 20 >/dev/null
fi

SESSION="${1:-all}"
AGENT_ARG="${2:-${APPLY_AGENT:-}}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# Chrome executable — surchargeable via $CHROME_EXE
CHROME_EXE="${CHROME_EXE:-C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe}"

# Profil Chrome dédié au scraper (séparé du Chrome perso de l'utilisateur).
# Surchargeable via $BASE_DEBUG_PROFILE. Par défaut : %LOCALAPPDATA% sous Windows,
# ~/.cache/chrome-debug-profile ailleurs.
if [ -z "${BASE_DEBUG_PROFILE:-}" ]; then
  if [ -n "${LOCALAPPDATA:-}" ]; then
    BASE_DEBUG_PROFILE="${LOCALAPPDATA}\\Google\\Chrome\\DebugProfile"
  elif [ -n "${USERPROFILE:-}" ]; then
    BASE_DEBUG_PROFILE="${USERPROFILE}\\AppData\\Local\\Google\\Chrome\\DebugProfile"
  else
    BASE_DEBUG_PROFILE="${HOME}/.cache/chrome-debug-profile"
  fi
fi

case "$SESSION" in
  wttj|hellowork|save|all) ;;
  *)
    if [ -z "$AGENT_ARG" ]; then
      AGENT_ARG="$SESSION"
      SESSION="all"
    fi
    ;;
esac

if [ -z "$AGENT_ARG" ]; then
  if [ -n "${CODEX_SHELL:-}" ] || [ -n "${CODEX_THREAD_ID:-}" ]; then
    AGENT_ARG="codex"
  elif [ -n "${CLAUDE_CODE:-}" ] || [ -n "${CLAUDECODE:-}" ] || [ -n "${ANTHROPIC_CLAUDE_CODE:-}" ]; then
    AGENT_ARG="claude"
  else
    AGENT_ARG="solo"
  fi
fi

AGENT="$(echo "$AGENT_ARG" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9_-]+/-/g; s/^-+//; s/-+$//')"
[ -n "$AGENT" ] || AGENT="solo"

resolve_cdp_port() {
  case "$1" in
    solo) echo 9222 ;;
    codex) echo 9224 ;;
    claude) echo 9225 ;;
    *)
      local checksum port
      checksum="$(printf '%s' "$1" | cksum | awk '{print $1}')"
      port=$((9300 + (checksum % 500)))
      echo "$port"
      ;;
  esac
}

port_in_use() {
  local port="$1"
  powershell.exe -NoProfile -Command "
    try {
      \$client = New-Object System.Net.Sockets.TcpClient
      \$client.Connect('127.0.0.1', $port)
      \$client.Close()
      exit 0
    } catch {
      exit 1
    }
  " >/dev/null 2>&1
}

case "$AGENT" in
  solo)
    SESSION_PREFIX=""
    DEBUG_PROFILE="$BASE_DEBUG_PROFILE"
    ;;
  *)
    SESSION_PREFIX="${AGENT}-"
    DEBUG_PROFILE="${BASE_DEBUG_PROFILE}-${AGENT}"
    ;;
esac

if [ -z "${CDP_PORT:-}" ]; then
  if [ "$AGENT" = "solo" ] || [ "$AGENT" = "codex" ] || [ "$AGENT" = "claude" ]; then
    CDP_PORT="$(resolve_cdp_port "$AGENT")"
  else
    CDP_PORT="$(resolve_cdp_port "$AGENT")"
    while port_in_use "$CDP_PORT"; do
      CDP_PORT=$((CDP_PORT + 1))
      if [ "$CDP_PORT" -ge 9800 ]; then
        CDP_PORT=9300
      fi
    done
  fi
fi

WINDOWS_HOST=$(ip route | awk '/default/ {print $3}')
CDP_URL="http://${WINDOWS_HOST}:19224"
WTTJ_SESSION="${SESSION_PREFIX}wttj"
HELLOWORK_SESSION="${SESSION_PREFIX}hellowork"
WORKDAY_SESSION="${SESSION_PREFIX}workday"
SUCCESSFACTORS_SESSION="${SESSION_PREFIX}successfactors"

auth_load_path() {
  local name="$1"
  local agent_path="$SCRIPT_DIR/spotter/auth/${name}-${AGENT}.json"
  local base_path="$SCRIPT_DIR/spotter/auth/${name}.json"
  if [ "$AGENT" != "solo" ] && [ -f "$agent_path" ]; then
    echo "$agent_path"
  else
    echo "$base_path"
  fi
}

auth_save_path() {
  local name="$1"
  if [ "$AGENT" = "solo" ]; then
    echo "$SCRIPT_DIR/spotter/auth/${name}.json"
  else
    echo "$SCRIPT_DIR/spotter/auth/${name}-${AGENT}.json"
  fi
}

# ─── Fermer les sessions playwright-cli existantes ────────────────────────────
close_sessions() {
  echo "[setup] Fermeture des sessions playwright-cli (${AGENT})..."
  playwright-cli -s="$WTTJ_SESSION" close 2>/dev/null || true
  playwright-cli -s="$HELLOWORK_SESSION" close 2>/dev/null || true
  playwright-cli -s="$WORKDAY_SESSION" close 2>/dev/null || true
  playwright-cli -s="$SUCCESSFACTORS_SESSION" close 2>/dev/null || true
}

ensure_agent_profile() {
  if [ "$AGENT" = "solo" ]; then
    return 0
  fi

  powershell.exe -Command "
    if (-not (Test-Path -LiteralPath '$DEBUG_PROFILE')) {
      if (Test-Path -LiteralPath '$BASE_DEBUG_PROFILE') {
        Copy-Item -LiteralPath '$BASE_DEBUG_PROFILE' -Destination '$DEBUG_PROFILE' -Recurse -Force -ErrorAction SilentlyContinue
      }
      if (-not (Test-Path -LiteralPath '$DEBUG_PROFILE')) {
        New-Item -ItemType Directory -Path '$DEBUG_PROFILE' -Force | Out-Null
      }
      Get-ChildItem -LiteralPath '$DEBUG_PROFILE' -Force -Filter 'Singleton*' -ErrorAction SilentlyContinue |
        Remove-Item -Force -ErrorAction SilentlyContinue
    }
  " 2>/dev/null || true
}

# ─── Lancer Chrome DebugProfile (fenêtre unique visible) ─────────────────────
launch_chrome() {
  ensure_agent_profile
  echo "[chrome] Fermeture du Chrome DebugProfile existant (${AGENT}, port ${CDP_PORT})..."
  powershell.exe -Command "
    Get-WmiObject Win32_Process -Filter \"name='chrome.exe'\" |
    Where-Object { \$_.CommandLine -like '*$DEBUG_PROFILE*' -or \$_.CommandLine -like '*remote-debugging-port=$CDP_PORT*' } |
    ForEach-Object { Stop-Process -Id \$_.ProcessId -Force -ErrorAction SilentlyContinue }
  " 2>/dev/null || true

  sleep 2

  echo "[chrome] Lancement Chrome DebugProfile (fenêtre unique)..."
  powershell.exe -Command "
    Start-Process '$CHROME_EXE' \
      -ArgumentList '--remote-debugging-port=$CDP_PORT',
                    '--no-first-run','--disable-extensions',
                    '--no-restore-last-session','--restore-last-session=false',
                    '--user-data-dir=$DEBUG_PROFILE','about:blank'
  " 2>/dev/null

  echo "[chrome] Attente démarrage Chrome..."
  # WINDOWS_HOST=$(ip route | awk '/default/ {print $3}')
  # CDP_URL="http://${WINDOWS_HOST}:19224"
  for i in $(seq 1 15); do
    sleep 1
    if curl -s "$CDP_URL/json/version" > /dev/null 2>&1; then
      echo "[chrome] ✓ Chrome CDP prêt (${i}s)"
      return 0
    fi
  done

  echo "[chrome] ERREUR : Chrome CDP non disponible après 15s" >&2
  exit 1
}

# ─── Session WTTJ (onglet 1 — onglet courant au lancement) ───────────────────
start_wttj() {
  echo "[wttj] Attachement CDP (onglet 1)..."
  playwright-cli -s="$WTTJ_SESSION" attach --cdp "$CDP_URL" > /dev/null 2>&1

  # Charger les cookies WTTJ dans Chrome DebugProfile
  WTTJ_AUTH_FILE="$(auth_load_path wttj)"

  if [ -f "$WTTJ_AUTH_FILE" ]; then
      playwright-cli -s="$WTTJ_SESSION" state-load "$WTTJ_AUTH_FILE"
  else
      echo "[wttj] Aucun état de connexion sauvegardé — connexion manuelle requise au premier lancement"
  fi

  # Naviguer vers WTTJ (via run-code — jamais open)
  playwright-cli -s="$WTTJ_SESSION" run-code \
    "async page => { await page.goto('https://www.welcometothejungle.com/fr', {waitUntil:'domcontentloaded',timeout:15000}); await page.waitForTimeout(1500); }" \
    > /dev/null 2>&1

  # Sentinel pour détecter qu'on est bien connecté : nom ou email du candidat
  # (dérivé de .env via $LOGIN_SENTINEL ou config.CANDIDATE_*). Sans sentinel
  # configuré, on ne fait pas le check et on assume que state-load a marché.
  LOGIN_SENTINEL="${LOGIN_SENTINEL:-${CANDIDATE_FULL_NAME:-${CANDIDATE_EMAIL:-}}}"

  if [ -n "$LOGIN_SENTINEL" ]; then
    LOGGED_IN=$(playwright-cli -s="$WTTJ_SESSION" snapshot 2>/dev/null | grep -c "$LOGIN_SENTINEL" || true)
    if [ "$LOGGED_IN" -eq "0" ]; then
      echo "[wttj] Auth expirée → reload et retry..."
      playwright-cli -s="$WTTJ_SESSION" run-code \
        "async page => { await page.reload(); await page.waitForTimeout(2000); }" \
        > /dev/null 2>&1
      LOGGED_IN=$(playwright-cli -s="$WTTJ_SESSION" snapshot 2>/dev/null | grep -c "$LOGIN_SENTINEL" || true)
    fi
  else
    LOGGED_IN=1
    echo "[wttj] (LOGIN_SENTINEL non défini — skip check de connexion)"
  fi

  if [ "$LOGGED_IN" -eq "0" ]; then
    echo "[wttj] ⚠  Non connecté — vérifier manuellement dans Chrome"
  fi

  # Sauvegarder état frais
  mkdir -p "$SCRIPT_DIR/spotter/auth"
  playwright-cli -s="$WTTJ_SESSION" state-save "$(auth_save_path wttj)" > /dev/null 2>&1
  echo "[wttj] ✓ Session WTTJ prête (CDP, onglet 1)"
}

# ─── Session HelloWork (onglet 2 — tab-new dans le même Chrome) ──────────────
start_hellowork() {
  echo "[hellowork] Attachement CDP (onglet 2)..."
  playwright-cli -s="$HELLOWORK_SESSION" attach --cdp "$CDP_URL" > /dev/null 2>&1

  # Ouvrir un 2ème onglet pour HelloWork (garder WTTJ sur onglet 1)
  playwright-cli -s="$HELLOWORK_SESSION" tab-new "https://www.hellowork.com/fr-fr/" > /dev/null 2>&1 || \
    playwright-cli -s="$HELLOWORK_SESSION" run-code \
      "async page => { await page.goto('https://www.hellowork.com/fr-fr/', {waitUntil:'domcontentloaded',timeout:15000}); }" \
      > /dev/null 2>&1

  sleep 1

  # Charger les cookies HelloWork
  HELLOWORK_AUTH_FILE="$(auth_load_path hellowork)"

  if [ -f "$HELLOWORK_AUTH_FILE" ]; then
      playwright-cli -s="$HELLOWORK_SESSION" state-load "$HELLOWORK_AUTH_FILE"
  else
      echo "[hellowork] Aucun état de connexion sauvegardé — connexion manuelle requise au premier lancement"
  fi

  playwright-cli -s="$HELLOWORK_SESSION" run-code \
    "async page => { await page.reload(); await page.waitForTimeout(1500); }" \
    > /dev/null 2>&1

  # Sentinel pour détecter la connexion (cf. start_wttj). Sans sentinel : skip.
  LOGIN_SENTINEL="${LOGIN_SENTINEL:-${CANDIDATE_FULL_NAME:-${CANDIDATE_EMAIL:-}}}"

  if [ -n "$LOGIN_SENTINEL" ]; then
    LOGGED_IN=$(playwright-cli -s="$HELLOWORK_SESSION" snapshot 2>/dev/null | grep -c "$LOGIN_SENTINEL" || true)
    if [ "$LOGGED_IN" -eq "0" ]; then
      echo "[hellowork] ⚠  Non connecté — vérifier manuellement dans Chrome"
    fi
  fi

  # Sauvegarder état frais
  mkdir -p "$SCRIPT_DIR/spotter/auth"
  playwright-cli -s="$HELLOWORK_SESSION" state-save "$(auth_save_path hellowork)" > /dev/null 2>&1
  echo "[hellowork] ✓ Session HelloWork prête (CDP, onglet 2)"
  echo ""
  echo "  ⚠  Pour naviguer sur HelloWork :"
  echo "     playwright-cli -s=$HELLOWORK_SESSION run-code \"async page => { await page.goto('<url>') }\""
}

# ─── save_sessions ────────────────────────────────────────────────────────────
save_sessions() {
  echo "[save] Sauvegarde des sessions..."
  playwright-cli -s="$WTTJ_SESSION" state-save "$(auth_save_path wttj)" > /dev/null 2>&1 && \
    echo "[save] ✓ wttj.json mis à jour" || true
  playwright-cli -s="$HELLOWORK_SESSION" state-save "$(auth_save_path hellowork)" > /dev/null 2>&1 && \
    echo "[save] ✓ hellowork.json mis à jour" || true
}

# ─── Lancement selon argument ─────────────────────────────────────────────────
case "$SESSION" in
  wttj)
    start_wttj
    ;;
  hellowork)
    start_hellowork
    ;;
  save)
    save_sessions
    ;;
  all)
    close_sessions
    echo ""
    launch_chrome
    echo ""
    start_wttj
    echo ""
    start_hellowork
    echo ""
    # Pré-attacher workday + successfactors au même Chrome (sans tab-new — juste prêt pour tab-new plus tard)
    playwright-cli -s="$WORKDAY_SESSION" attach --cdp "$CDP_URL" > /dev/null 2>&1 && \
      echo "[workday] ✓ Session Workday prête (CDP, tab-new au besoin)" || true
    playwright-cli -s="$SUCCESSFACTORS_SESSION" attach --cdp "$CDP_URL" > /dev/null 2>&1 && \
      echo "[successfactors] ✓ Session SuccessFactors prête (CDP, tab-new au besoin)" || true
    echo ""
    echo "[setup] ✓ Chrome visible dédié à l'agent — WTTJ (onglet 1) + HelloWork (onglet 2)"
    echo "         Workday + SuccessFactors utilisent tab-new dans ce même Chrome"
    echo "         Onglets du Chrome principal préservés (DebugProfile séparé)"
    ;;
  *)
    echo "Usage: bash start_browsers.sh [wttj|hellowork|all|save|codex|claude|<custom-agent>]"
    exit 1
    ;;
esac
