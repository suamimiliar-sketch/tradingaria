#!/usr/bin/env python3
"""Patch aria_btc_monitor.py with rate limiting fixes."""
import re
f='/var/www/aria-trading/aria_btc_monitor.py'
c=open(f).read()
# 1. Add API_DELAY config
c=c.replace(
    'ALERT_COOLDOWN = 1800  # 30 min between same alert type',
    'ALERT_COOLDOWN = 1800  # 30 min between same alert type\nAPI_DELAY = 2.0  # seconds between Indodax API calls (avoid 429)')
# 2. Add global rate limiter to fetch_json
c=c.replace(
    'def fetch_json(url, timeout=10):\n    """Simple JSON fetcher."""\n    try:',
    '_last_indodax_call = 0\n\ndef fetch_json(url, timeout=10):\n    """JSON fetcher with Indodax rate limiting."""\n    global _last_indodax_call\n    if \'indodax.com\' in url:\n        elapsed = time.time() - _last_indodax_call\n        if elapsed < API_DELAY:\n            time.sleep(API_DELAY - elapsed)\n        _last_indodax_call = time.time()\n    try:')
# 3. Add rate limiter to TAPI balance call
old_bal='    if not INDODAX_KEY or not INDODAX_SECRET:\n        return None\n    try:\n        nonce'
new_bal='    global _last_indodax_call\n    if not INDODAX_KEY or not INDODAX_SECRET:\n        return None\n    try:\n        elapsed = time.time() - _last_indodax_call\n        if elapsed < API_DELAY:\n            time.sleep(API_DELAY - elapsed)\n        _last_indodax_call = time.time()\n        nonce'
c=c.replace(old_bal,new_bal)
# 4. Remove old 0.3s sleep (global limiter handles it now)
c=c.replace('        time.sleep(0.3)  # rate limit\n','')
# 5. Portfolio check every 6th cycle instead of 3rd
c=c.replace('cycle % 3 == 1','cycle % 6 == 1')
c=c.replace('# Get portfolio every 3rd cycle','# Get portfolio every 6th cycle (~30min)')
# 6. Reduce coin list (only actively traded coins)
old_coins="""    coin_pairs = {
        'btc': 'btcidr', 'eth': 'ethidr', 'sol': 'solidr',
        'trx': 'trxidr', 'ada': 'adaidr', 'xrp': 'xrpidr',
        'doge': 'dogeidr', 'link': 'linkidr', 'ltc': 'ltcidr',
        'hbar': 'hbaridr', 'xlm': 'xlmidr', 'aave': 'aaveidr',
        'celo': 'celoidr', 'pengu': 'penguidr', 'xaut': 'xautidr',
        'pippin': 'pippinidr', 'jellyjelly': 'jellyjellyidr',
    }"""
new_coins="""    coin_pairs = {
        'btc': 'btcidr', 'eth': 'ethidr', 'sol': 'solidr',
        'trx': 'trxidr', 'xrp': 'xrpidr', 'doge': 'dogeidr',
        'link': 'linkidr', 'dot': 'dotidr',
    }"""
c=c.replace(old_coins,new_coins)
open(f,'w').write(c)
print(f"PATCHED OK: {c.count(chr(10))+1} lines, {len(c)} chars")
print("Changes: API_DELAY=2s, rate limiter in fetch_json+TAPI, cycle%6, reduced coins")
