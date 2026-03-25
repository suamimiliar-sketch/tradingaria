#!/usr/bin/env python3
"""
Set trailing stops for pre-ARIA positions (BTC, ETH, DOGE, SOL, MOODENG).
These coins were bought before ARIA started, so they have no trailing stops.
We use current price as "entry" so trailing protects from current level onward.
"""
import os, sys, requests
os.chdir('/var/www/aria-trading')
sys.path.insert(0, '/var/www/aria-trading')

from dotenv import load_dotenv
load_dotenv()

from aria_risk import set_trailing_stop, get_all_trailing_stops
from aria_market import get_indodax_ohlcv
from aria_trader import get_balance

# Get current balance
bal = get_balance()
skip = ('server_time', 'source', 'return', 'user_id', 'address', 'idr')

# Get current prices
resp = requests.get('https://indodax.com/api/summaries', timeout=10)
tickers = resp.json().get('tickers', {})

# Coins to set trailing stops for (pre-ARIA positions)
TARGET_COINS = ['BTC', 'ETH', 'DOGE', 'SOL', 'MOODENG']

# Check existing trailing stops
existing = get_all_trailing_stops()
print("Existing trailing stops:", list(existing.keys()))

for coin in TARGET_COINS:
    coin_lower = coin.lower()
    qty = float(bal.get(coin_lower, 0))

    if qty <= 0:
        print(f"\n[SKIP] {coin}: no balance")
        continue

    # Already has trailing stop?
    if coin in existing:
        ts = existing[coin]
        print(f"\n[EXISTS] {coin}: trail @ Rp {ts.trail_level:,.0f} (entry={ts.entry_price:,.0f})")
        continue

    # Get current price
    ticker_key = coin_lower + '_idr'
    ticker = tickers.get(ticker_key, {})
    current_price = float(ticker.get('last', 0))

    if current_price <= 0:
        print(f"\n[SKIP] {coin}: no price data")
        continue

    coin_value = qty * current_price
    if coin_value < 5000:
        print(f"\n[SKIP] {coin}: dust (Rp {coin_value:,.0f})")
        continue

    # Calculate ATR from recent candles (1H)
    try:
        pair = coin_lower + 'idr'
        candles = get_indodax_ohlcv(pair, tf='60', limit=15)
        if candles and len(candles) >= 5:
            atrs = []
            for i in range(1, len(candles)):
                h = candles[i]['high']
                l = candles[i]['low']
                c = candles[i-1]['close']
                tr = max(h - l, abs(h - c), abs(l - c))
                atrs.append(tr)
            atr = sum(atrs[-14:]) / len(atrs[-14:])
        else:
            # Fallback: estimate ATR as 2% of price
            atr = current_price * 0.02
            print(f"  (using estimated ATR: 2% of price)")
    except Exception as e:
        atr = current_price * 0.02
        print(f"  (ATR fallback due to: {e})")

    # Set trailing stop with current price as entry
    # This means: protect from current level, not from original buy
    set_trailing_stop(coin, current_price, atr)

    # Verify
    updated = get_all_trailing_stops()
    if coin in updated:
        ts = updated[coin]
        trail_pct = (ts.trail_level - current_price) / current_price * 100
        print(f"\n[SET] {coin}:")
        print(f"  Price:  Rp {current_price:,.0f}")
        print(f"  Value:  Rp {coin_value:,.0f}")
        print(f"  ATR:    Rp {atr:,.0f}")
        print(f"  Trail:  Rp {ts.trail_level:,.0f} ({trail_pct:+.1f}% from current)")
        print(f"  -> Will auto-sell if price drops below Rp {ts.trail_level:,.0f}")
    else:
        print(f"\n[ERROR] {coin}: trailing stop not set!")

print("\n" + "=" * 50)
print("All trailing stops:")
for sym, ts in get_all_trailing_stops().items():
    pnl = (ts.trail_level - ts.entry_price) / ts.entry_price * 100
    print(f"  {sym}: entry=Rp {ts.entry_price:,.0f} | trail=Rp {ts.trail_level:,.0f} ({pnl:+.1f}%)")
print("=" * 50)
