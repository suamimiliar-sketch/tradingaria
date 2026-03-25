#!/usr/bin/env python3
"""Deep system diagnostic for ARIA trading bot"""
import sqlite3, os, json
from datetime import datetime, timedelta

os.chdir("/var/www/aria-trading")
db = sqlite3.connect("aria.db")
db.row_factory = sqlite3.Row

print("=" * 70)
print("ARIA DEEP SYSTEM DIAGNOSTIC")
print("=" * 70)

# 1. ALL TRADES
print("\n### 1. ALL TRADES EVER ###")
rows = db.execute("SELECT * FROM trades ORDER BY timestamp DESC").fetchall()
if rows:
    cols = [d[0] for d in db.execute("SELECT * FROM trades LIMIT 1").description]
    print(f"Columns: {cols}")
    print(f"Total trades: {len(rows)}")
    for r in rows:
        print(dict(r))
else:
    print("NO TRADES IN DATABASE!")

# 2. ALL SIGNALS with BUY action
print("\n### 2. BUY SIGNALS (last 100) ###")
try:
    rows = db.execute(
        "SELECT symbol, signal, score, action, timestamp FROM signals "
        "WHERE action='BUY' ORDER BY timestamp DESC LIMIT 100"
    ).fetchall()
    print(f"Total BUY signals: {len(rows)}")
    for r in rows:
        print(dict(r))
except Exception as e:
    print(f"Error: {e}")

# 3. SIGNAL SCORE DISTRIBUTION
print("\n### 3. SIGNAL SCORE DISTRIBUTION (last 500) ###")
try:
    rows = db.execute(
        "SELECT score, COUNT(*) as cnt FROM "
        "(SELECT score FROM signals ORDER BY timestamp DESC LIMIT 500) "
        "GROUP BY score ORDER BY score DESC"
    ).fetchall()
    for r in rows:
        print(f"  Score {r[0]}: {r[1]} signals")
except Exception as e:
    print(f"Error: {e}")

# 4. HIGHEST SCORES EVER
print("\n### 4. HIGHEST SCORES EVER (top 30) ###")
try:
    rows = db.execute(
        "SELECT symbol, signal, score, action, timestamp FROM signals "
        "ORDER BY CAST(score AS REAL) DESC LIMIT 30"
    ).fetchall()
    for r in rows:
        print(dict(r))
except Exception as e:
    print(f"Error: {e}")

# 5. DECISIONS TABLE
print("\n### 5. ALL DECISIONS ###")
try:
    rows = db.execute("SELECT * FROM decisions ORDER BY rowid DESC LIMIT 50").fetchall()
    print(f"Total decisions: {len(rows)}")
    for r in rows:
        print(dict(r))
except:
    print("No decisions table or empty")

# 6. TRAILING STOPS
print("\n### 6. TRAILING STOPS ###")
try:
    rows = db.execute("SELECT * FROM trailing_stops").fetchall()
    print(f"Active trailing stops: {len(rows)}")
    for r in rows:
        print(dict(r))
except:
    print("No trailing_stops table")

# 7. MARKET INTELLIGENCE SCORES
print("\n### 7. LATEST MI SCORES (top 20 by composite) ###")
try:
    rows = db.execute(
        "SELECT symbol, composite_score, confidence, signal_adjustment, timestamp "
        "FROM market_intelligence ORDER BY timestamp DESC LIMIT 20"
    ).fetchall()
    for r in rows:
        print(dict(r))
except:
    print("No market_intelligence table")

# 8. ENV SETTINGS CHECK
print("\n### 8. KEY ENV SETTINGS ###")
from dotenv import load_dotenv
load_dotenv()
keys = [
    "RISK_PCT_PER_TRADE", "MAX_POSITION_SIZE_PCT", "MAX_OPEN_POSITIONS",
    "CASH_BUFFER_PCT", "BUY_SCORE_THRESHOLD", "MIN_CONFIDENCE_SCORE",
    "MIN_PROBABILITY", "STOP_LOSS_PCT", "TAKE_PROFIT_1_PCT",
    "SCAN_INTERVAL_MINUTES", "TOTAL_CAPITAL_IDR", "RISK_PROFILE",
    "PROFIT_TRAIL_ENABLED", "SCAN_DISCOVER_ALL"
]
for k in keys:
    v = os.getenv(k, "NOT SET")
    print(f"  {k} = {v}")

# 9. BUY SCORE THRESHOLD vs ACTUAL SCORES
print("\n### 9. BUY THRESHOLD ANALYSIS ###")
threshold = float(os.getenv("BUY_SCORE_THRESHOLD", "65"))
print(f"BUY_SCORE_THRESHOLD = {threshold}")
try:
    total = db.execute("SELECT COUNT(*) FROM signals WHERE timestamp > datetime('now', '-3 days')").fetchone()[0]
    above = db.execute(f"SELECT COUNT(*) FROM signals WHERE CAST(score AS REAL) >= {threshold} AND timestamp > datetime('now', '-3 days')").fetchone()[0]
    print(f"Signals in last 3 days: {total}")
    print(f"Signals >= threshold ({threshold}): {above}")
    print(f"Pass rate: {above/total*100:.1f}%" if total > 0 else "No signals")

    # Score ranges
    for lo, hi in [(0,20),(20,40),(40,50),(50,60),(60,65),(65,70),(70,80),(80,100)]:
        cnt = db.execute(
            f"SELECT COUNT(*) FROM signals WHERE CAST(score AS REAL) >= {lo} "
            f"AND CAST(score AS REAL) < {hi} AND timestamp > datetime('now', '-3 days')"
        ).fetchone()[0]
        marker = " <-- THRESHOLD" if lo == 65 else ""
        print(f"  Score {lo}-{hi}: {cnt} signals{marker}")
except Exception as e:
    print(f"Error: {e}")

# 10. PM2 STATUS
print("\n### 10. PM2 STATUS ###")
os.system("pm2 jlist 2>/dev/null | python3 -c \"import sys,json; d=json.load(sys.stdin); [print(f'  {p[\\\"name\\\"]}: {p[\\\"pm2_env\\\"][\\\"status\\\"]} restarts={p[\\\"pm2_env\\\"][\\\"restart_time\\\"]}') for p in d]\" 2>/dev/null || echo 'pm2 parse error'")

# 11. RECENT LOG ERRORS
print("\n### 11. RECENT ERRORS (last 50 lines with ERROR/WARNING) ###")
os.system("grep -i 'error\\|warning\\|fail\\|429' logs/aria-agent-out.log 2>/dev/null | tail -20")

# 12. WHY NO BUYS - Check the actual buy flow
print("\n### 12. BUY FLOW ANALYSIS ###")
# Check if any coins passed the threshold recently
try:
    rows = db.execute(
        "SELECT symbol, MAX(CAST(score AS REAL)) as max_score, COUNT(*) as cnt "
        "FROM signals WHERE timestamp > datetime('now', '-3 days') "
        "GROUP BY symbol ORDER BY max_score DESC"
    ).fetchall()
    print("Max scores per coin (last 3 days):")
    for r in rows:
        status = "WOULD BUY" if r[1] >= threshold else "below threshold"
        print(f"  {r[0]}: max_score={r[1]}, scans={r[2]} [{status}]")
except Exception as e:
    print(f"Error: {e}")

# 13. Check actual Indodax balance
print("\n### 13. CURRENT BALANCE CHECK ###")
os.system("grep 'Held:' logs/aria-agent-out.log | tail -5")

# 14. Check buy confirmations in logs
print("\n### 14. BUY CONFIRMATIONS IN LOGS ###")
os.system("grep -i 'BUY confirmed\\|execute_buy\\|BUY_ORDER\\|bought\\|position_size' logs/aria-agent-out.log | tail -20")

# 15. Check sell/liquidation in logs
print("\n### 15. SELL/LIQUIDATION IN LOGS ###")
os.system("grep -i 'sell\\|liquidat\\|PROFIT TRAIL' logs/aria-agent-out.log | tail -20")

print("\n" + "=" * 70)
print("DIAGNOSTIC COMPLETE")
print("=" * 70)
db.close()
