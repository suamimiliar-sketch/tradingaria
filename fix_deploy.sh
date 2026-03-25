#!/bin/bash
# ARIA Bot Fix & BTC Monitor Deploy Script
# Run on VPS: bash /tmp/fix_deploy.sh

cd /var/www/aria-trading

echo "=== ARIA Bot Fix Script ==="
echo "$(date)"

# 1. Backup .env
cp .env .env.backup.$(date +%Y%m%d%H%M)
echo "[1/6] .env backed up"

# 2. Update .env settings for optimized trading
# Update TOTAL_CAPITAL to actual deposited amount
sed -i 's/^TOTAL_CAPITAL_IDR=.*/TOTAL_CAPITAL_IDR=1000000/' .env

# Increase risk per trade for bigger positions (fewer but larger)
sed -i 's/^RISK_PCT_PER_TRADE=.*/RISK_PCT_PER_TRADE=8/' .env

# Enable scale-in for DCA on dips
sed -i 's/^SCALE_IN_ENABLED=.*/SCALE_IN_ENABLED=true/' .env

# Faster scan interval during volatile market
sed -i 's/^SCAN_INTERVAL_MINUTES=.*/SCAN_INTERVAL_MINUTES=10/' .env

# Add new config if not exists
grep -q 'MAX_POSITIONS' .env || echo 'MAX_POSITIONS=6' >> .env
grep -q 'MAX_DAILY_TRADES' .env || echo 'MAX_DAILY_TRADES=8' >> .env
grep -q 'MIN_TRADE_IDR' .env || echo 'MIN_TRADE_IDR=50000' >> .env
grep -q 'COIN_WHITELIST' .env || echo 'COIN_WHITELIST=BTC,ETH,SOL,TRX,XRP,DOGE,DOT,LINK' >> .env
grep -q 'TAKE_PROFIT_PCT' .env || echo 'TAKE_PROFIT_PCT=5.0' >> .env
grep -q 'STOP_LOSS_PCT' .env || echo 'STOP_LOSS_PCT=7.0' >> .env
grep -q 'TRAILING_STOP_ENABLED' .env || echo 'TRAILING_STOP_ENABLED=true' >> .env
grep -q 'BTC_MONITOR_ENABLED' .env || echo 'BTC_MONITOR_ENABLED=true' >> .env

echo "[2/6] .env updated"
echo "  - TOTAL_CAPITAL=1000000"
echo "  - RISK_PCT=8%"
echo "  - MAX_POSITIONS=6"
echo "  - MAX_DAILY_TRADES=8"
echo "  - MIN_TRADE=50000 IDR"
echo "  - COIN_WHITELIST=BTC,ETH,SOL,TRX,XRP,DOGE,DOT,LINK"
echo "  - TAKE_PROFIT=5%, STOP_LOSS=7%"

# 3. Verify .env
echo "[3/6] Verifying .env..."
grep -E 'TOTAL_CAPITAL|RISK_PCT|MAX_POS|MAX_DAILY|MIN_TRADE|COIN_WHITE|TAKE_PROFIT|STOP_LOSS|TRAILING|SCALE_IN|SCAN_INTERVAL' .env

# 4. Add btc_monitor to PM2
echo "[4/6] Setting up BTC Monitor in PM2..."
pm2 delete aria-btc-monitor 2>/dev/null
pm2 start aria_btc_monitor.py --name aria-btc-monitor --interpreter python3 --cwd /var/www/aria-trading
echo "BTC Monitor started"

# 5. Restart agent with new config
echo "[5/6] Restarting aria-agent..."
pm2 restart aria-agent
sleep 3

# 6. Save PM2 config
pm2 save
echo "[6/6] PM2 config saved"

echo ""
echo "=== Status ==="
pm2 list
echo ""
echo "=== Done! ==="
echo "Check Telegram for BTC Monitor startup message"
