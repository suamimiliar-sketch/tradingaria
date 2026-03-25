#!/usr/bin/env python3
"""
Ultra-fast scalping patch for aria_signals.py

Philosophy:
- 1m/5m decide execution (primary drivers)
- 15m acts as soft context, not a frequent veto
- 1H acts as bias/risk sizing context, not a hard blocker
- First reversal candle should be allowed before full trend alignment
"""
import re

FILE = "/var/www/aria-trading/aria_signals.py"

with open(FILE, "r") as f:
    code = f.read()

# ── PATCH 1: Composite weights — boost 1m/5m, reduce 15m/1H ──
# Old: score_5m * 0.45 + score_1m * 0.20 + score_15m * 0.20 + score_1h * 0.10 + score_4h * 0.05
# New: score_5m * 0.45 + score_1m * 0.25 + score_15m * 0.15 + score_1h * 0.10 + score_4h * 0.05
code = code.replace(
    "composite = int(score_5m * 0.45 + score_1m * 0.20 + score_15m * 0.20 + score_1h * 0.10 + score_4h * 0.05)",
    "composite = int(score_5m * 0.45 + score_1m * 0.25 + score_15m * 0.15 + score_1h * 0.10 + score_4h * 0.05)"
)

# ── PATCH 2: Soften trend caps — 15m/1H should not hard-block scalps ──
OLD_CAPS = """    # 5m and 15m/1H matter most. 4H should not hard-cap ultra-fast scalp setups.
    if trend_5m_bearish and trend_15m_bearish and trend_1h_bearish:
        composite = min(46, composite)
    elif trend_5m_bearish and trend_15m_bearish:
        composite = min(54, composite)
    elif trend_5m_bearish:
        composite = min(58, composite)
    elif trend_1m_bearish and not trend_5m_bullish:
        composite = min(60, composite)
    elif trend_1h_bearish:
        composite = min(62, composite)
    elif trend_5m_bullish and trend_15m_bullish and trend_1h_bullish:
        composite = min(100, composite + 10)
    elif trend_5m_bullish and trend_15m_bullish:
        composite = min(100, composite + 8)
    elif trend_5m_bullish:
        composite = min(100, composite + 4)"""

NEW_CAPS = """    # Ultra-fast scalp: 1m/5m drive execution. 15m = soft context. 1H = bias only.
    # Hard caps only when execution TFs (1m+5m) are bearish.
    # Allow first reversal candle before requiring full higher-TF alignment.
    if trend_5m_bearish and trend_1m_bearish and trend_15m_bearish:
        composite = min(48, composite)          # All fast TFs bearish = real danger
    elif trend_5m_bearish and trend_1m_bearish:
        composite = min(55, composite)          # Both execution TFs bearish
    elif trend_5m_bearish:
        composite = min(60, composite)          # 5m bearish but 1m may be reversing
    # 15m bearish alone = soft penalty, NOT a cap
    # 1H bearish alone = bias adjustment, NOT a cap
    if trend_5m_bullish and trend_1m_bullish:
        composite = min(100, composite + 8)     # Execution TFs aligned = strong
    if trend_5m_bullish and trend_15m_bullish:
        composite = min(100, composite + 4)     # Context confirms = bonus
    if trend_1h_bullish:
        composite = min(100, composite + 2)     # 1H tailwind = small bonus
    # Soft penalties from higher TFs (deductions, not hard caps)
    if trend_15m_bearish and not trend_5m_bullish:
        composite = max(0, composite - 5)       # 15m headwind when 5m not bullish
    if trend_1h_bearish:
        composite = max(0, composite - 3)       # 1H headwind = small drag"""

code = code.replace(OLD_CAPS, NEW_CAPS)

# ── PATCH 3: Volatile regime — soften cap for scalping (scalping thrives in vol) ──
code = code.replace(
    """    # Volatile market → force reduce regardless of signal
    if regime.get("regime") == "VOLATILE":
        composite = min(55, composite)   # Never auto-trigger BUY in volatile regime""",
    """    # Volatile market → soft penalty, not a hard cap. Scalping thrives in volatility.
    if regime.get("regime") == "VOLATILE":
        composite = max(0, composite - 6)   # Soft drag, not a hard cap"""
)

# ── PATCH 4: Relax mtf_confirmed — 5m bullish is enough with 1m trigger ──
OLD_MTF = """    mtf_confirmed = (
        (trend_5m_bullish and trend_15m_bullish and trend_1h_bullish and trigger_1m_ok and composite >= 55) or
        (trend_5m_bullish and trend_15m_bullish and composite >= 60 and trigger_1m_ok and (fast_macd_ok or fast_stoch_ok or fast_near_support)) or
        (trend_5m_bullish and composite >= 68 and trigger_1m_ok and not trend_1h_bearish)
    )"""

NEW_MTF = """    # Ultra-fast scalp MTF: 5m is king. 15m/1H are soft context, not gates.
    # Allow first reversal candle: 5m bullish + 1m trigger is enough.
    mtf_confirmed = (
        # Path A: Full alignment (best case, lower threshold)
        (trend_5m_bullish and trend_15m_bullish and trigger_1m_ok and composite >= 52) or
        # Path B: 5m bullish + execution signal (15m/1H don't need to agree yet)
        (trend_5m_bullish and trigger_1m_ok and composite >= 56 and (fast_macd_ok or fast_stoch_ok or fast_near_support)) or
        # Path C: Strong 1m+5m reversal candle — first reversal allowed
        (trend_5m_bullish and trend_1m_bullish and composite >= 58) or
        # Path D: 1m reversal with 5m structure turning (early entry)
        (trend_1m_bullish and trigger_1m_ok and composite >= 62 and (fast_macd_ok or fast_near_support) and not trend_5m_bearish)
    )"""

code = code.replace(OLD_MTF, NEW_MTF)

with open(FILE, "w") as f:
    f.write(code)

print("=== PATCH APPLIED ===")
print("1. Composite weights: 1m 20%->25%, 15m 20%->15%")
print("2. Trend caps: 1H/15m no longer hard-cap, only soft penalties")
print("3. Volatile regime: soft drag (-6) instead of hard cap (55)")
print("4. mtf_confirmed: 5m+1m enough, no 15m/1H gate required")
print("5. First reversal candle: Path C/D allow early entry")
