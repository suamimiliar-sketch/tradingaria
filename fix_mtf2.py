import re

f = '/var/www/aria-trading/aria_signals.py'
with open(f) as fh: code = fh.read()

# Find the mtf_confirmed block using regex
pattern = r'(    mtf_confirmed = \(.*?\n    \))'
m = re.search(pattern, code, re.DOTALL)

if m:
    old_block = m.group(1)
    new_block = """    mtf_confirmed = (
        # Path A: 5m bullish is king -- just needs score >= 50 (WATCH threshold)
        (trend_5m_bullish and composite >= 50) or
        # Path B: 5m+15m aligned = lower bar
        (trend_5m_bullish and trend_15m_bullish and composite >= 46) or
        # Path C: 1m reversal candle -- first reversal, 5m not fighting
        (trend_1m_bullish and composite >= 52 and not trend_5m_bearish) or
        # Path D: Strong execution signals on 5m even if trend not flipped yet
        (composite >= 54 and (fast_macd_ok or fast_stoch_ok) and trigger_1m_ok and not trend_5m_bearish)
    )"""
    code = code.replace(old_block, new_block)
    with open(f, 'w') as fh: fh.write(code)
    print("mtf_confirmed patch OK")
else:
    print("FAILED: could not find mtf_confirmed block")
