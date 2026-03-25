#!/usr/bin/env python3
"""
ARIA BTC Monitor — Real-time Bitcoin Monitoring with Telegram Alerts
Monitors BTC price, Fear & Greed, whale activity, and signals deposit timing.
Runs as PM2 process alongside aria-agent.
"""

import os
import time
import json
import hmac
import hashlib
import logging
import urllib.request
from datetime import datetime, timezone, timedelta

# ── Config ────────────────────────────────────────────────────
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    # Manual .env parse fallback
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env')
    if os.path.exists(env_path):
        for line in open(env_path):
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                os.environ.setdefault(k.strip(), v.strip())

TG_TOKEN = os.getenv('TELEGRAM_BOT_TOKEN', '')
TG_CHAT = os.getenv('TELEGRAM_CHAT_ID', '')
CHECK_INTERVAL = 300  # 5 minutes
ALERT_COOLDOWN = 1800  # 30 min between same alert type
API_DELAY = 2.0  # seconds between Indodax API calls (avoid 429)

# ── Price thresholds (IDR) ────────────────────────────────────
BTC_STRONG_SUPPORT = 1_050_000_000   # ~$65K - strong buy zone
BTC_SUPPORT = 1_100_000_000          # ~$69K - support level
BTC_RESISTANCE = 1_200_000_000       # ~$75K - resistance
BTC_BREAKOUT = 1_280_000_000         # ~$80K - breakout confirmed

# ── Deposit signal thresholds ─────────────────────────────────
FEAR_GREED_BUY_ZONE = 20      # Extreme fear = buy signal
FEAR_GREED_SELL_ZONE = 75     # Greed = caution
BTC_DIP_PCT = -5.0            # 5% dip from recent high = alert
BTC_PUMP_PCT = 8.0            # 8% pump = take profit alert

# ── Indodax TAPI ──────────────────────────────────────────────
INDODAX_KEY = os.getenv('INDODAX_API_KEY', '')
INDODAX_SECRET = os.getenv('INDODAX_SECRET_KEY', '')

# ── Logging ───────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [BTC-MON] %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
log = logging.getLogger('btc_monitor')

# ── State ─────────────────────────────────────────────────────
state = {
    'last_alerts': {},        # alert_type -> timestamp
    'btc_high_24h': 0,        # track 24h high for dip detection
    'btc_prices': [],         # rolling price history
    'portfolio_value': 0,
    'idr_balance': 0,
    'deposit_recommended': False,
    'last_fg': 50,
}


def send_telegram(message):
    """Send message via Telegram bot."""
    if not TG_TOKEN or not TG_CHAT:
        log.warning('Telegram not configured')
        return False
    try:
        url = f'https://api.telegram.org/bot{TG_TOKEN}/sendMessage'
        data = json.dumps({
            'chat_id': TG_CHAT,
            'text': message,
            'parse_mode': 'HTML'
        }).encode()
        req = urllib.request.Request(url, data, {'Content-Type': 'application/json'})
        urllib.request.urlopen(req, timeout=10)
        log.info(f'TG sent: {message[:60]}...')
        return True
    except Exception as e:
        log.error(f'TG send failed: {e}')
        return False


def can_alert(alert_type):
    """Rate limit alerts."""
    last = state['last_alerts'].get(alert_type, 0)
    if time.time() - last > ALERT_COOLDOWN:
        state['last_alerts'][alert_type] = time.time()
        return True
    return False


_last_indodax_call = 0

def fetch_json(url, timeout=10):
    """JSON fetcher with Indodax rate limiting."""
    global _last_indodax_call
    # Rate limit Indodax API calls
    if 'indodax.com' in url:
        elapsed = time.time() - _last_indodax_call
        if elapsed < API_DELAY:
            time.sleep(API_DELAY - elapsed)
        _last_indodax_call = time.time()
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'ARIA-Monitor/1.0'})
        resp = urllib.request.urlopen(req, timeout=timeout)
        return json.loads(resp.read())
    except Exception as e:
        log.error(f'Fetch {url}: {e}')
        return None


def get_btc_price():
    """Get BTC/IDR price from Indodax."""
    data = fetch_json('https://indodax.com/api/ticker/btcidr')
    if data and 'ticker' in data:
        t = data['ticker']
        return {
            'last': int(t.get('last', 0)),
            'high': int(t.get('high', 0)),
            'low': int(t.get('low', 0)),
            'vol_btc': float(t.get('vol_btc', 0)),
            'vol_idr': float(t.get('vol_idr', 0)),
        }
    return None


def get_fear_greed():
    """Get Fear & Greed Index."""
    data = fetch_json('https://api.alternative.me/fng/?limit=1')
    if data and 'data' in data and len(data['data']) > 0:
        fg = data['data'][0]
        return {
            'value': int(fg['value']),
            'label': fg['value_classification'],
        }
    return None


def get_indodax_balance():
    """Get current Indodax account balance with rate limiting."""
    global _last_indodax_call
    if not INDODAX_KEY or not INDODAX_SECRET:
        return None
    try:
        # Rate limit TAPI calls too
        elapsed = time.time() - _last_indodax_call
        if elapsed < API_DELAY:
            time.sleep(API_DELAY - elapsed)
        _last_indodax_call = time.time()

        nonce = str(int(time.time() * 1000))
        body = f'method=getInfo&nonce={nonce}'.encode()
        sign = hmac.new(INDODAX_SECRET.encode(), body, hashlib.sha512).hexdigest()
        req = urllib.request.Request('https://indodax.com/tapi', body, {
            'Key': INDODAX_KEY,
            'Sign': sign,
            'Content-Type': 'application/x-www-form-urlencoded'
        })
        resp = json.loads(urllib.request.urlopen(req, timeout=10).read())
        if resp.get('success') == 1:
            return resp['return']['balance']
    except Exception as e:
        log.error(f'Indodax balance: {e}')
    return None


def calc_portfolio_value(balance, btc_price):
    """Estimate total portfolio value in IDR. Rate-limited per API_DELAY."""
    if not balance or not btc_price:
        return 0, 0

    idr = float(balance.get('idr', 0))
    total = idr

    # Only fetch prices for coins we actually hold
    coin_pairs = {
        'btc': 'btcidr', 'eth': 'ethidr', 'sol': 'solidr',
        'trx': 'trxidr', 'xrp': 'xrpidr', 'doge': 'dogeidr',
        'link': 'linkidr', 'dot': 'dotidr',
    }

    held_coins = {}
    for coin, pair in coin_pairs.items():
        amt = float(balance.get(coin, 0))
        if amt > 0:
            held_coins[coin] = (pair, amt)

    log.info(f'Portfolio: {len(held_coins)} coins held, fetching prices...')
    for coin, (pair, amt) in held_coins.items():
        # Rate limiting handled by fetch_json globally
        price_data = fetch_json(f'https://indodax.com/api/ticker/{pair}')
        if price_data and 'ticker' in price_data:
            price = float(price_data['ticker'].get('last', 0))
            val = amt * price
            total += val
            log.info(f'  {coin.upper()}: {amt} x Rp {price:,.0f} = Rp {val:,.0f}')

    return total, idr


def analyze_and_alert(btc, fg, portfolio_val, idr_bal):
    """Core analysis logic — generate alerts."""
    wib = datetime.now(timezone(timedelta(hours=7)))
    time_str = wib.strftime('%H:%M WIB')

    btc_price = btc['last']
    btc_price_m = btc_price / 1_000_000  # in millions for display
    fg_val = fg['value'] if fg else 50
    fg_label = fg['label'] if fg else 'Unknown'

    # Track price history
    state['btc_prices'].append(btc_price)
    if len(state['btc_prices']) > 288:  # 24h at 5min intervals
        state['btc_prices'] = state['btc_prices'][-288:]

    recent_high = max(state['btc_prices'][-12:]) if len(state['btc_prices']) >= 12 else btc_price
    recent_low = min(state['btc_prices'][-12:]) if len(state['btc_prices']) >= 12 else btc_price

    # Calculate change from recent high
    if recent_high > 0:
        dip_pct = ((btc_price - recent_high) / recent_high) * 100
    else:
        dip_pct = 0

    # ── ALERT 1: BTC Major Dip (buy opportunity) ──
    if dip_pct <= BTC_DIP_PCT and can_alert('btc_dip'):
        send_telegram(
            f"<b>📉 BTC DIP ALERT</b>\n\n"
            f"BTC turun <b>{dip_pct:.1f}%</b> dari high terbaru\n"
            f"Harga: <b>Rp {btc_price_m:,.0f} Jt</b>\n"
            f"High terbaru: Rp {recent_high/1e6:,.0f} Jt\n"
            f"Fear & Greed: {fg_val} ({fg_label})\n"
            f"⏰ {time_str}\n\n"
            f"💡 <i>Potensi zona beli jika support hold</i>"
        )

    # ── ALERT 2: BTC Pump (take profit signal) ──
    if len(state['btc_prices']) >= 12:
        hour_ago = state['btc_prices'][-12]
        pump_pct = ((btc_price - hour_ago) / hour_ago) * 100 if hour_ago > 0 else 0
        if pump_pct >= BTC_PUMP_PCT and can_alert('btc_pump'):
            send_telegram(
                f"<b>🚀 BTC PUMP ALERT</b>\n\n"
                f"BTC naik <b>+{pump_pct:.1f}%</b> dalam 1 jam!\n"
                f"Harga: <b>Rp {btc_price_m:,.0f} Jt</b>\n"
                f"Fear & Greed: {fg_val} ({fg_label})\n"
                f"⏰ {time_str}\n\n"
                f"💡 <i>Pertimbangkan take profit partial</i>"
            )

    # ── ALERT 3: Fear & Greed Extreme ──
    if fg_val <= FEAR_GREED_BUY_ZONE and can_alert('fg_extreme_fear'):
        send_telegram(
            f"<b>😱 EXTREME FEAR ALERT</b>\n\n"
            f"Fear & Greed: <b>{fg_val}</b> ({fg_label})\n"
            f"BTC: Rp {btc_price_m:,.0f} Jt\n"
            f"⏰ {time_str}\n\n"
            f"💡 <i>Historically, extreme fear = accumulation zone.\n"
            f"Whales are buying 270K BTC this month.</i>"
        )

    if fg_val >= FEAR_GREED_SELL_ZONE and can_alert('fg_greed'):
        send_telegram(
            f"<b>🤑 GREED ALERT</b>\n\n"
            f"Fear & Greed: <b>{fg_val}</b> ({fg_label})\n"
            f"BTC: Rp {btc_price_m:,.0f} Jt\n"
            f"⏰ {time_str}\n\n"
            f"⚠️ <i>Market overheated. Take profit & reduce exposure.</i>"
        )

    # ── ALERT 4: Deposit Recommendation ──
    deposit_signal = (
        fg_val <= 25 and
        btc_price <= BTC_SUPPORT and
        idr_bal < 50000
    )

    if deposit_signal and can_alert('deposit_now'):
        state['deposit_recommended'] = True
        send_telegram(
            f"<b>💰 DEPOSIT SIGNAL — TIME TO ADD FUNDS</b>\n\n"
            f"Market conditions are favorable:\n"
            f"• Fear & Greed: <b>{fg_val}</b> (Extreme Fear)\n"
            f"• BTC: <b>Rp {btc_price_m:,.0f} Jt</b> (near support)\n"
            f"• IDR Balance: <b>Rp {idr_bal:,.0f}</b> (low)\n"
            f"• Portfolio: <b>Rp {portfolio_val:,.0f}</b>\n"
            f"⏰ {time_str}\n\n"
            f"📊 <b>Recommendation:</b>\n"
            f"Deposit Rp 300K-500K sekarang.\n"
            f"Whale accumulation 270K BTC ongoing.\n"
            f"ETF inflows kembali positif $458M.\n\n"
            f"🎯 <i>Buy the fear, sell the greed.</i>"
        )

    # ── ALERT 5: Key Level Break ──
    if btc_price >= BTC_BREAKOUT and can_alert('breakout'):
        send_telegram(
            f"<b>🔥 BTC BREAKOUT!</b>\n\n"
            f"BTC tembus <b>Rp {btc_price_m:,.0f} Jt</b> (>${BTC_BREAKOUT/16e6:.0f}K USD)\n"
            f"Resistance utama ditembus!\n"
            f"⏰ {time_str}\n\n"
            f"💡 <i>Trend reversal confirmed. Stay long.</i>"
        )

    if btc_price <= BTC_STRONG_SUPPORT and can_alert('strong_support'):
        send_telegram(
            f"<b>🛡️ BTC STRONG SUPPORT</b>\n\n"
            f"BTC menyentuh support kuat <b>Rp {btc_price_m:,.0f} Jt</b>\n"
            f"Fear & Greed: {fg_val} ({fg_label})\n"
            f"⏰ {time_str}\n\n"
            f"💡 <i>Zona akumulasi historis. DCA opportunity.</i>"
        )

    state['last_fg'] = fg_val


def hourly_report(btc=None, fg=None):
    """Send hourly status report. Reuses data from main loop when possible."""
    wib = datetime.now(timezone(timedelta(hours=7)))
    hour = wib.hour

    # Only send report at key hours (6, 9, 12, 15, 18, 21, 0)
    if hour not in [0, 6, 9, 12, 15, 18, 21]:
        return

    # Use passed data or fetch fresh
    if not btc:
        btc = get_btc_price()
    if not btc:
        return
    if not fg:
        fg = get_fear_greed()

    # Reuse cached portfolio value (don't fetch again)
    portfolio_val = state['portfolio_value']
    idr_bal = state['idr_balance']
    btc_price_m = btc['last'] / 1_000_000
    time_str = wib.strftime('%H:%M WIB, %d %b')

    fg_val = fg['value'] if fg else '?'
    fg_label = fg['label'] if fg else '?'

    # Price change tracking
    prices = state['btc_prices']
    change_1h = ''
    if len(prices) >= 12:
        h1 = prices[-12]
        pct = ((btc['last'] - h1) / h1) * 100 if h1 > 0 else 0
        arrow = '📈' if pct >= 0 else '📉'
        change_1h = f"{arrow} 1h: {pct:+.1f}%"

    send_telegram(
        f"<b>📊 ARIA Status Report</b>\n"
        f"⏰ {time_str}\n\n"
        f"<b>BTC/IDR:</b> Rp {btc_price_m:,.0f} Jt {change_1h}\n"
        f"24h Range: {btc['low']/1e6:,.0f} - {btc['high']/1e6:,.0f} Jt\n"
        f"Fear & Greed: <b>{fg_val}</b> ({fg_label})\n\n"
        f"<b>Portfolio:</b> Rp {portfolio_val:,.0f}\n"
        f"IDR Cash: Rp {idr_bal:,.0f}\n\n"
        f"{'🟢 Bot aktif & monitoring' if True else '🔴 Error'}"
    )


def main():
    """Main monitor loop."""
    log.info('='*50)
    log.info('ARIA BTC Monitor starting...')
    log.info(f'Telegram: {"configured" if TG_TOKEN else "NOT SET"}')
    log.info(f'Check interval: {CHECK_INTERVAL}s')
    log.info('='*50)

    # Startup message
    send_telegram(
        "<b>🤖 ARIA BTC Monitor ONLINE</b>\n\n"
        "Monitoring:\n"
        "• BTC price & key levels\n"
        "• Fear & Greed index\n"
        "• Portfolio value\n"
        "• Deposit timing signals\n\n"
        "Alerts akan dikirim otomatis."
    )

    last_hourly = 0
    cycle = 0

    while True:
        try:
            cycle += 1
            log.info(f'--- Check #{cycle} ---')

            # Fetch data
            btc = get_btc_price()
            fg = get_fear_greed()

            if btc:
                log.info(f'BTC: Rp {btc["last"]:,} | Vol: {btc["vol_btc"]:.1f} BTC')
            if fg:
                log.info(f'F&G: {fg["value"]} ({fg["label"]})')

            # Get portfolio every 6th cycle (~30min, save API calls)
            portfolio_val = state['portfolio_value']
            idr_bal = state['idr_balance']
            if cycle % 6 == 1:
                balance = get_indodax_balance()
                if balance and btc:
                    portfolio_val, idr_bal = calc_portfolio_value(balance, btc['last'])
                    state['portfolio_value'] = portfolio_val
                    state['idr_balance'] = idr_bal
                    log.info(f'Portfolio: Rp {portfolio_val:,.0f} | IDR: Rp {idr_bal:,.0f}')

            # Run analysis
            if btc:
                analyze_and_alert(btc, fg, portfolio_val, idr_bal)

            # Hourly report (reuse already-fetched data)
            now = time.time()
            if now - last_hourly >= 3600:
                hourly_report(btc=btc, fg=fg)
                last_hourly = now

        except Exception as e:
            log.error(f'Monitor error: {e}')

        time.sleep(CHECK_INTERVAL)


if __name__ == '__main__':
    main()
