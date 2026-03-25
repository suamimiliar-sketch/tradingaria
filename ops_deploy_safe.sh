#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-/var/www/aria-trading}"
RELEASE_TAG="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_DIR="$APP_DIR/backups/$RELEASE_TAG"
SMOKE_URL="${SMOKE_URL:-http://127.0.0.1:3000/api/ping}"

echo "[safe-deploy] app=$APP_DIR tag=$RELEASE_TAG"
mkdir -p "$BACKUP_DIR"

cp -a "$APP_DIR/aria_agent.py" "$BACKUP_DIR/aria_agent.py"
cp -a "$APP_DIR/aria_market.py" "$BACKUP_DIR/aria_market.py"
cp -a "$APP_DIR/aria_risk.py" "$BACKUP_DIR/aria_risk.py"
cp -a "$APP_DIR/ecosystem.config.js" "$BACKUP_DIR/ecosystem.config.js"
cp -a "$APP_DIR/server.js" "$BACKUP_DIR/server.js"
echo "[safe-deploy] backup created at $BACKUP_DIR"

echo "[safe-deploy] stage checks: python syntax"
python3 -m py_compile \
  "$APP_DIR/aria_agent.py" \
  "$APP_DIR/aria_market.py" \
  "$APP_DIR/aria_risk.py" \
  "$APP_DIR/aria_watchdog.py"

echo "[safe-deploy] restart stack"
cd "$APP_DIR"
pm2 start ecosystem.config.js --update-env
pm2 save
sleep 3

echo "[safe-deploy] smoke checks"
if ! curl -fsS "$SMOKE_URL" >/dev/null; then
  echo "[safe-deploy] smoke failed, rolling back"
  cp -a "$BACKUP_DIR/aria_agent.py" "$APP_DIR/aria_agent.py"
  cp -a "$BACKUP_DIR/aria_market.py" "$APP_DIR/aria_market.py"
  cp -a "$BACKUP_DIR/aria_risk.py" "$APP_DIR/aria_risk.py"
  cp -a "$BACKUP_DIR/ecosystem.config.js" "$APP_DIR/ecosystem.config.js"
  cp -a "$BACKUP_DIR/server.js" "$APP_DIR/server.js"
  pm2 start ecosystem.config.js --update-env
  pm2 save
  exit 1
fi

echo "[safe-deploy] done"
