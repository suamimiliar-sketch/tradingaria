#!/usr/bin/env python3
"""VPS Patch: Apply all code changes for aria overhaul."""
import re, sys, os
os.chdir("/var/www/aria-trading")
errors = []

# ============================================================
# PATCH 1: aria_market.py
# ============================================================
f = "aria_market.py"
try:
    txt = open(f, encoding="utf-8").read()
    orig = txt

    # 1A: Add _last_idx_api_call + _AGENT_API_DELAY before def _get
    if "_last_idx_api_call" not in txt:
        txt = txt.replace(
            "def _get(url, params=None, headers=None, timeout=10):\n    try:",
            "_last_idx_api_call = 0\n_AGENT_API_DELAY = float(os.getenv(\"AGENT_API_DELAY\", \"0.5\"))\n\ndef _get(url, params=None, headers=None, timeout=10):\n    global _last_idx_api_call\n    try:\n        # Rate limit Indodax API calls to avoid 429\n        if 'indodax.com' in url:\n            elapsed = time.time() - _last_idx_api_call\n            if elapsed < _AGENT_API_DELAY:\n                time.sleep(_AGENT_API_DELAY - elapsed)\n            _last_idx_api_call = time.time()"
        )

    # 1B: Add SCAN_DISCOVER_ALL env var (after _SCAN_EXCLUDE)
    if "_SCAN_DISCOVER_ALL" not in txt:
        txt = txt.replace(
            '_SCAN_EXCLUDE = {',
            '_SCAN_DISCOVER_ALL = os.getenv("SCAN_DISCOVER_ALL", "false").lower() == "true"\n\n_SCAN_EXCLUDE = {'
        )

    # 1C: Modify discover_top_coins filter to bypass _KNOWN_COINS
    # Find the pattern: if sym in _SCAN_EXCLUDE: continue\n        if sym not in _KNOWN_COINS: continue
    old_filter = "if sym in _SCAN_EXCLUDE: continue\n        if sym not in _KNOWN_COINS: continue"
    new_filter = "if sym in _SCAN_EXCLUDE: continue\n        if not _SCAN_DISCOVER_ALL and sym not in _KNOWN_COINS: continue"
    if old_filter in txt:
        txt = txt.replace(old_filter, new_filter)

    # 1D: Update OHLCV delay from hardcoded to env var
    # Replace time.sleep(0.3) in OHLCV context with env var
    txt = re.sub(
        r'time\.sleep\(0\.3\)(\s+# avoid)',
        'time.sleep(float(os.getenv("AGENT_OHLCV_DELAY", "0.8")))\\1',
        txt
    )
    # Also catch standalone time.sleep(0.3) near OHLCV fetching
    if 'time.sleep(0.3)' in txt:
        # Only replace ones in OHLCV context (near ohlcv/candle)
        lines = txt.split('\n')
        new_lines = []
        for i, line in enumerate(lines):
            if 'time.sleep(0.3)' in line:
                # Check surrounding lines for OHLCV context
                context = '\n'.join(lines[max(0,i-5):i+5]).lower()
                if 'ohlcv' in context or 'candle' in context or 'kline' in context:
                    line = line.replace('time.sleep(0.3)', 'time.sleep(float(os.getenv("AGENT_OHLCV_DELAY", "0.8")))')
            new_lines.append(line)
        txt = '\n'.join(new_lines)

    if txt != orig:
        open(f, "w", encoding="utf-8").write(txt)
        print(f"PATCH1_OK: {f} modified")
    else:
        print(f"PATCH1_SKIP: {f} already patched or no match")
except Exception as e:
    errors.append(f"PATCH1_ERR: {e}")
    print(f"PATCH1_ERR: {e}")

# ============================================================
# PATCH 2: aria_risk.py - Add micro risk profile
# ============================================================
f = "aria_risk.py"
try:
    txt = open(f, encoding="utf-8").read()
    if '"micro"' not in txt:
        # Insert micro profile after aggressive closing brace
        old = '''    "aggressive": {
        "risk_pct":         2.5,
        "max_position_pct": 15.0,
        "cash_buffer_pct":  25.0,
        "daily_loss_limit": 8.0,
        "weekly_loss_limit":15.0,
        "max_open_positions":5,
        "min_confidence":   55,
        "min_probability":  0.50,
    },
}'''
        new = '''    "aggressive": {
        "risk_pct":         2.5,
        "max_position_pct": 15.0,
        "cash_buffer_pct":  25.0,
        "daily_loss_limit": 8.0,
        "weekly_loss_limit":15.0,
        "max_open_positions":5,
        "min_confidence":   55,
        "min_probability":  0.50,
    },
    "micro": {
        "risk_pct":         6.0,
        "max_position_pct": 25.0,
        "cash_buffer_pct":  15.0,
        "daily_loss_limit": 10.0,
        "weekly_loss_limit":20.0,
        "max_open_positions":6,
        "min_confidence":   50,
        "min_probability":  0.45,
    },
}'''
        txt = txt.replace(old, new)
        open(f, "w", encoding="utf-8").write(txt)
        print(f"PATCH2_OK: {f} micro profile added")
    else:
        print(f"PATCH2_SKIP: {f} already has micro profile")
except Exception as e:
    errors.append(f"PATCH2_ERR: {e}")
    print(f"PATCH2_ERR: {e}")

# ============================================================
# PATCH 3: aria_agent.py - Profit check + consolidation + schedule
# ============================================================
f = "aria_agent.py"
try:
    txt = open(f, encoding="utf-8").read()
    changed = False

    # 3A: Add config vars after ANALYTICS_DAYS
    if "PROFIT_TARGET" not in txt:
        txt = txt.replace(
            'ANALYTICS_DAYS = int(os.getenv("ANALYTICS_PERIOD_DAYS", "30"))',
            'ANALYTICS_DAYS = int(os.getenv("ANALYTICS_PERIOD_DAYS", "30"))\nPROFIT_TARGET  = float(os.getenv("PROFIT_TARGET_DAILY_IDR", "50000"))\nWITHDRAWAL_PCT = float(os.getenv("WITHDRAWAL_PCT", "50"))\nWITHDRAWAL_HOUR= int(os.getenv("WITHDRAWAL_ALERT_HOUR_WIB", "22"))'
        )
        changed = True

    # 3B: Add profit check + consolidation functions before run_daily_report
    if "run_profit_check_and_withdrawal_alert" not in txt:
        profit_fn = '''# -- Profit Check & Withdrawal Alert --
def run_profit_check_and_withdrawal_alert(tg):
    """Daily profit P&L check. Alerts if withdrawal target met."""
    from datetime import datetime, timezone, timedelta
    today_str = datetime.now(timezone(timedelta(hours=7))).strftime("%Y-%m-%d")
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("""
            SELECT type, COALESCE(SUM(total_idr), 0)
            FROM trades
            WHERE DATE(timestamp) = ? AND status != 'FAILED'
            GROUP BY type
        """, (today_str,))
        rows = dict(cur.fetchall())
        sold = rows.get("SELL", 0)
        bought = rows.get("BUY", 0)
        realized_pnl = sold - bought
        cur.execute("SELECT COUNT(*) FROM trades WHERE DATE(timestamp) = ?", (today_str,))
        trade_count = cur.fetchone()[0]
        conn.close()

        withdraw_amt = 0
        if realized_pnl >= PROFIT_TARGET:
            withdraw_amt = realized_pnl * (WITHDRAWAL_PCT / 100)
            status = "TARGET HIT"
        elif realized_pnl > 0:
            status = f"Progress {realized_pnl/PROFIT_TARGET*100:.0f}%"
        else:
            status = "No profit yet"

        msg = (
            f"<b>Daily P&L Report</b> ({today_str})\\n"
            f"Trades today: {trade_count}\\n"
            f"Bought: Rp {bought:,.0f}\\n"
            f"Sold: Rp {sold:,.0f}\\n"
            f"Realized P&L: Rp {realized_pnl:+,.0f}\\n"
            f"Target: Rp {PROFIT_TARGET:,.0f} | {status}\\n"
        )
        if withdraw_amt > 0:
            msg += (
                f"WITHDRAW {WITHDRAWAL_PCT:.0f}% = Rp {withdraw_amt:,.0f}\\n"
                f"Remaining for trading: Rp {realized_pnl - withdraw_amt:,.0f}\\n"
            )
        tg.send(msg)
        log.info(f"  Daily P&L: Rp {realized_pnl:+,.0f} | {status}")
    except Exception as e:
        log.warning(f"Profit check error: {e}")

def run_portfolio_consolidation(tg):
    """Check for tiny positions at startup."""
    try:
        bal = get_balance()
        stuck = []
        for coin, info in bal.items():
            if coin == "idr" or not isinstance(info, dict):
                continue
            val_idr = info.get("value_idr", 0)
            if 0 < val_idr < 10000:
                stuck.append(f"{coin.upper()}: Rp {val_idr:,.0f}")
        if stuck:
            log.info(f"  Stuck positions (< Rp 10K): {', '.join(stuck)}")
            tg.send(f"Stuck positions below Rp 10K min:\\n" + "\\n".join(stuck))
    except Exception as e:
        log.warning(f"Consolidation check error: {e}")

'''
        txt = txt.replace(
            "def run_daily_report(tg",
            profit_fn + "def run_daily_report(tg"
        )
        changed = True

    # 3C: Add schedule for withdrawal alert + consolidation at startup
    if "run_profit_check_and_withdrawal_alert" in txt and "WITHDRAWAL_HOUR" in txt:
        if "Withdrawal alert scheduled" not in txt:
            txt = txt.replace(
                "    # Session-aware scan: check every minute, run based on session interval\n    schedule.every(1).minutes.do(_session_aware_scan)\n\n    log.info(",
                '    # Profit check & withdrawal alert daily\n    schedule.every().day.at(f"{WITHDRAWAL_HOUR:02d}:00").do(\n        run_profit_check_and_withdrawal_alert, tg=tg)\n    log.info(f"  Withdrawal alert scheduled at {WITHDRAWAL_HOUR:02d}:00 WIB")\n\n    # Session-aware scan: check every minute, run based on session interval\n    schedule.every(1).minutes.do(_session_aware_scan)\n\n    # Portfolio consolidation check at startup\n    run_portfolio_consolidation(tg)\n\n    log.info('
            )
            changed = True

    if changed:
        open(f, "w", encoding="utf-8").write(txt)
        print(f"PATCH3_OK: {f} modified")
    else:
        print(f"PATCH3_SKIP: {f} already patched")
except Exception as e:
    errors.append(f"PATCH3_ERR: {e}")
    print(f"PATCH3_ERR: {e}")

# Summary
if errors:
    print(f"\nERRORS: {errors}")
    sys.exit(1)
else:
    print("\nALL_PATCHES_OK")
