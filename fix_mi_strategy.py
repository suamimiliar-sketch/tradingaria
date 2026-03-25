#!/usr/bin/env python3
"""
ARIA MI Strategy Fix — Rebalance weights for blocked futures API
Run on VPS: python3 /var/www/aria-trading/fix_mi_strategy.py

Problems found:
1. Binance futures API (fapi.binance.com) blocked from VPS
   -> funding, funding_trend, oi components dead (40% weight wasted)
2. Fear & Greed dominates (same for all coins = no differentiation)
3. All coins get identical MI score (67.2) = useless
4. MI adjustment (+5 for everything) = no filtering

Fixes:
A. Rebalance MI_WEIGHTS to emphasize working components
B. Add MI gate: block BUY if MI composite < 40 (bearish market)
C. Increase MI adjustment range for stronger signal filtering
D. Separate funding (hardcoded True) from futures dependency
"""
import os, re

BASE = "/var/www/aria-trading"

def read_file(name):
    path = os.path.join(BASE, name)
    with open(path, "r") as f:
        return f.read()

def write_file(name, content):
    path = os.path.join(BASE, name)
    with open(path, "w") as f:
        f.write(content)
    print(f"  [OK] Written {name}")

def replace_once(content, old, new, label):
    if old not in content:
        print(f"  [SKIP] {label} — pattern not found")
        return content
    count = content.count(old)
    if count > 1:
        print(f"  [WARN] {label} — found {count} matches, replacing first only")
        idx = content.index(old)
        return content[:idx] + new + content[idx + len(old):]
    result = content.replace(old, new, 1)
    print(f"  [OK] {label}")
    return result


# ══════════════════════════════════════════════════════════════
# FIX-A: Rebalance MI weights for working components
# Since futures API is blocked, shift weight to working components
# ══════════════════════════════════════════════════════════════
print("\n═══ FIX-A: Rebalance MI weights ═══")

intel = read_file("aria_intelligence.py")

old_weights = '''MI_WEIGHTS = {
    "funding":       0.15,
    "funding_trend": 0.10,
    "orderbook":     0.15,
    "whale":         0.10,
    "social":        0.10,
    "correlation":   0.10,
    "liquidity":     0.10,
    "oi":            0.15,
    "fear_greed":    0.05,
}'''

# New weights: boost orderbook + correlation (coin-specific differentiators)
# Keep funding/oi/funding_trend at low weight (dead but harmless at 50)
# Reduce fear_greed (same for all coins = no differentiation)
new_weights = '''MI_WEIGHTS = {
    # Rebalanced for blocked futures API (funding/oi/funding_trend unavailable)
    # Prioritize coin-specific differentiators: orderbook + correlation
    "funding":       0.05,   # Dead (futures blocked) - keep minimal
    "funding_trend": 0.02,   # Dead (futures blocked) - keep minimal
    "orderbook":     0.25,   # Working - strongest coin differentiator
    "whale":         0.12,   # Working for BTC/ETH
    "social":        0.08,   # Working but same for all (FG-based)
    "correlation":   0.25,   # Working - best coin differentiator (BTC lag)
    "liquidity":     0.13,   # Working - Indodax depth varies per coin
    "oi":            0.02,   # Dead (futures blocked) - keep minimal
    "fear_greed":    0.08,   # Working but same for all
}'''

intel = replace_once(intel, old_weights, new_weights, "FIX-A: rebalance MI weights")


# ══════════════════════════════════════════════════════════════
# FIX-B: Increase MI adjustment range (-12 to +12)
# Old range ±8 is too small vs BUY threshold of 55
# ══════════════════════════════════════════════════════════════
print("\n═══ FIX-B: Increase MI adjustment range ═══")

old_adj = '''    def _composite_to_adjustment(self, composite: float) -> int:
        """Map composite MI score to signal point adjustment."""
        if composite >= 75:   return 8
        if composite >= 65:   return 5
        if composite >= 60:   return 4
        if composite >= 55:   return 2
        if composite >= 45:   return 0   # Neutral band
        if composite >= 40:   return -2
        if composite >= 35:   return -4
        if composite >= 25:   return -5
        return -8'''

new_adj = '''    def _composite_to_adjustment(self, composite: float) -> int:
        """Map composite MI score to signal point adjustment.
        Range: -12 to +12 (stronger filtering for micro-capital).
        """
        if composite >= 75:   return 12
        if composite >= 68:   return 8
        if composite >= 62:   return 5
        if composite >= 55:   return 2
        if composite >= 45:   return 0   # Neutral band
        if composite >= 38:   return -3
        if composite >= 32:   return -6
        if composite >= 25:   return -10
        return -12'''

intel = replace_once(intel, old_adj, new_adj, "FIX-B: MI adjustment range ±8 -> ±12")


# ══════════════════════════════════════════════════════════════
# FIX-C: Make correlation scoring more aggressive
# This is the best coin differentiator - make it count more
# ══════════════════════════════════════════════════════════════
print("\n═══ FIX-C: Sharper correlation scoring ═══")

old_corr = '''        # Alt is lagging behind BTC (may catch up = bullish)
        if lag > 5:      score = 75
        elif lag > 3:    score = 65
        elif lag > 1:    score = 55
        elif lag > -1:   score = 50  # Moving together
        elif lag > -3:   score = 45  # Alt outperformed (may give back)
        elif lag > -5:   score = 40
        else:            score = 35  # Alt far ahead (overbought vs BTC)'''

new_corr = '''        # Alt is lagging behind BTC (may catch up = bullish)
        # Sharper scoring: bigger swings for stronger differentiation
        if lag > 5:      score = 85   # Big lag = strong catch-up potential
        elif lag > 3:    score = 72
        elif lag > 1.5:  score = 60
        elif lag > -1.5: score = 50   # Moving together
        elif lag > -3:   score = 40   # Alt outperformed (may give back)
        elif lag > -5:   score = 28
        else:            score = 20   # Alt far ahead (overbought vs BTC)'''

intel = replace_once(intel, old_corr, new_corr, "FIX-C: sharper correlation scoring")


# ══════════════════════════════════════════════════════════════
# FIX-D: Make liquidity scoring more granular for Indodax
# Indodax volumes are smaller than global - adjust thresholds
# ══════════════════════════════════════════════════════════════
print("\n═══ FIX-D: Indodax-calibrated liquidity scoring ═══")

old_liq = '''        # Score based on depth quality
        if total_depth_usd > 5_000_000:    score = 90  # $5M+ = very liquid
        elif total_depth_usd > 1_000_000:  score = 75  # $1M+
        elif total_depth_usd > 500_000:    score = 65
        elif total_depth_usd > 100_000:    score = 55
        elif total_depth_usd > 50_000:     score = 45
        elif total_depth_usd > 10_000:     score = 35
        else:                              score = 20  # Very thin'''

new_liq = '''        # Score based on depth quality (calibrated for Indodax volumes)
        if total_depth_usd > 2_000_000:    score = 90  # $2M+ = very liquid
        elif total_depth_usd > 500_000:    score = 78
        elif total_depth_usd > 200_000:    score = 68
        elif total_depth_usd > 50_000:     score = 58
        elif total_depth_usd > 20_000:     score = 48
        elif total_depth_usd > 5_000:      score = 35
        else:                              score = 18  # Very thin = dangerous'''

intel = replace_once(intel, old_liq, new_liq, "FIX-D: Indodax-calibrated liquidity")

write_file("aria_intelligence.py", intel)


# ══════════════════════════════════════════════════════════════
# FIX-E: Add MI gate in aria_signals.py
# Block BUY if MI composite < 35 (strongly bearish market)
# ══════════════════════════════════════════════════════════════
print("\n═══ FIX-E: Add MI gate to signal generation ═══")

signals = read_file("aria_signals.py")

old_mi_apply = '''    if _MI_AVAILABLE:
        try:
            result = apply_intelligence_to_signal(signal, snap)
            # Re-classify signal after MI adjustment
            if result.get("mi_bonus", 0) != 0:
                result["signal"] = classify_signal(result["score"], result.get("rsi", 50))
                result["probability"] = result["score"] / 100.0
            return result
        except Exception:
            pass  # Fall through to legacy logic'''

new_mi_apply = '''    if _MI_AVAILABLE:
        try:
            result = apply_intelligence_to_signal(signal, snap)
            # Re-classify signal after MI adjustment
            if result.get("mi_bonus", 0) != 0:
                result["signal"] = classify_signal(result["score"], result.get("rsi", 50))
                result["probability"] = result["score"] / 100.0
            # MI GATE: Block BUY if MI composite < 35 (strongly bearish)
            mi_comp = result.get("mi_composite", 50)
            if mi_comp is not None and mi_comp < 35 and result.get("signal") == "BUY":
                result["signal"] = "HOLD"
                result["mi_gate_blocked"] = True
                result["reasoning"] = result.get("reasoning", "") + f" | MI GATE: blocked (MI={mi_comp:.0f}<35)"
            return result
        except Exception:
            pass  # Fall through to legacy logic'''

signals = replace_once(signals, old_mi_apply, new_mi_apply, "FIX-E: MI gate (block BUY if MI<35)")

write_file("aria_signals.py", signals)


# ══════════════════════════════════════════════════════════════
# FIX-F: Separate funding flag from futures in market snapshot
# funding (hardcoded True) should try to fetch even if
# MI_FUNDING_TREND=false, since funding alone is useful
# ══════════════════════════════════════════════════════════════
print("\n═══ FIX-F: Fix funding data fetch independence ═══")

market = read_file("aria_market.py")

old_funding_check = '''    # Fetch funding rates (skip if Binance futures blocked)
    _mi_funding = os.getenv("MI_FUNDING_TREND", "true").lower() == "true"
    _mi_oi = os.getenv("MI_OPEN_INTEREST", "true").lower() == "true"
    funding_rates = {}
    if _mi_funding:'''

new_funding_check = '''    # Fetch funding rates — always try (funding is hardcoded True in MI)
    # Funding trend and OI are separate features that also need futures API
    _mi_funding_trend = os.getenv("MI_FUNDING_TREND", "true").lower() == "true"
    _mi_oi = os.getenv("MI_OPEN_INTEREST", "true").lower() == "true"
    funding_rates = {}
    if True:  # Always attempt funding rates (independent of MI_FUNDING_TREND)'''

market = replace_once(market, old_funding_check, new_funding_check, "FIX-F1: funding always fetched")

# Fix the funding_history conditional to use the new var name
old_fh_check = '''    funding_history = {}
    if _mi_funding:'''

new_fh_check = '''    funding_history = {}
    if _mi_funding_trend:'''

market = replace_once(market, old_fh_check, new_fh_check, "FIX-F2: funding_history uses _mi_funding_trend")

write_file("aria_market.py", market)


# ══════════════════════════════════════════════════════════════
# DONE
# ══════════════════════════════════════════════════════════════
print("\n" + "=" * 60)
print("MI STRATEGY FIXES APPLIED")
print("=" * 60)
print("""
Summary of changes:
  A. MI weights rebalanced: orderbook 25%, correlation 25%,
     liquidity 13%, whale 12%, social 8%, fear_greed 8%,
     funding/oi/funding_trend minimal (blocked API)
  B. MI adjustment range increased: ±8 -> ±12
  C. Correlation scoring sharpened (better coin differentiation)
  D. Liquidity thresholds calibrated for Indodax volumes
  E. MI gate added: blocks BUY if MI composite < 35
  F. Funding rate fetch decoupled from MI_FUNDING_TREND flag

Next: pm2 restart aria-agent
""")
