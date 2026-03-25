f = '/var/www/aria-trading/aria_signals.py'
with open(f) as fh: code = fh.read()

OLD = '    mtf_confirmed = (\n        # Path A: Full alignment (best case, lower threshold)\n        (trend_5m_bullish and trend_15m_bullish and trigger_1m_ok and composite >= 52) or\n        # Path B: 5m bullish + execution signal (15m/1H don\'t need to agree yet)\n        (trend_5m_bullish and trigger_1m_ok and composite >= 56 and (fast_macd_ok or fast_stoch_ok or fast_near_support)) or\n        # Path C: Strong 1m+5m reversal candle \xe2\x80\x94 first reversal allowed\n        (trend_5m_bullish and trend_1m_bullish and composite >= 58) or\n        # Path D: 1m reversal with 5m structure turning (early entry)\n        (trend_1m_bullish and trigger_1m_ok and composite >= 62 and (fast_macd_ok or fast_near_support) and not trend_5m_bearish)\n    )'

NEW = '    mtf_confirmed = (\n        # Path A: 5m bullish is king -- just needs score >= 50 (WATCH threshold)\n        (trend_5m_bullish and composite >= 50) or\n        # Path B: 5m+15m aligned = lower bar\n        (trend_5m_bullish and trend_15m_bullish and composite >= 46) or\n        # Path C: 1m reversal candle -- first reversal, 5m not fighting\n        (trend_1m_bullish and composite >= 52 and not trend_5m_bearish) or\n        # Path D: Strong execution signals on 5m even if trend not flipped yet\n        (composite >= 54 and (fast_macd_ok or fast_stoch_ok) and trigger_1m_ok and not trend_5m_bearish)\n    )'

if OLD in code:
    code = code.replace(OLD, NEW)
    with open(f, 'w') as fh: fh.write(code)
    print("mtf_confirmed patch OK")
else:
    # Debug: show what's actually there
    import re
    m = re.search(r'    mtf_confirmed = \((.*?)\n    \)', code, re.DOTALL)
    if m:
        print("Found mtf_confirmed block but didn't match. Content:")
        print(repr(m.group(0)[:300]))
    else:
        print("Could not find mtf_confirmed block at all")
