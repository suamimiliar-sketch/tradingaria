#!/usr/bin/env python3
"""Sell PIPPIN, BTC dust, and JELLYJELLY to free capital for better trades."""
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

# Get current balance
print("=== CURRENT BALANCE ===")
info = tapi("getInfo")
if info.get("success") != 1:
    print("ERROR:", info)
    exit(1)

bal = info["return"]["balance"]
idr = float(bal.get("idr", 0))
print("IDR: Rp {:,.0f}".format(idr))

# Sell PIPPIN (down 36%)
print("\n=== SELLING PIPPIN ===")
pippin_qty = float(bal.get("pippin", 0))
if pippin_qty > 0:
    time.sleep(2)
    result = tapi("trade", {
        "pair": "pippin_idr",
        "type": "sell",
        "price": "0",
        "order_type": "market",
        "pippin": str(int(pippin_qty))
    })
    if result.get("success") == 1:
        ret = result["return"]
        print("SOLD PIPPIN! order_id={}".format(ret.get("order_id", "?")))
        print("  Received: Rp {:,.0f}".format(float(ret.get("receive_idr", 0))))
    else:
        print("FAILED:", result.get("error", "unknown"))
else:
    print("No PIPPIN to sell")

time.sleep(2)

# Sell BTC (dust position, only Rp 15K)
print("\n=== SELLING BTC ===")
btc_qty = float(bal.get("btc", 0))
if btc_qty > 0.00001:
    result = tapi("trade", {
        "pair": "btc_idr",
        "type": "sell",
        "price": "0",
        "order_type": "market",
        "btc": "{:.8f}".format(btc_qty)
    })
    if result.get("success") == 1:
        ret = result["return"]
        print("SOLD BTC! order_id={}".format(ret.get("order_id", "?")))
        print("  Received: Rp {:,.0f}".format(float(ret.get("receive_idr", 0))))
    else:
        print("FAILED:", result.get("error", "unknown"))
else:
    print("No BTC to sell (or below minimum)")

time.sleep(2)

# Sell JELLYJELLY (meme coin bleeding)
print("\n=== SELLING JELLYJELLY ===")
jj_qty = float(bal.get("jellyjelly", 0))
if jj_qty > 0:
    result = tapi("trade", {
        "pair": "jellyjelly_idr",
        "type": "sell",
        "price": "0",
        "order_type": "market",
        "jellyjelly": str(int(jj_qty))
    })
    if result.get("success") == 1:
        ret = result["return"]
        print("SOLD JELLYJELLY! order_id={}".format(ret.get("order_id", "?")))
        print("  Received: Rp {:,.0f}".format(float(ret.get("receive_idr", 0))))
    else:
        print("FAILED:", result.get("error", "unknown"))
else:
    print("No JELLYJELLY to sell")

time.sleep(2)

# Get updated balance
print("\n=== UPDATED BALANCE ===")
info2 = tapi("getInfo")
if info2.get("success") == 1:
    bal2 = info2["return"]["balance"]
    new_idr = float(bal2.get("idr", 0))
    freed = new_idr - idr
    print("IDR after sells: Rp {:,.0f}".format(new_idr))
    print("Capital freed: Rp {:,.0f}".format(freed))

    # Show remaining positions
    print("\n=== REMAINING POSITIONS ===")
    for coin in sorted(bal2.keys()):
        if coin == "idr":
            continue
        v = float(bal2[coin])
        if v > 0:
            print("  {}: {}".format(coin.upper(), v))
