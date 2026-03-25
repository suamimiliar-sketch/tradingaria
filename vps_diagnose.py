#!/usr/bin/env python3
"""Comprehensive diagnosis: trades, balance, trailing stops, P&L analysis."""
import sqlite3, json, hmac, hashlib, time, urllib.parse, urllib.request, os
from dotenv import load_dotenv
load_dotenv("/var/www/aria-trading/.env")

key = os.getenv("INDODAX_API_KEY")
secret = os.getenv("INDODAX_SECRET_KEY")

def tapi(method, extra=None):
    ts = str(int(time.time() * 1000))
    params = {"method": method, "timestamp": ts, "recvWindow": "5000"}
    if extra:
        params.update(extra)
    body = urllib.parse.urlencode(params)
    sig = hmac.new(secret.encode(), body.encode(), hashlib.sha512).hexdigest()
    req = urllib.request.Request("https://indodax.com/tapi", data=body.encode(),
        headers={"Key": key, "Sign": sig, "Content-Type": "application/x-www-form-urlencoded"})
    resp = urllib.request.urlopen(req, timeout=15)
    return json.loads(resp.read())

# 1. Current balance
print("=" * 60)
print("=== CURRENT INDODAX BALANCE ===")
print("=" * 60)
time.sleep(1)
try:
    info = tapi("getInfo")
    if info.get("success") == 1:
        bal = info["return"]["balance"]
        bal_hold = info["return"].get("balance_hold", {})
        idr = float(bal.get("idr", 0))
        idr_hold = float(bal_hold.get("idr", 0))
        print("IDR free: Rp {:,.0f}".format(idr))
        print("IDR frozen: Rp {:,.0f}".format(idr_hold))

        # Get prices for held coins
        print("\n--- Held Coins ---")
        total_value = idr + idr_hold
        held_coins = []
        for coin in sorted(bal.keys()):
            if coin == "idr":
                continue
            v = float(bal[coin])
            vh = float(bal_hold.get(coin, 0))
            if v > 0 or vh > 0:
                held_coins.append(coin)
                # Get price
                try:
                    ticker_url = "https://indodax.com/api/ticker/{}_idr".format(coin)
                    req2 = urllib.request.Request(ticker_url, headers={"User-Agent": "Mozilla/5.0"})
                    resp2 = urllib.request.urlopen(req2, timeout=10)
                    ticker = json.loads(resp2.read()).get("ticker", {})
                    price = float(ticker.get("last", 0))
                    value = (v + vh) * price
                    total_value += value
                    print("  {:<12} qty={:<15} price={:>12,.0f} value=Rp {:>10,.0f}".format(
                        coin.upper(), v + vh, price, value))
                    time.sleep(0.5)
                except Exception as e:
                    print("  {:<12} qty={} (price error: {})".format(coin.upper(), v + vh, e))

        print("\nTotal portfolio: Rp {:,.0f}".format(total_value))
        print("Held coins: {}".format(len(held_coins)))
    else:
        print("Balance error: {}".format(info))
except Exception as e:
    print("Balance fetch failed: {}".format(e))

# 2. Trades today
print("\n" + "=" * 60)
print("=== TRADES TODAY (March 7) ===")
print("=" * 60)
db = sqlite3.connect("aria.db")
db.row_factory = sqlite3.Row
rows = db.execute(
    "SELECT pair,type,price,qty,total_idr,status,order_id,timestamp FROM trades WHERE timestamp >= '2026-03-07' ORDER BY timestamp"
).fetchall()
total_buy = 0
total_sell = 0
total_fee = 0
for r in rows:
    d = dict(r)
    pair = d.get("pair", "?")
    ttype = d.get("type", "?")
    price = d.get("price", 0)
    qty = d.get("qty", 0)
    total = float(d.get("total_idr", 0) or 0)
    status = d.get("status", "?")
    ts = d.get("timestamp", "?")
    oid = d.get("order_id", "?")
    print("  {} | {:<4} | {} | price={} qty={} | Rp {:>8,.0f} | {} | oid={}".format(
        ts, ttype, pair, price, qty, total, status, oid))
    if status == "FILLED":
        if ttype == "buy":
            total_buy += total
        elif ttype == "sell":
            total_sell += total

print("\nTotal BUY: Rp {:,.0f}".format(total_buy))
print("Total SELL: Rp {:,.0f}".format(total_sell))
print("Net (sell-buy): Rp {:,.0f}".format(total_sell - total_buy))
print("Trade count: {}".format(len(rows)))

# 3. Trailing stops
print("\n" + "=" * 60)
print("=== ACTIVE TRAILING STOPS ===")
print("=" * 60)
stops = db.execute("SELECT symbol, entry_price, trail_level, peak_price, atr, created_at FROM trailing_stops").fetchall()
for s in stops:
    d = dict(s)
    sym = d.get("symbol", "?")
    entry = float(d.get("entry_price", 0))
    trail = float(d.get("trail_level", 0))
    peak = float(d.get("peak_price", 0))
    atr = float(d.get("atr", 0))
    created = d.get("created_at", "?")
    pnl = ((trail - entry) / entry * 100) if entry > 0 else 0
    print("  {:<12} entry={:>12,.0f} trail={:>12,.0f} peak={:>12,.0f} atr={:>8,.1f} pnl_at_trail={:>+.1f}%  created={}".format(
        sym, entry, trail, peak, atr, pnl, created))
print("Total stops: {}".format(len(stops)))

# 4. Recent agent logs
print("\n" + "=" * 60)
print("=== LAST 30 LINES OF AGENT LOG ===")
print("=" * 60)
import subprocess
try:
    result = subprocess.run(["pm2", "logs", "aria-agent", "--nostream", "--lines", "30"],
        capture_output=True, text=True, timeout=10)
    print(result.stdout[-2000:] if len(result.stdout) > 2000 else result.stdout)
    if result.stderr:
        print(result.stderr[-1000:] if len(result.stderr) > 1000 else result.stderr)
except Exception as e:
    print("Log error: {}".format(e))

# 5. Check .env key settings
print("\n" + "=" * 60)
print("=== KEY .ENV SETTINGS ===")
print("=" * 60)
important_keys = [
    "PAPER_TRADING", "TOTAL_CAPITAL_IDR", "SCAN_COIN_COUNT", "BUY_SCORE_THRESHOLD",
    "TAKE_PROFIT_1_PCT", "TAKE_PROFIT_2_PCT", "TAKE_PROFIT_3_PCT",
    "STOP_LOSS_PCT", "ATR_TRAILING_MULT", "SCAN_INTERVAL_MINUTES",
    "PEAK_HOUR_START_WIB", "PEAK_HOUR_END_WIB", "MAX_OPEN_POSITIONS",
    "RISK_PROFILE", "SCAN_DISCOVER_ALL"
]
for k in important_keys:
    v = os.getenv(k, "NOT SET")
    print("  {}={}".format(k, v))

# 6. Open orders
print("\n" + "=" * 60)
print("=== OPEN ORDERS ON INDODAX ===")
print("=" * 60)
time.sleep(2)
try:
    orders = tapi("openOrders")
    if orders.get("success") == 1:
        open_orders = orders.get("return", {}).get("orders", [])
        if open_orders:
            for o in open_orders:
                print("  {} {} {} price={} qty={}".format(
                    o.get("order_id"), o.get("type"), o.get("pair"),
                    o.get("price"), o.get("order_idr", o.get("remain_idr", "?"))))
        else:
            print("  No open orders")
    else:
        print("  Error: {}".format(orders))
except Exception as e:
    print("  Open orders error: {}".format(e))

db.close()
print("\n=== DIAGNOSIS COMPLETE ===")
