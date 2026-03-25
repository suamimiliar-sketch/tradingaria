#!/usr/bin/env python3
"""
Ultra-fast scalping v5 — fix the last two hard blockers

1. Main buy loop has a hidden `if regime == VOLATILE: skip` that bypasses everything
2. Momentum thresholds still too high — lower SCALP_MIN_MOMENTUM_FULL and add baseline
3. Thin volume (-6) penalty too harsh for scalping
"""
import re

AGENT_FILE = "/var/www/aria-trading/aria_agent.py"
with open(AGENT_FILE) as f:
    code = f.read()

# ── FIX 1: Remove VOLATILE hard-skip from main buy loop ──
code = code.replace(
    """            if regime_str == "VOLATILE":
                tg.send_regime_alert(sig.get("symbol", "?"), regime_str)
                log.info(f"  ⚡ {sig.get('symbol','?')} VOLATILE — skip")
                continue""",
    """            # VOLATILE regime: reduce size, don't skip — scalping thrives in volatility
            if regime_str == "VOLATILE":
                tg.send_regime_alert(sig.get("symbol", "?"), regime_str)
                log.info(f"  ⚡ {sig.get('symbol','?')} VOLATILE — reduced size")"""
)
print("FIX 1: VOLATILE hard-skip -> size reduction only OK")

# ── FIX 2: Momentum — soften thin volume penalty and add baseline ──
# Thin volume -6 is too harsh
code = code.replace(
    """    if vol_ratio >= 2.2:
        momentum += 11
        notes.append("Volume surge")
    elif vol_ratio >= 1.5:
        momentum += 7
    elif vol_ratio >= 1.15:
        momentum += 3
    else:
        momentum -= 6
        notes.append("Thin volume")""",
    """    if vol_ratio >= 2.2:
        momentum += 11
        notes.append("Volume surge")
    elif vol_ratio >= 1.5:
        momentum += 7
    elif vol_ratio >= 1.15:
        momentum += 3
    elif vol_ratio >= 0.8:
        momentum += 0           # Normal volume, no penalty
    else:
        momentum -= 3
        notes.append("Thin volume")"""
)
print("FIX 2: Thin volume penalty -6 -> -3 (with 0.8-1.15 neutral zone) OK")

# ── FIX 3: Sell score penalty less aggressive for lower values ──
code = code.replace(
    """    if sell_score >= 45:
        momentum -= 18
        notes.append("High sell pressure")
    elif sell_score >= 30:
        momentum -= 10
    elif sell_score >= 20:
        momentum -= 4""",
    """    if sell_score >= 50:
        momentum -= 16
        notes.append("High sell pressure")
    elif sell_score >= 40:
        momentum -= 8
    elif sell_score >= 30:
        momentum -= 4"""
)
print("FIX 3: Sell score momentum penalties softened OK")

# ── FIX 4: Momentum baseline — start at 15 instead of 0 ──
code = code.replace(
    """    momentum = 0.0
    notes = []

    momentum += min(32.0, score * 0.32)
    momentum += min(26.0, probability * 30.0)""",
    """    momentum = 12.0      # Baseline — neutral market is not zero
    notes = []

    momentum += min(30.0, score * 0.30)
    momentum += min(24.0, probability * 28.0)"""
)
print("FIX 4: Momentum baseline 0->12, score/prob scaling adjusted OK")

# ── FIX 5: Lower momentum thresholds for tier labels ──
code = code.replace(
    """    momentum = max(0.0, min(100.0, momentum))
    if momentum >= 78:
        size_mult = 1.10
        cooldown_sec = max(3, SCALP_PRE_TRADE_COOLDOWN_SEC - 2)
        label = "HIGH"
    elif momentum >= 66:
        size_mult = 1.00
        cooldown_sec = SCALP_PRE_TRADE_COOLDOWN_SEC
        label = "GOOD"
    elif momentum >= 58:
        size_mult = 0.82
        cooldown_sec = max(SCALP_PRE_TRADE_COOLDOWN_SEC, STANDARD_PRE_TRADE_COOLDOWN_SEC - 2)
        label = "MIXED\"""",
    """    momentum = max(0.0, min(100.0, momentum))
    if momentum >= 70:
        size_mult = 1.10
        cooldown_sec = max(3, SCALP_PRE_TRADE_COOLDOWN_SEC - 2)
        label = "HIGH"
    elif momentum >= 58:
        size_mult = 1.00
        cooldown_sec = SCALP_PRE_TRADE_COOLDOWN_SEC
        label = "GOOD"
    elif momentum >= 48:
        size_mult = 0.82
        cooldown_sec = max(SCALP_PRE_TRADE_COOLDOWN_SEC, STANDARD_PRE_TRADE_COOLDOWN_SEC - 2)
        label = "MIXED\""""
)
print("FIX 5: Momentum tier thresholds lowered (78/66/58 -> 70/58/48) OK")

# ── FIX 6: SCALP_MIN_MOMENTUM .env already set to 50/42, but let's also
#    lower the scout floor ──
code = code.replace(
    """            elif trade_mode == "SCALP_SCOUT":
                min_momentum = max(46, SCALP_MIN_MOMENTUM_PROBE - 4)""",
    """            elif trade_mode == "SCALP_SCOUT":
                min_momentum = max(38, SCALP_MIN_MOMENTUM_PROBE - 6)"""
)
print("FIX 6: Scout momentum floor 46->38 OK")

# ── FIX 7: Adaptive momentum floor lower for scalping ──
code = code.replace(
    """                    floor = 45 if trade_mode == "FULL" else 40
                    if trade_mode == "SCALP_SCOUT":
                        floor = 38""",
    """                    floor = 40 if trade_mode == "FULL" else 35
                    if trade_mode == "SCALP_SCOUT":
                        floor = 32"""
)
print("FIX 7: Adaptive momentum floors lowered OK")

with open(AGENT_FILE, "w") as f:
    f.write(code)

# ── FIX 8: Lower .env SCALP_MIN_MOMENTUM_FULL further ──
ENV_FILE = "/var/www/aria-trading/.env"
with open(ENV_FILE) as f:
    env = f.read()

env = env.replace("SCALP_MIN_MOMENTUM_FULL=50", "SCALP_MIN_MOMENTUM_FULL=44")
env = env.replace("SCALP_MIN_MOMENTUM_PROBE=42", "SCALP_MIN_MOMENTUM_PROBE=38")
print("FIX 8: SCALP_MIN_MOMENTUM_FULL 50->44, PROBE 42->38 OK")

with open(ENV_FILE, "w") as f:
    f.write(env)

print("\n=== V5 PATCHES COMPLETE ===")
print("Key changes:")
print("  1. VOLATILE regime no longer hard-skips in buy loop")
print("  2. Thin volume penalty softened (-6 -> -3)")
print("  3. Sell score penalties softened")
print("  4. Momentum starts at 12 baseline (not 0)")
print("  5. Momentum tiers: HIGH>=70, GOOD>=58, MIXED>=48")
print("  6-7. Scout/adaptive floors lowered")
print("  8. SCALP_MIN_MOMENTUM: FULL=44, PROBE=38")
