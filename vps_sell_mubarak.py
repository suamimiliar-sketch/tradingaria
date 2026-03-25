#!/usr/bin/env python3
"""Sell MUBARAK - simple standalone script."""
import json, hmac, hashlib, time, urllib.parse, urllib.request, os
from dotenv import load_dotenv
load_dotenv("/var/www/aria-trading/.env")
key = os.getenv("INDODAX_API_KEY")
secret = os.getenv("INDODAX_SECRET_KEY")
def tapi(method, extra=None):
    ts = str(int(time.time() * 1000))
    params = {"method": method, "timestamp": ts, "recvWindow": "5000"}
    if extra: params.update(extra)
    body = urllib.parse.urlencode(params)
    sig = hmac.new(secret.encode(), body.encode(), hashlib.sha512).hexdigest()
    req = urllib.request.Request("https://indodax.com/tapi", data=body.encode(),
        headers={"Key": key, "Sign": sig, "Content-Type": "application/x-www-form-urlencoded"})
    resp = urllib.request.urlopen(req, timeout=15)
    return json.loads(resp.read())
print("Waiting 15s for rate limit...")
time.sleep(15)
info = tapi("getInfo")
if info.get("success") == 1:
    bal = info["return"]["balance"]
    mub = float(bal.get("mubarak", 0))
    print("MUBARAK qty: {}".format(mub))
    if mub > 0:
        time.sleep(3)
        r = tapi("trade", {"pair": "mubarak_idr", "type": "sell", "price": "0", "order_type": "market", "mubarak": str(int(mub))})
        if r.get("success") == 1:
            print("SOLD! oid={} received=Rp {:,.0f}".format(r["return"].get("order_id","?"), float(r["return"].get("receive_idr",0))))
        else:
            print("FAIL: {}".format(r.get("error","?")))
    else:
        print("No MUBARAK")
else:
    print("Balance error: {}".format(info.get("error","?")))
