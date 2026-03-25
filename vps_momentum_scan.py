#!/usr/bin/env python3
"""Quick momentum scan - find coins with short-term upward momentum on Indodax."""
import json, urllib.request, time

def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    resp = urllib.request.urlopen(req, timeout=10)
    return json.loads(resp.read())

# Get all Indodax summaries
print("Fetching Indodax summaries...")
data = fetch("https://indodax.com/api/summaries")
tickers = data.get("tickers", {})

# Find coins with best short-term momentum
# Sort by: price change % (last 24h), volume
results = []
for pair, info in tickers.items():
    if not pair.endswith("_idr"):
        continue
    symbol = pair.replace("_idr", "").upper()

    last = float(info.get("last", 0))
    buy = float(info.get("buy", 0))
    sell = float(info.get("sell", 0))
    high = float(info.get("high", 0))
    low = float(info.get("low", 0))
    vol_idr = float(info.get("vol_idr", 0))

    if last <= 0 or vol_idr < 50_000_000:  # Min Rp 50M daily volume
        continue

    # Calculate metrics
    change_pct = ((last - low) / low * 100) if low > 0 else 0
    from_high_pct = ((high - last) / high * 100) if high > 0 else 0
    spread_pct = ((sell - buy) / buy * 100) if buy > 0 else 999

    # Momentum score: near daily high + good volume + tight spread
    momentum = 0
    if from_high_pct < 2:  # Within 2% of daily high
        momentum += 30
    if from_high_pct < 5:
        momentum += 20
    if change_pct > 3:  # Up >3% from daily low
        momentum += 20
    if change_pct > 5:
        momentum += 10
    if vol_idr > 500_000_000:  # High volume
        momentum += 10
    if spread_pct < 0.5:  # Tight spread
        momentum += 10

    if momentum >= 40:
        results.append({
            "symbol": symbol,
            "price": last,
            "change_from_low": change_pct,
            "from_high": from_high_pct,
            "spread": spread_pct,
            "vol_idr_m": vol_idr / 1_000_000,
            "momentum": momentum
        })

results.sort(key=lambda x: x["momentum"], reverse=True)

print("\n=== TOP MOMENTUM COINS (17:30 WIB) ===")
print("{:<8} {:>12} {:>8} {:>8} {:>8} {:>10} {:>5}".format(
    "Symbol", "Price", "FromLow%", "FromHi%", "Spread%", "Vol(M IDR)", "Score"))
print("-" * 75)
for r in results[:20]:
    print("{:<8} {:>12,.0f} {:>7.1f}% {:>7.1f}% {:>7.2f}% {:>10,.0f} {:>5}".format(
        r["symbol"], r["price"], r["change_from_low"], r["from_high"],
        r["spread"], r["vol_idr_m"], r["momentum"]))

# Also show our current positions performance
print("\n=== OUR POSITIONS ===")
our_coins = {"PENGU": 3588, "SUI": 6.55, "LINK": 0.368, "ARB": 29.81, "NEAR": 2.413, "BNB": 0.00468}
our_entries = {"PENGU": 114.75, "SUI": 15320, "LINK": 149027, "ARB": 1675, "NEAR": 20802, "BNB": 10619784}
for sym, qty in our_coins.items():
    pair = sym.lower() + "_idr"
    info = tickers.get(pair, {})
    price = float(info.get("last", 0))
    entry = our_entries.get(sym, price)
    pnl_pct = ((price - entry) / entry * 100) if entry > 0 else 0
    value = qty * price
    pnl_idr = qty * (price - entry)
    print("  {:<8} price={:>12,.0f} | entry={:>12,.0f} | pnl={:>+7.2f}% | value=Rp {:>8,.0f} | P&L=Rp {:>+7,.0f}".format(
        sym, price, entry, pnl_pct, value, pnl_idr))
