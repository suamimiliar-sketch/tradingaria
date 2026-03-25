import sqlite3

conn = sqlite3.connect('aria.db')

print('TRADE P&L ANALYSIS (Last 2 Days)')
print('-'*80)

cur = conn.execute("SELECT pair, type, price, qty, total_idr, status, reasoning, timestamp FROM trades WHERE timestamp > datetime('now', '-2 days') AND status='EXECUTED' ORDER BY timestamp ASC")
rows = cur.fetchall()

total_pnl = 0
reactive_pnl = 0
signal_pnl = 0
reactive_count = 0
signal_count = 0
reactive_wins = 0
reactive_losses = 0
used_buys = set()

for i, r in enumerate(rows):
    pair, ttype, price, qty, total, status, reasoning, ts = r
    if ttype != 'SELL':
        continue
    best_buy = None
    for j, b in enumerate(rows):
        if j in used_buys:
            continue
        if b[0] == pair and b[1] == 'BUY' and b[7] < ts:
            best_buy = (j, b)
    if best_buy:
        j, b = best_buy
        used_buys.add(j)
        buy_total = b[4]
        sell_total = total
        pnl = sell_total - buy_total
        pnl_pct = (pnl / buy_total * 100) if buy_total > 0 else 0
        is_reactive_buy = 'Reactive' in (b[6] or '')
        source = 'REACTIVE' if is_reactive_buy else 'SIGNAL'
        emoji = 'WIN ' if pnl > 0 else 'LOSS'
        print('%s %s BUY %d -> SELL %d | PnL: Rp %+d (%+.1f%%) | %s | %s' % (emoji, pair, int(b[2]), int(price), pnl, pnl_pct, source, ts[:16]))
        total_pnl += pnl
        if is_reactive_buy:
            reactive_pnl += pnl
            reactive_count += 1
            if pnl > 0:
                reactive_wins += 1
            else:
                reactive_losses += 1
        else:
            signal_pnl += pnl
            signal_count += 1

print('\n' + '='*60)
print('TOTAL P&L: Rp %+d' % total_pnl)
print('  Reactive: %dx (W:%d L:%d) = Rp %+d' % (reactive_count, reactive_wins, reactive_losses, reactive_pnl))
print('  Signal:   %dx = Rp %+d' % (signal_count, signal_pnl))

# Errors
print('\n' + '='*60)
print('ERRORS (Last 2 Days)')
cur = conn.execute("SELECT timestamp, module, function, error_type, error_msg FROM errors WHERE timestamp > datetime('now', '-2 days') ORDER BY timestamp DESC LIMIT 20")
for r in cur:
    print('  %s | %s | %s | %s' % (r[0][:19], r[1] or '', (r[3] or '')[:20], (r[4] or '')[:80]))

print('\nError Aggregation:')
cur = conn.execute("SELECT module, error_type, occurrence_count, first_seen, last_seen, sample_message FROM error_aggregation WHERE last_seen > datetime('now', '-2 days') ORDER BY occurrence_count DESC")
for r in cur:
    print('  %s | %s | count=%d | %s' % (r[0] or '', (r[1] or '')[:20], r[2], (r[5] or '')[:70]))

# Telegram check
print('\n' + '='*60)
print('TELEGRAM & DAILY REPORT CHECK')
cur = conn.execute("SELECT * FROM learning_reports ORDER BY generated_at DESC LIMIT 3")
cols = [d[0] for d in cur.description]
rows = cur.fetchall()
if rows:
    for r in rows:
        d = dict(zip(cols, r))
        print('  Report date=%s wins=%s losses=%s pnl=%s at=%s' % (d.get('date'), d.get('wins'), d.get('losses'), d.get('net_pnl_idr'), d.get('generated_at')))
else:
    print('  NO learning reports found!')

# Check scan metrics
print('\nScan Metrics (last 5):')
cur = conn.execute("SELECT timestamp, duration_sec, coins_scanned, buy_signals FROM scan_metrics ORDER BY timestamp DESC LIMIT 5")
for r in cur:
    print('  %s | %.1fs | %d coins | %d buys' % (r[0][:19], r[1], r[2], r[3]))

conn.close()
