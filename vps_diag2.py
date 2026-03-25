#!/usr/bin/env python3
"""Focused diagnostic - sections 8-15 only"""
import sqlite3, os
os.chdir("/var/www/aria-trading")
db = sqlite3.connect("aria.db")
db.row_factory = sqlite3.Row

from dotenv import load_dotenv
load_dotenv()

# 8. ENV SETTINGS
print("### 8. KEY ENV SETTINGS ###")
keys = [
    "RISK_PCT_PER_TRADE", "MAX_POSITION_SIZE_PCT", "MAX_OPEN_POSITIONS",
    "CASH_BUFFER_PCT", "BUY_SCORE_THRESHOLD", "MIN_CONFIDENCE_SCORE",
    "MIN_PROBABILITY", "STOP_LOSS_PCT", "TAKE_PROFIT_1_PCT",
    "SCAN_INTERVAL_MINUTES", "TOTAL_CAPITAL_IDR", "RISK_PROFILE",
    "PROFIT_TRAIL_ENABLED", "SCAN_DISCOVER_ALL", "DCA_ENABLED",
    "DCA_FEAR_MULTIPLIER", "DCA_BASE_AMOUNT", "DCA_MAX_BUYS"
]
for k in keys:
    v = os.getenv(k, "NOT SET")
    print(f"  {k} = {v}")

# 9. BUY THRESHOLD ANALYSIS
print("\n### 9. BUY THRESHOLD ANALYSIS ###")
threshold = float(os.getenv("BUY_SCORE_THRESHOLD", "65"))
print(f"BUY_SCORE_THRESHOLD = {threshold}")
try:
    total = db.execute("SELECT COUNT(*) FROM signals WHERE timestamp > datetime('now', '-3 days')").fetchone()[0]
    above = db.execute(f"SELECT COUNT(*) FROM signals WHERE CAST(score AS REAL) >= {threshold} AND timestamp > datetime('now', '-3 days')").fetchone()[0]
    print(f"Signals last 3d: {total}, >= threshold: {above}")
    if total > 0:
        print(f"Pass rate: {above/total*100:.1f}%")
    for lo, hi in [(0,20),(20,40),(40,50),(50,60),(60,65),(65,70),(70,80),(80,100)]:
        cnt = db.execute(
            f"SELECT COUNT(*) FROM signals WHERE CAST(score AS REAL) >= {lo} "
            f"AND CAST(score AS REAL) < {hi} AND timestamp > datetime('now', '-3 days')"
        ).fetchone()[0]
        marker = " <-- THRESHOLD" if lo == 65 else ""
        print(f"  Score {lo}-{hi}: {cnt}{marker}")
except Exception as e:
    print(f"Error: {e}")

# 10. TRADE SUMMARY (not all trades, just stats)
print("\n### 10. TRADE STATS ###")
try:
    rows = db.execute("SELECT COUNT(*) as cnt, type, status FROM trades GROUP BY type, status").fetchall()
    for r in rows:
        print(f"  {r['type']} {r['status']}: {r['cnt']}")
    # Position size stats
    rows = db.execute("SELECT type, MIN(total_idr) as min_idr, MAX(total_idr) as max_idr, AVG(total_idr) as avg_idr FROM trades WHERE status='EXECUTED' GROUP BY type").fetchall()
    print("Position sizes (EXECUTED):")
    for r in rows:
        print(f"  {r['type']}: min={r['min_idr']:.0f} max={r['max_idr']:.0f} avg={r['avg_idr']:.0f}")
except Exception as e:
    print(f"Error: {e}")

# 11. RECENT BUY REASONING
print("\n### 11. RECENT BUY REASONING ###")
try:
    rows = db.execute(
        "SELECT id, pair, total_idr, score, reasoning, timestamp FROM trades "
        "WHERE type='BUY' AND status='EXECUTED' ORDER BY timestamp DESC LIMIT 10"
    ).fetchall()
    for r in rows:
        print(f"  #{r['id']} {r['pair']} {r['total_idr']:.0f}IDR score={r['score']} | {r['reasoning'][:80]}")
except Exception as e:
    print(f"Error: {e}")

# 12. BUY FLOW - Max scores per coin
print("\n### 12. BUY FLOW - MAX SCORES ###")
try:
    rows = db.execute(
        "SELECT symbol, MAX(CAST(score AS REAL)) as max_score, COUNT(*) as cnt "
        "FROM signals WHERE timestamp > datetime('now', '-3 days') "
        "GROUP BY symbol ORDER BY max_score DESC"
    ).fetchall()
    for r in rows:
        status = "WOULD BUY" if r[1] >= threshold else "below"
        print(f"  {r[0]}: max={r[1]}, scans={r[2]} [{status}]")
except Exception as e:
    print(f"Error: {e}")

# 13. CURRENT POSITIONS
print("\n### 13. CURRENT IDR BALANCE ###")
try:
    rows = db.execute(
        "SELECT pair, type, total_idr, score, reasoning, timestamp FROM trades "
        "WHERE type='BUY' AND status='EXECUTED' ORDER BY timestamp DESC LIMIT 5"
    ).fetchall()
    print("Last 5 executed buys:")
    for r in rows:
        print(f"  {r['pair']} {r['total_idr']:.0f}IDR @ {r['timestamp'][:16]}")
except Exception as e:
    print(f"Error: {e}")

# 14. CHECK DCA CODE PATH
print("\n### 14. DCA CODE CHECK ###")
try:
    dca_trades = db.execute(
        "SELECT COUNT(*) FROM trades WHERE reasoning LIKE '%DCA%'"
    ).fetchone()[0]
    normal_trades = db.execute(
        "SELECT COUNT(*) FROM trades WHERE reasoning NOT LIKE '%DCA%' AND type='BUY'"
    ).fetchone()[0]
    print(f"DCA buys: {dca_trades}")
    print(f"Normal buys: {normal_trades}")
    # DCA position sizes
    rows = db.execute(
        "SELECT MIN(total_idr) as min_idr, MAX(total_idr) as max_idr, AVG(total_idr) as avg_idr "
        "FROM trades WHERE reasoning LIKE '%DCA%' AND status='EXECUTED'"
    ).fetchall()
    for r in rows:
        print(f"DCA sizes: min={r['min_idr']:.0f} max={r['max_idr']:.0f} avg={r['avg_idr']:.0f}")
    # Normal buy sizes
    rows = db.execute(
        "SELECT MIN(total_idr) as min_idr, MAX(total_idr) as max_idr, AVG(total_idr) as avg_idr "
        "FROM trades WHERE reasoning NOT LIKE '%DCA%' AND type='BUY' AND status='EXECUTED'"
    ).fetchall()
    for r in rows:
        print(f"Normal sizes: min={r['min_idr']:.0f} max={r['max_idr']:.0f} avg={r['avg_idr']:.0f}")
except Exception as e:
    print(f"Error: {e}")

# 15. RISK CALC VERIFICATION
print("\n### 15. RISK CALC ###")
risk_pct = float(os.getenv("RISK_PCT_PER_TRADE", "6"))
max_pos_pct = float(os.getenv("MAX_POSITION_SIZE_PCT", "25"))
cash_buffer = float(os.getenv("CASH_BUFFER_PCT", "15"))
capital = float(os.getenv("TOTAL_CAPITAL_IDR", "912732"))
print(f"RISK_PCT={risk_pct}% MAX_POS_PCT={max_pos_pct}% CASH_BUFFER={cash_buffer}%")
print(f"CAPITAL={capital:.0f}")
equity = capital
avail = equity * (1 - cash_buffer/100)
hard_cap = equity * (max_pos_pct/100)
risk_amount = equity * (risk_pct/100)
print(f"Available after buffer: {avail:.0f}")
print(f"Hard cap per position: {hard_cap:.0f}")
print(f"Risk amount: {risk_amount:.0f}")
print(f"Expected buy size should be ~{min(hard_cap, avail):.0f} IDR")

print("\nDIAGNOSTIC COMPLETE")
db.close()
