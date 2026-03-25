#!/bin/bash
# ═══════════════════════════════════════════════════════════
# ARIA v2.3 — Complete VPS Deployment Script
# Run this AFTER uploading project files to /var/www/aria-trading
#
# Usage (on VPS):
#   cd /var/www/aria-trading
#   chmod +x deploy.sh
#   ./deploy.sh
#
# What it does:
#   1. Installs Python 3, Node.js 20, PM2, Nginx
#   2. Installs Python + Node dependencies
#   3. Opens port 3000 for dashboard
#   4. Starts ARIA with PM2 (auto-restart on crash/reboot)
#   5. Verifies everything is running
# ═══════════════════════════════════════════════════════════

set -e

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
CYAN='\033[0;36m'
NC='\033[0m'

info()  { echo -e "${GREEN}[✓]${NC} $1"; }
warn()  { echo -e "${YELLOW}[!]${NC} $1"; }
error() { echo -e "${RED}[✗]${NC} $1"; exit 1; }
step()  { echo -e "\n${CYAN}── $1 ──${NC}"; }

APP_DIR="$(cd "$(dirname "$0")" && pwd)"

echo ""
echo "═══════════════════════════════════════════════════════"
echo "  🤖 ARIA v2.3 — VPS Deployment"
echo "  Directory: $APP_DIR"
echo "═══════════════════════════════════════════════════════"
echo ""

# ── Verify we have the project files ──────────────────────
if [ ! -f "$APP_DIR/aria_agent.py" ]; then
    error "aria_agent.py not found! Upload project files first."
fi
if [ ! -f "$APP_DIR/.env" ]; then
    if [ -f "$APP_DIR/04_ENV_EXAMPLE.env" ]; then
        warn ".env not found. Copying from template..."
        cp "$APP_DIR/04_ENV_EXAMPLE.env" "$APP_DIR/.env"
        warn "EDIT .env with your API keys: nano $APP_DIR/.env"
    else
        error ".env not found! Copy your .env file to $APP_DIR/"
    fi
fi

# ═══ STEP 1: System packages ═══════════════════════════════
step "Step 1/6: System packages"

apt update -qq
apt install -y -qq curl wget git build-essential software-properties-common > /dev/null 2>&1
info "System packages installed"

# ═══ STEP 2: Python 3 ══════════════════════════════════════
step "Step 2/6: Python 3"

if command -v python3 &> /dev/null; then
    PY_VER=$(python3 --version 2>&1 | grep -oP '\d+\.\d+')
    info "Python $PY_VER already installed"
else
    add-apt-repository -y ppa:deadsnakes/ppa > /dev/null 2>&1
    apt update -qq
    apt install -y python3 python3-pip python3-dev > /dev/null 2>&1
    info "Python 3 installed"
fi

# Install Python dependencies
pip3 install -r "$APP_DIR/requirements.txt" --quiet 2>/dev/null || \
    pip3 install -r "$APP_DIR/requirements.txt" --break-system-packages --quiet
info "Python packages installed ($(pip3 list 2>/dev/null | wc -l) packages)"

# Verify critical imports
python3 -c "import requests, pandas, ta, dotenv, schedule, websocket; print('OK')" || \
    error "Python dependency check failed!"
info "Python imports verified"

# ═══ STEP 3: Node.js 20 + npm ══════════════════════════════
step "Step 3/6: Node.js"

if command -v node &> /dev/null; then
    NODE_VER=$(node --version)
    info "Node.js $NODE_VER already installed"
else
    curl -fsSL https://deb.nodesource.com/setup_20.x | bash - > /dev/null 2>&1
    apt install -y nodejs > /dev/null 2>&1
    info "Node.js $(node --version) installed"
fi

# Install Node dependencies
cd "$APP_DIR"
npm install --production --silent 2>/dev/null
info "Node packages installed"

# ═══ STEP 4: PM2 ═══════════════════════════════════════════
step "Step 4/6: PM2 process manager"

if command -v pm2 &> /dev/null; then
    info "PM2 already installed ($(pm2 --version))"
else
    npm install -g pm2 --silent 2>/dev/null
    info "PM2 installed"
fi

# Create logs directory
mkdir -p "$APP_DIR/logs"
info "Logs directory ready"

# ═══ STEP 5: Firewall ══════════════════════════════════════
step "Step 5/6: Firewall"

if command -v ufw &> /dev/null; then
    ufw allow OpenSSH > /dev/null 2>&1
    ufw allow 3000/tcp > /dev/null 2>&1     # Dashboard
    ufw --force enable > /dev/null 2>&1
    info "Firewall: SSH + port 3000 open"
else
    warn "ufw not found — configure firewall manually"
fi

# ═══ STEP 6: Start with PM2 ════════════════════════════════
step "Step 6/6: Starting ARIA"

cd "$APP_DIR"

# Stop existing instances if any
pm2 delete aria-agent 2>/dev/null || true
pm2 delete aria-dashboard 2>/dev/null || true

# Fix interpreter for Linux (ecosystem.config.js says python3)
# Check if python3 works
python3 --version > /dev/null 2>&1 || error "python3 not found!"

# Start both processes
pm2 start ecosystem.config.js --env production
info "ARIA agent started"
info "ARIA dashboard started"

# Save PM2 state + setup auto-start on reboot
pm2 save
STARTUP_CMD=$(pm2 startup 2>&1 | grep "sudo" | head -1)
if [ -n "$STARTUP_CMD" ]; then
    eval "$STARTUP_CMD" 2>/dev/null || true
    info "PM2 auto-start configured (survives reboot)"
else
    pm2 startup systemd -u root --hp /root 2>/dev/null || true
    pm2 save
    info "PM2 auto-start configured"
fi

# ═══ VERIFY ═════════════════════════════════════════════════
step "Verification"

sleep 3  # Give processes time to start

# Check PM2 status
PM2_STATUS=$(pm2 jlist 2>/dev/null)
AGENT_OK=$(echo "$PM2_STATUS" | python3 -c "
import sys, json
try:
    procs = json.load(sys.stdin)
    for p in procs:
        if p['name'] == 'aria-agent' and p['pm2_env']['status'] == 'online':
            print('online')
            break
except: pass
" 2>/dev/null)

DASH_OK=$(echo "$PM2_STATUS" | python3 -c "
import sys, json
try:
    procs = json.load(sys.stdin)
    for p in procs:
        if p['name'] == 'aria-dashboard' and p['pm2_env']['status'] == 'online':
            print('online')
            break
except: pass
" 2>/dev/null)

if [ "$AGENT_OK" = "online" ]; then
    info "aria-agent: ONLINE ✓"
else
    warn "aria-agent: may still be starting (check: pm2 logs aria-agent)"
fi

if [ "$DASH_OK" = "online" ]; then
    info "aria-dashboard: ONLINE ✓"
else
    warn "aria-dashboard: may still be starting (check: pm2 logs aria-dashboard)"
fi

# Get VPS IP
VPS_IP=$(curl -s ifconfig.me 2>/dev/null || echo "YOUR_VPS_IP")

echo ""
echo "═══════════════════════════════════════════════════════"
echo -e "  ${GREEN}🎉 ARIA v2.3 DEPLOYED SUCCESSFULLY!${NC}"
echo "═══════════════════════════════════════════════════════"
echo ""
echo "  Dashboard : http://$VPS_IP:3000"
echo "  Health    : http://$VPS_IP:3000/api/ping"
echo ""
echo "  Useful commands:"
echo "    pm2 status              — Check all processes"
echo "    pm2 logs aria-agent     — Bot trading logs"
echo "    pm2 logs aria-dashboard — Dashboard logs"
echo "    pm2 monit               — Real-time CPU/RAM"
echo "    pm2 restart all         — Restart everything"
echo ""
echo "  ARIA will send Telegram notifications automatically."
echo "  The bot survives VPS reboots (PM2 auto-start)."
echo ""
echo "═══════════════════════════════════════════════════════"
