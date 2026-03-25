#!/usr/bin/env python3
"""Cancel frozen LINK order and clean up stale trailing stops."""
import json, hmac, hashlib, time, urllib.parse, urllib.request, os, sqlite3
from dotenv import load_dotenv
load_dotenv("/var/www/aria-trading/.env")
key = os.getenv("INDODAX_API_KEY")
secret = os.getenv("INDODAX_SECRET_KEY")

# 1. Cancel frozen LINK order
print("=== CANCELING FROZEN LINK ORDER ===")
ts = str(int(time.time() * 1000))
params = {"method": "cancelOrder", "pair": "link_idr", "order_id": "61222902",
          "type": "buy", "timestamp": ts, "recvWindow": "5000"}
body = urllib.parse.urlencode(params)
sig = hmac.new(secret.encode(), body.encode(), hashlib.sha512).hexdigest()
req = urllib.request.Request("https://indodax.com/tapi", data=body.encode(),
    headers={"Key": key, "Sign": sig, "Content-Type": "application/x-www-form-urlencoded"})
try:
    resp = urllib.request.urlopen(req, timeout=10)
    data = json.loads(resp.read())
    if data.get("success") == 1:
        print("Order canceled successfully!")
        bal = data.get("return", {}).get("balance", {})
        print(f"  IDR after cancel: Rp {float(bal.get('idr', 0)):,.0f}")
    else:
        print(f"  Result: {json.dumps(data)}")
except Exception as e:
    print(f"Error: {e}")

# 2. Clean up stale trailing stops
print("\n=== TRAILING STOPS (before cleanup) ===")
db = sqlite3.connect("aria.db")
db.row_factory = sqlite3.Row
rows = db.execute("SELECT * FROM trailing_stops").fetchall()
for r in rows:
    d = dict(r)
    sym = d.get("symbol", "?")
    entry = d.get("entry_price", 0)
    created = d.get("created_at", "?")
    print(f"  {sym:>12} | entry={entry} | created={created}")

# Current holdings from Indodax
active_coins = {"ARB", "BNB", "BTC", "JELLYJELLY", "LINK", "NEAR", "PENGU", "PIPPIN", "SUI"}
stale = []
for r in rows:
    d = dict(r)
    sym = d.get("symbol", "").upper()
    if sym not in active_coins:
        stale.append(sym)

if stale:
    for sym in stale:
        print(f"\n  Deleting stale stop: {sym}")
        db.execute("DELETE FROM trailing_stops WHERE symbol = ?", (sym,))
    db.commit()
    print(f"\nDeleted {len(stale)} stale trailing stops")
else:
    print("\nNo stale trailing stops found")

print("\n=== TRAILING STOPS (after cleanup) ===")
for r in db.execute("SELECT symbol, entry_price, created_at FROM trailing_stops"):
    print(f"  {r[0]:>12} | entry={r[1]} | created={r[2]}")

count = db.execute("SELECT COUNT(*) FROM trailing_stops").fetchone()[0]
print(f"\nTotal active trailing stops: {count}")
db.close()
