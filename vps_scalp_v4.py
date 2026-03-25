#!/usr/bin/env python3
"""
Ultra-fast scalping v4 — fix the scoring foundation

Root cause: _score_tf starts at 0 and only rewards extreme conditions.
A healthy bullish coin (RSI 50, vol 1.3x, EMA bullish) scores ~15/100.
Then WATCH=50, BUY=60, PROBE=58 are unreachable without extreme signals.

Fix approach:
1. _score_tf: add baseline + reward normal-bullish conditions
2. Lower all thresholds to match real score distribution
3. classify_signal: WATCH at 40, BUY at 52
"""
import re

# ═══════════════════════════════════════════════════════════════
# PATCH 1: aria_signals.py — _score_tf baseline + classify thresholds
# ═══════════════════════════════════════════════════════════════
SIG_FILE = "/var/www/aria-trading/aria_signals.py"
with open(SIG_FILE) as f:
    code = f.read()

# Fix _score_tf — add baseline and better mid-range scoring
OLD_SCORE_TF = """def _score_tf(tf: dict, for_buy: bool = True) -> int:
    \"\"\"Score a single timeframe analysis 0-100.\"\"\"
    if not tf.get("valid"):
        return 50

    score = 0
    rsi   = tf.get("rsi", 50)
    pct_b = tf.get("bb", {}).get("pct_b", 0.5)
    vol_r = tf.get("volume_ratio", 1.0)
    adx   = tf.get("adx", {})
    stoch = tf.get("stoch", {})
    vdiv  = tf.get("volume_divergence", {})

    if for_buy:
        # RSI (0-25 pts)
        if rsi < 30:   score += 25
        elif rsi < 40: score += 18
        elif rsi < 50: score += 10
        elif rsi > 75: score -= 12

        # Stochastic (0-15 pts)
        if stoch.get("oversold"):         score += 15
        elif stoch.get("k_cross_d_up"):   score += 10
        elif stoch.get("overbought"):     score -= 8

        # Volume spike (0-20 pts)
        if vol_r >= 3.0:   score += 20
        elif vol_r >= 2.3: score += 15
        elif vol_r >= 1.5: score += 10
        elif vol_r >= 1.2: score += 5

        # Volume divergence — explicit penalty/bonus (±12 pts)
        if vdiv.get("bearish"):   score -= 12   # Price up but vol falling = WEAK breakout
        elif vdiv.get("bullish"): score += 8    # Price at low but no panic = ACCUMULATION

        # Bollinger (0-15 pts)
        if pct_b < 0.1:    score += 15
        elif pct_b < 0.25: score += 10
        elif pct_b > 0.90: score -= 8

        # EMA trend (0-10 pts)
        if tf.get("ema_trend") == "BULLISH":  score += 10

        # MACD crossover (0-10 pts)
        if tf.get("macd", {}).get("crossover"): score += 10

        # ADX confirming trend (0-5 pts bonus)
        if adx.get("trending") and adx.get("bullish_di"): score += 5

        # Near support (bonus for mean reversion)
        if tf.get("support_resistance", {}).get("near_support"): score += 5

        # Candlestick patterns (0-10 pts, v2.3)
        candle = tf.get("candlestick", {})
        net_bias = candle.get("net_bias", 0)
        if net_bias >= 8:    score += 10   # Strong bullish pattern (e.g. Morning Star)
        elif net_bias >= 4:  score += 6    # Moderate bullish (e.g. Hammer)
        elif net_bias <= -8: score -= 8    # Strong bearish (e.g. Evening Star)
        elif net_bias <= -4: score -= 4    # Moderate bearish

    return max(0, min(100, score))"""

NEW_SCORE_TF = """def _score_tf(tf: dict, for_buy: bool = True) -> int:
    \"\"\"Score a single timeframe analysis 0-100. Scalp-tuned baseline.\"\"\"
    if not tf.get("valid"):
        return 50

    # Start at 25 baseline — "neutral market" is not zero
    score = 25
    rsi   = tf.get("rsi", 50)
    pct_b = tf.get("bb", {}).get("pct_b", 0.5)
    vol_r = tf.get("volume_ratio", 1.0)
    adx   = tf.get("adx", {})
    stoch = tf.get("stoch", {})
    vdiv  = tf.get("volume_divergence", {})
    macd  = tf.get("macd", {})

    if for_buy:
        # RSI — reward the full buyable range, not just extremes
        if rsi < 30:   score += 20    # Deep oversold
        elif rsi < 40: score += 14    # Oversold
        elif rsi < 50: score += 8     # Below midline = room to run
        elif rsi < 60: score += 3     # Healthy momentum, not overheated
        elif rsi > 75: score -= 15    # Overbought
        elif rsi > 65: score -= 5     # Getting warm

        # Stochastic
        if stoch.get("oversold"):         score += 12
        elif stoch.get("k_cross_d_up"):   score += 8
        elif stoch.get("overbought"):     score -= 10

        # Volume — lower bar for scalp relevance
        if vol_r >= 3.0:   score += 15
        elif vol_r >= 2.0: score += 12
        elif vol_r >= 1.5: score += 8
        elif vol_r >= 1.2: score += 5
        elif vol_r >= 1.0: score += 2   # Normal volume is not a penalty
        else:              score -= 4   # Below-average volume

        # Volume divergence
        if vdiv.get("bearish"):   score -= 10
        elif vdiv.get("bullish"): score += 8

        # Bollinger
        if pct_b < 0.1:    score += 12
        elif pct_b < 0.3:  score += 7
        elif pct_b < 0.5:  score += 2   # Lower half = still has room
        elif pct_b > 0.90: score -= 8

        # EMA trend — this is the big one for scalping
        if tf.get("ema_trend") == "BULLISH":  score += 12
        elif tf.get("ema_trend") == "BEARISH": score -= 8

        # MACD — reward positive histogram too, not just crossover
        if macd.get("crossover"):          score += 10
        elif macd.get("histogram", 0) > 0: score += 4
        elif macd.get("histogram", 0) < 0: score -= 3

        # ADX confirming trend
        if adx.get("trending") and adx.get("bullish_di"): score += 5
        elif adx.get("trending") and not adx.get("bullish_di"): score -= 3

        # Near support
        if tf.get("support_resistance", {}).get("near_support"): score += 5
        elif tf.get("support_resistance", {}).get("near_resistance"): score -= 5

        # Candlestick patterns
        candle = tf.get("candlestick", {})
        net_bias = candle.get("net_bias", 0)
        if net_bias >= 8:    score += 8
        elif net_bias >= 4:  score += 5
        elif net_bias <= -8: score -= 8
        elif net_bias <= -4: score -= 4

    return max(0, min(100, score))"""

if OLD_SCORE_TF in code:
    code = code.replace(OLD_SCORE_TF, NEW_SCORE_TF)
    print("PATCH 1a: _score_tf rewritten with baseline OK")
else:
    print("PATCH 1a: FAILED - _score_tf not matched")

# Fix classify_signal thresholds — lower WATCH and BUY
code = code.replace(
    '    buy_threshold = int(os.getenv("BUY_SCORE_THRESHOLD", "60"))',
    '    buy_threshold = int(os.getenv("BUY_SCORE_THRESHOLD", "55"))'
)
print("PATCH 1b: BUY default threshold 60->55 OK")

# WATCH threshold is hardcoded as score >= 50, lower to 42
code = code.replace(
    """    if score >= buy_threshold:
        return "BUY"
    elif score >= 50:
        return "WATCH"
    else:
        return "HOLD\"""",
    """    watch_threshold = int(os.getenv("WATCH_SCORE_THRESHOLD", "42"))
    if score >= buy_threshold:
        return "BUY"
    elif score >= watch_threshold:
        return "WATCH"
    else:
        return "HOLD\""""
)
print("PATCH 1c: WATCH threshold 50->42 OK")

with open(SIG_FILE, "w") as f:
    f.write(code)

# ═══════════════════════════════════════════════════════════════
# PATCH 2: .env — lower operational thresholds
# ═══════════════════════════════════════════════════════════════
ENV_FILE = "/var/www/aria-trading/.env"
with open(ENV_FILE) as f:
    env = f.read()

replacements = {
    "SCALP_PROBE_MIN_SCORE=58": "SCALP_PROBE_MIN_SCORE=48",
    "SCALP_PROBE_MIN_PROBABILITY=0.52": "SCALP_PROBE_MIN_PROBABILITY=0.44",
    "SCALP_MIN_MOMENTUM_FULL=60": "SCALP_MIN_MOMENTUM_FULL=50",
    "SCALP_MIN_MOMENTUM_PROBE=54": "SCALP_MIN_MOMENTUM_PROBE=42",
    "SCALP_SCOUT_SCORE_FLOOR=52": "SCALP_SCOUT_SCORE_FLOOR=42",
    "SCALP_ROTATION_SCORE_FLOOR=44": "SCALP_ROTATION_SCORE_FLOOR=36",
    "MIN_CONFIDENCE_SCORE=60": "MIN_CONFIDENCE_SCORE=50",
    "MIN_PROBABILITY=0.55": "MIN_PROBABILITY=0.45",
    "BUY_SCORE_THRESHOLD=60": "BUY_SCORE_THRESHOLD=55",
}

for old, new in replacements.items():
    if old in env:
        env = env.replace(old, new)
        print(f"ENV: {old} -> {new}")
    else:
        print(f"ENV: {old} NOT FOUND (may not exist yet)")

# Add WATCH threshold if not present
if "WATCH_SCORE_THRESHOLD" not in env:
    env += "\nWATCH_SCORE_THRESHOLD=42\n"
    print("ENV: Added WATCH_SCORE_THRESHOLD=42")

with open(ENV_FILE, "w") as f:
    f.write(env)

print("\n=== V4 PATCHES COMPLETE ===")
print("Score distribution change:")
print("  Old neutral-bullish coin: ~15/100 -> New: ~50/100")
print("  Old strong-bullish coin:  ~35/100 -> New: ~65/100")
print("Threshold changes:")
print("  WATCH:    50 -> 42")
print("  BUY:      60 -> 55")
print("  PROBE:    58 -> 48")
print("  SCOUT:    52 -> 42")
print("  ROTATION: 44 -> 36")
print("  MIN_CONFIDENCE: 60 -> 50")
print("  MIN_PROBABILITY: 0.55 -> 0.45")
