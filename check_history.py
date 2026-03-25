import sqlite3, os
conn = sqlite3.connect('aria.db')

print('=== BUY vs SELL P&L (closed trades) ===')
buys = {}
cur = conn.execute("""
    SELECT timestamp, pair, type, price, qty, total_idr
    FROM trades WHERE status='EXECUTED' ORDER BY timestamp ASC
""")
total_invested = 0
total_returned = 0
total_pnl = 0
wins = 0
losses = 0

for r in cur:
    ts, pair, ttype, price, qty, total = r
    coin = pair.replace('_IDR','').replace('_idr','')
    if ttype == 'BUY':
        if coin not in buys:
            buys[coin] = []
        buys[coin].append({'ts': ts, 'price': price, 'qty': qty, 'total': total})
        total_invested += (total or 0)
    elif ttype == 'SELL':
        total_returned += (total or 0)
        buy = buys.get(coin, [None])[0] if buys.get(coin) else None
        if buy:
            pnl = (total or 0) - (buy.get('total') or 0)
            pnl_pct = pnl / buy['total'] * 100 if buy.get('total') else 0
            total_pnl += pnl
            emoji = 'WIN ' if pnl > 0 else 'LOSS'
            if pnl > 0: wins += 1
            else: losses += 1
            print('%s %s: BUY Rp %.0f -> SELL Rp %.0f | PnL: Rp %+.0f (%+.1f%%)' % (
                emoji, pair, buy.get('price',0), price, pnl, pnl_pct))
            buys[coin].pop(0)

print()
print('Closed trades: %d wins, %d losses' % (wins, losses))
print('Closed P&L: Rp %+.0f' % total_pnl)

print()
print('=== STILL OPEN (bought, not yet sold) ===')
open_cost = 0
for coin, blist in buys.items():
    for b in blist:
        open_cost += (b['total'] or 0)
        print('  %s: BUY @ Rp %.0f | qty=%.4f | invested=Rp %.0f | %s' % (
            coin, b['price'], b['qty'], b['total'], (b['ts'] or '')[:16]))
print('Total open cost: Rp %.0f' % open_cost)

print()
print('=== CURRENT PORTFOLIO VALUE (LIVE) ===')
try:
    from aria_trader import get_balance
    bal = get_balance()
    skip = ('server_time','source','return','user_id','address')

    import requests
    resp = requests.get('https://indodax.com/api/summaries', timeout=10)
    data = resp.json().get('tickers', {})
    prices = {}
    for k, v in data.items():
        prices[k.replace('_idr','').upper()] = float(v.get('last', 0))

    total_value = 0
    idr_cash = float(bal.get('idr', 0))
    print('  IDR cash: Rp %.0f' % idr_cash)
    total_value += idr_cash

    for k, v in sorted(bal.items()):
        if k in skip or k == 'idr':
            continue
        val = float(v or 0)
        if val > 0:
            coin_price = prices.get(k.upper(), 0)
            coin_value = val * coin_price
            if coin_value > 500:
                total_value += coin_value
                print('  %s: %.4f x Rp %.0f = Rp %.0f' % (k.upper(), val, coin_price, coin_value))

    print()
    print('=' * 50)
    print('TOTAL PORTFOLIO: Rp %.0f' % total_value)
    print('INITIAL CAPITAL: Rp 650000')
    pnl_total = total_value - 650000
    print('UNREALIZED P&L:  Rp %+.0f (%+.1f%%)' % (pnl_total, pnl_total/650000*100))
    print('=' * 50)

    # Peak estimate
    print()
    print('=== PEAK ANALYSIS ===')
    # Check what coins were held and when peak might have happened
    cur2 = conn.cursor()
    cur2.execute("""
        SELECT timestamp, pair, type, price, total_idr FROM trades
        WHERE status='EXECUTED' ORDER BY timestamp ASC
    """)
    all_trades = cur2.fetchall()

    # BTC/ETH/SOL/DOGE — check their peak prices in last week
    core_coins = ['BTC','ETH','SOL','DOGE','MOODENG','TRX']
    print('Peak prices vs current (held coins):')
    for coin in core_coins:
        cur_price = prices.get(coin, 0)
        # Find buy price from DB
        found_buys = [t for t in all_trades if coin in t[1] and t[2]=='BUY']
        if found_buys:
            buy_price = found_buys[-1][3]
        else:
            buy_price = 0
        # Check 24h high from summaries
        ticker = data.get(coin.lower() + '_idr', {})
        high_24h = float(ticker.get('high', 0))
        if cur_price > 0:
            drop_pct = (cur_price - high_24h) / high_24h * 100 if high_24h > 0 else 0
            print('  %s: now=Rp %.0f | 24h_high=Rp %.0f | drop=%+.1f%%' % (
                coin, cur_price, high_24h, drop_pct))

except Exception as e:
    import traceback
    traceback.print_exc()
    print('Error: %s' % e)

conn.close()
