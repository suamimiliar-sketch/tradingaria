#!/usr/bin/env python3
"""Emergency sell ALL positions: BTC, MUBARAK, PENGU, SOL."""
import json, hmac, hashlib, time, urllib.parse, urllib.request, os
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

# Step 1: Get balance with retries
print("=== EMERGENCY SELL ALL POSITIONS ===")
print("Time:", time.strftime("%Y-%m-%d %H:%M:%S UTC"))
bal = None
for attempt in range(3):
    time.sleep(5)
    try:
        info = tapi("getInfo")
        if info.get("success") == 1:
            bal = info["return"]["balance"]
            bal_hold = info["return"].get("balance_hold", {})
            print("Balance retrieved OK (attempt {})".format(attempt + 1))
            break
        else:
            print("Attempt {}: {}".format(attempt + 1, info.get("error", "?")))
    except Exception as e:
        print("Attempt {}: {}".format(attempt + 1, e))

if not bal:
    print("FATAL: Could not get balance after 3 attempts")
    exit(1)

idr = float(bal.get("idr", 0))
print("IDR free: Rp {:,.0f}".format(idr))

# Step 2: Sell each coin
coins_to_sell = ["btc", "mubarak", "pengu", "sol"]
total_received = 0

for coin in coins_to_sell:
    qty = float(bal.get(coin, 0))
    qty_hold = float(bal_hold.get(coin, 0))
    total_qty = qty + qty_hold

    if qty <= 0:
        print("\n{}: qty=0, skip".format(coin.upper()))
        continue

    print("\n--- Selling {} ---".format(coin.upper()))
    print("  Available: {} (hold: {})".format(qty, qty_hold))

    # Get current price for reference
    try:
        ticker_url = "https://indodax.com/api/ticker/{}_idr".format(coin)
        req = urllib.request.Request(ticker_url, headers={"User-Agent": "Mozilla/5.0"})
        resp = urllib.request.urlopen(req, timeout=10)
        ticker = json.loads(resp.read()).get("ticker", {})
        price = float(ticker.get("last", 0))
        est_value = qty * price
        print("  Price: Rp {:,.0f} | Est value: Rp {:,.0f}".format(price, est_value))
    except Exception as e:
        print("  Price check error: {}".format(e))
        price = 0

    # Wait for rate limit
    time.sleep(4)

    # Determine qty format - some coins need integer qty
    if coin in ["mubarak", "pengu"]:
        sell_qty = str(int(qty))
    elif coin == "btc":
        sell_qty = "{:.8f}".format(qty)
    else:
        sell_qty = "{:.8f}".format(qty)

    print("  Selling qty: {}".format(sell_qty))

    try:
        result = tapi("trade", {
            "pair": "{}_idr".format(coin),
            "type": "sell",
            "price": "0",
            "order_type": "market",
            coin: sell_qty
        })

        if result.get("success") == 1:
            ret = result["return"]
            received = float(ret.get("receive_idr", 0))
            total_received += received
            print("  SOLD! order_id={} received=Rp {:,.0f}".format(
                ret.get("order_id", "?"), received))
        else:
            err = result.get("error", "unknown")
            print("  FAIL: {}".format(err))
            # If minimum order error, try with different qty
            if "minimum" in str(err).lower() or "qty" in str(err).lower():
                print("  Retrying with different qty format...")
                time.sleep(3)
                # Try integer
                result2 = tapi("trade", {
                    "pair": "{}_idr".format(coin),
                    "type": "sell",
                    "price": "0",
                    "order_type": "market",
                    coin: str(int(qty)) if qty >= 1 else sell_qty
                })
                if result2.get("success") == 1:
                    ret2 = result2["return"]
                    received2 = float(ret2.get("receive_idr", 0))
                    total_received += received2
                    print("  SOLD (retry)! received=Rp {:,.0f}".format(received2))
                else:
                    print("  FAIL (retry): {}".format(result2.get("error", "?")))
    except Exception as e:
        print("  ERROR: {}".format(e))

# Step 3: Clean up trailing stops
print("\n=== CLEANING TRAILING STOPS ===")
import sqlite3
db = sqlite3.connect("/var/www/aria-trading/aria.db")
stops = db.execute("SELECT symbol FROM trailing_stops").fetchall()
if stops:
    for s in stops:
        print("  Removing stop for {}".format(s[0]))
    db.execute("DELETE FROM trailing_stops")
    db.commit()
    print("  Cleared {} trailing stops".format(len(stops)))
else:
    print("  No trailing stops to clear")
db.close()

# Step 4: Final balance check
time.sleep(5)
try:
    info2 = tapi("getInfo")
    if info2.get("success") == 1:
        bal2 = info2["return"]["balance"]
        idr2 = float(bal2.get("idr", 0))
        print("\n=== FINAL STATE ===")
        print("IDR: Rp {:,.0f}".format(idr2))
        remaining = []
        for c in sorted(bal2.keys()):
            if c == "idr":
                continue
            v = float(bal2[c])
            if v > 0:
                remaining.append("{}: {}".format(c.upper(), v))
        if remaining:
            print("Remaining coins: {}".format(", ".join(remaining)))
        else:
            print("All positions cleared!")
        print("Total received from sells: Rp {:,.0f}".format(total_received))
except Exception as e:
    print("Final check error: {}".format(e))

print("\n=== SELL ALL COMPLETE ===")
