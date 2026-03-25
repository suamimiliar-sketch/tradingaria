#!/usr/bin/env python3
"""
Switch ARIA to aggressive day-trading mode:
1. Lower take-profit targets for quick scalps
2. Faster scan interval
3. Expand peak hours to cover daytime
4. Buy MUBARAK (top momentum coin)
"""
import json, hmac, hashlib, time, urllib.parse, urllib.request, os, subprocess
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

# ── 1. Update .env for aggressive day-trading ──
env_path = "/var/www/aria-trading/.env"
with open(env_path, "r") as f:
    env_content = f.read()

# Settings to update
updates = {
    "TAKE_PROFIT_1_PCT": "3",      # Was 30! Sell 1/3 at +3%
    "TAKE_PROFIT_2_PCT": "6",      # Was 50! Sell 1/3 at +6%
    "TAKE_PROFIT_3_PCT": "12",     # Was 100! Sell rest at +12%
    "SCAN_INTERVAL_MINUTES": "5",  # Was 10! Faster scans
    "PEAK_HOUR_START_WIB": "8",    # Was 19! Daytime = peak too
    "PEAK_HOUR_END_WIB": "23",     # Keep 23
    "MAX_OPEN_POSITIONS": "8",     # Was 6, allow more positions
    "STOP_LOSS_PCT": "4",          # Tighter stop loss (was 5)
    "ATR_TRAILING_MULT": "1.2",    # Tighter trail (was 1.5)
}

for key_name, value in updates.items():
    if key_name + "=" in env_content:
        # Replace existing line
        lines = env_content.split("\n")
        for i, line in enumerate(lines):
            if line.startswith(key_name + "="):
                old_val = line.split("=", 1)[1]
                lines[i] = "{}={}".format(key_name, value)
                print("Updated {} = {} -> {}".format(key_name, old_val, value))
                break
        env_content = "\n".join(lines)
    else:
        # Add new line
        env_content += "\n{}={}".format(key_name, value)
        print("Added {} = {}".format(key_name, value))

with open(env_path, "w") as f:
    f.write(env_content)

print("\n.env updated for aggressive day-trading mode!")

# ── 2. Buy MUBARAK (top momentum coin) ──
print("\n=== BUYING MUBARAK ===")
time.sleep(3)

# Get current IDR
info = tapi("getInfo")
if info.get("success") != 1:
    print("Balance error:", info)
else:
    bal = info["return"]["balance"]
    idr = float(bal.get("idr", 0))
    print("Available IDR: Rp {:,.0f}".format(idr))

    # Buy Rp 200K worth (keep ~12K buffer)
    buy_amount = min(200000, idr - 12000)
    if buy_amount > 10000:
        time.sleep(2)
        # Get MUBARAK price
        ticker_url = "https://indodax.com/api/ticker/mubarak_idr"
        req = urllib.request.Request(ticker_url, headers={"User-Agent": "Mozilla/5.0"})
        resp = urllib.request.urlopen(req, timeout=10)
        ticker = json.loads(resp.read()).get("ticker", {})
        mubarak_price = float(ticker.get("last", 0))
        print("MUBARAK price: Rp {:,.0f}".format(mubarak_price))

        if mubarak_price > 0:
            qty = int(buy_amount / mubarak_price)
            actual_cost = qty * mubarak_price
            print("Buying {} MUBARAK for ~Rp {:,.0f}".format(qty, actual_cost))

            time.sleep(2)
            result = tapi("trade", {
                "pair": "mubarak_idr",
                "type": "buy",
                "price": "0",
                "order_type": "market",
                "mubarak": str(qty),
                "idr": str(int(actual_cost))
            })

            if result.get("success") == 1:
                ret = result["return"]
                print("BOUGHT MUBARAK! order_id={}".format(ret.get("order_id", "?")))
                print("  Spent: Rp {:,.0f}".format(float(ret.get("spend_idr", 0))))
            else:
                print("FAILED:", result.get("error", "unknown"))
                print("Full response:", json.dumps(result))
        else:
            print("Could not get MUBARAK price")
    else:
        print("Not enough IDR to buy (need >10K, have {:,.0f})".format(buy_amount))

# ── 3. Show final state ──
time.sleep(2)
print("\n=== FINAL STATE ===")
info2 = tapi("getInfo")
if info2.get("success") == 1:
    bal2 = info2["return"]["balance"]
    print("IDR: Rp {:,.0f}".format(float(bal2.get("idr", 0))))
    coins = []
    for coin in sorted(bal2.keys()):
        if coin == "idr":
            continue
        v = float(bal2[coin])
        if v > 0:
            coins.append("{}: {}".format(coin.upper(), v))
    print("Positions: {}".format(", ".join(coins)))
    print("\nTotal positions: {}".format(len(coins)))
