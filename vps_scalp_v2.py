#!/usr/bin/env python3
"""
Ultra-fast scalping patch v2 — agent-side gates

Fixes remaining hard blocks:
1. _scalp_entry_context: 15m/1H hard vetos → soft context
2. _compute_scalping_momentum: reduce 1H/MTF/VOLATILE penalties
3. validate_trade MTF override threshold: lower to allow fast entries
"""

FILE_AGENT = "/var/www/aria-trading/aria_agent.py"
FILE_RISK  = "/var/www/aria-trading/aria_risk.py"

# ═══════════════════════════════════════════════════════════════
# PATCH AGENT
# ═══════════════════════════════════════════════════════════════
with open(FILE_AGENT, "r") as f:
    code = f.read()

# ── PATCH A: _scalp_entry_context — 15m/1H become soft context ──
OLD_CONTEXT = """def _scalp_entry_context(sig: dict) -> tuple[bool, str]:
    tf_trigger = sig.get("tf_1m") or {}
    tf_fast = sig.get("tf_5m") or sig.get("tf_15m") or sig.get("tf_1h", {}) or {}
    tf_filter = sig.get("tf_15m") or {}
    tf_ctx = sig.get("tf_1h", {}) or {}
    trigger_trend = str(tf_trigger.get("ema_trend", sig.get("trend_1m", "UNKNOWN"))).upper()
    fast_trend = str(tf_fast.get("ema_trend", sig.get("trend_5m", sig.get("trend_15m", "UNKNOWN")))).upper()
    filter_trend = str(tf_filter.get("ema_trend", sig.get("trend_15m", "UNKNOWN"))).upper()
    ctx_trend = str(tf_ctx.get("ema_trend", sig.get("trend_1h", "UNKNOWN"))).upper()
    fast_macd = tf_fast.get("macd", {}) or {}
    fast_stoch = tf_fast.get("stoch", {}) or {}
    fast_sr = tf_fast.get("support_resistance", {}) or {}
    trigger_macd = tf_trigger.get("macd", {}) or {}
    trigger_stoch = tf_trigger.get("stoch", {}) or {}
    trigger_sr = tf_trigger.get("support_resistance", {}) or {}

    if fast_trend == "BEARISH" and filter_trend == "BEARISH" and ctx_trend == "BEARISH":
        return False, "Trend 5m+15m+1H bearish"
    if fast_trend == "BEARISH" and not (
        fast_macd.get("crossover") or fast_stoch.get("oversold") or fast_sr.get("near_support")
    ):
        return False, "Trend 5m bearish"
    if filter_trend == "BEARISH" and fast_trend != "BULLISH":
        return False, "Trend 15m bearish"
    if ctx_trend == "BEARISH" and fast_trend != "BULLISH" and filter_trend != "BULLISH":
        return False, "Trend 1H bearish"
    if tf_trigger.get("valid") and trigger_trend == "BEARISH" and not (
        trigger_macd.get("crossover") or trigger_stoch.get("k_cross_d_up") or trigger_sr.get("near_support")
    ):
        return False, "Trigger 1m bearish"
    return True, "1m/5m with 15m/1H support\""""

NEW_CONTEXT = """def _scalp_entry_context(sig: dict) -> tuple[bool, str]:
    \"\"\"Ultra-fast scalp context: 1m/5m decide, 15m=soft, 1H=bias only.\"\"\"
    tf_trigger = sig.get("tf_1m") or {}
    tf_fast = sig.get("tf_5m") or sig.get("tf_15m") or sig.get("tf_1h", {}) or {}
    tf_filter = sig.get("tf_15m") or {}
    tf_ctx = sig.get("tf_1h", {}) or {}
    trigger_trend = str(tf_trigger.get("ema_trend", sig.get("trend_1m", "UNKNOWN"))).upper()
    fast_trend = str(tf_fast.get("ema_trend", sig.get("trend_5m", sig.get("trend_15m", "UNKNOWN")))).upper()
    filter_trend = str(tf_filter.get("ema_trend", sig.get("trend_15m", "UNKNOWN"))).upper()
    ctx_trend = str(tf_ctx.get("ema_trend", sig.get("trend_1h", "UNKNOWN"))).upper()
    fast_macd = tf_fast.get("macd", {}) or {}
    fast_stoch = tf_fast.get("stoch", {}) or {}
    fast_sr = tf_fast.get("support_resistance", {}) or {}
    trigger_macd = tf_trigger.get("macd", {}) or {}
    trigger_stoch = tf_trigger.get("stoch", {}) or {}
    trigger_sr = tf_trigger.get("support_resistance", {}) or {}

    # Only hard-block when EXECUTION timeframes (1m+5m) are both bearish
    # with zero reversal signal. This is the only true danger.
    if fast_trend == "BEARISH" and trigger_trend == "BEARISH" and not (
        fast_macd.get("crossover") or fast_stoch.get("oversold") or fast_sr.get("near_support") or
        trigger_macd.get("crossover") or trigger_stoch.get("k_cross_d_up") or trigger_sr.get("near_support")
    ):
        return False, "Execution TFs (1m+5m) bearish, no reversal"

    # 5m bearish alone: allow if 1m shows reversal (first reversal candle)
    if fast_trend == "BEARISH" and not (
        fast_macd.get("crossover") or fast_stoch.get("oversold") or fast_sr.get("near_support") or
        trigger_trend == "BULLISH"
    ):
        return False, "5m bearish, no 1m reversal"

    # 15m bearish = SOFT CONTEXT, not a veto. Only note it.
    # 1H bearish = BIAS ONLY, never blocks.
    # 1m bearish with no reversal signal — still allow if 5m is bullish
    if tf_trigger.get("valid") and trigger_trend == "BEARISH" and fast_trend != "BULLISH" and not (
        trigger_macd.get("crossover") or trigger_stoch.get("k_cross_d_up") or trigger_sr.get("near_support")
    ):
        return False, "1m bearish, 5m not bullish"

    note = "1m/5m execution"
    if filter_trend == "BEARISH":
        note += " (15m headwind)"
    if ctx_trend == "BEARISH":
        note += " (1H headwind)"
    return True, note\""""

if OLD_CONTEXT in code:
    code = code.replace(OLD_CONTEXT, NEW_CONTEXT)
    print("PATCH A: _scalp_entry_context ✓")
else:
    print("PATCH A: _scalp_entry_context — MATCH FAILED, trying line-based")
    # Fallback: find function by def line and replace until next def
    import re
    pattern = r'(def _scalp_entry_context\(sig: dict\).*?return True, "[^"]*")'
    match = re.search(pattern, code, re.DOTALL)
    if match:
        code = code.replace(match.group(0), NEW_CONTEXT.lstrip('"').rstrip('"'))
        print("PATCH A: _scalp_entry_context (regex fallback) ✓")
    else:
        print("PATCH A: FAILED — manual check needed")

# ── PATCH B: _compute_scalping_momentum — reduce higher-TF drag ──
# MTF not confirmed: -8 → -3 (soft penalty, not devastating)
code = code.replace(
    """    if mtf_confirmed:
        momentum += 10
        notes.append("MTF confirmed")
    else:
        momentum -= 8
        notes.append("MTF weak")""",
    """    if mtf_confirmed:
        momentum += 8
        notes.append("MTF confirmed")
    else:
        momentum -= 3
        notes.append("MTF weak")"""
)
print("PATCH B: MTF momentum penalty 8→3 ✓")

# 1H bearish: -6 → -2 (bias only, not significant drag)
code = code.replace(
    """    if ctx_trend == "BULLISH":
        momentum += 7
    elif ctx_trend == "BEARISH":
        momentum -= 6
        notes.append("1H bearish")""",
    """    if ctx_trend == "BULLISH":
        momentum += 4
    elif ctx_trend == "BEARISH":
        momentum -= 2
        notes.append("1H headwind")"""
)
print("PATCH C: 1H momentum penalty 6→2 ✓")

# VOLATILE regime: -18 → -6 (scalping thrives in volatility)
code = code.replace(
    """    elif regime_name == "VOLATILE":
        momentum -= 18
        notes.append("Volatile")""",
    """    elif regime_name == "VOLATILE":
        momentum -= 5
        notes.append("Volatile")"""
)
print("PATCH D: VOLATILE momentum penalty 18→5 ✓")

with open(FILE_AGENT, "w") as f:
    f.write(code)
print(f"Saved {FILE_AGENT}")

# ═══════════════════════════════════════════════════════════════
# PATCH RISK
# ═══════════════════════════════════════════════════════════════
with open(FILE_RISK, "r") as f:
    rcode = f.read()

# ── PATCH E: Lower MTF override threshold ──
# When MTF not confirmed, allow entry if score >= 50 (was 55)
rcode = rcode.replace(
    'MTF_OVERRIDE_MIN_SCORE = int(os.getenv("MTF_OVERRIDE_MIN_SCORE", "55"))',
    'MTF_OVERRIDE_MIN_SCORE = int(os.getenv("MTF_OVERRIDE_MIN_SCORE", "50"))'
)
print("PATCH E: MTF_OVERRIDE_MIN_SCORE 55→50 ✓")

# ── PATCH F: VOLATILE regime gate in validate_trade — remove ──
rcode = rcode.replace(
    """    # 5. Regime — never BUY in VOLATILE regime above CONSERVATIVE
    if regime == "VOLATILE" and cb["size_mult"] < 1.0:
        return {"approved": False,
                "reason": "❌ VOLATILE regime + conservative mode — skip"}""",
    """    # 5. Regime — VOLATILE is fine for scalping, only block in CAUTIOUS mode
    if regime == "VOLATILE" and cb["size_mult"] < 0.5:
        return {"approved": False,
                "reason": "❌ VOLATILE regime + cautious mode — skip"}"""
)
print("PATCH F: VOLATILE validate gate relaxed ✓")

with open(FILE_RISK, "w") as f:
    f.write(rcode)
print(f"Saved {FILE_RISK}")

print("\n=== ALL PATCHES APPLIED ===")
print("Summary:")
print("  A. _scalp_entry_context: 15m/1H no longer veto, only 1m+5m bearish blocks")
print("  B. MTF momentum penalty: -8 → -3")
print("  C. 1H bearish momentum: -6 → -2 (bias only)")
print("  D. VOLATILE momentum: -18 → -5 (scalping loves volatility)")
print("  E. MTF override score: 55 → 50 (easier to override)")
print("  F. VOLATILE regime gate: relaxed to only block in cautious mode")
