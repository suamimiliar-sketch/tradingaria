# ═══════════════════════════════════════════════════════════
# ARIA — Sentiment Scoring Engine v1.0
# Rule-based NLP sentiment analysis:
#   - Keyword/phrase matching with weighted scoring
#   - Crypto-specific lexicon (bullish/bearish terms)
#   - News headline sentiment analysis
#   - Social media signal scoring (trending tokens)
#   - Aggregated sentiment score: -100 (very bearish) to +100 (very bullish)
#   - Integrates with Market Intelligence for composite scoring
# ═══════════════════════════════════════════════════════════
import os
import re
import json
import logging
from datetime import datetime, timezone
from collections import defaultdict

log = logging.getLogger("ARIA.sentiment")

# ── Configuration ──────────────────────────────────────────
SENTIMENT_ENABLED = os.getenv("SENTIMENT_ENABLED", "true").lower() == "true"


# ═══════════════════════════════════════════════════════════
# CRYPTO-SPECIFIC LEXICON
# ═══════════════════════════════════════════════════════════

# Bullish keywords/phrases with weights
BULLISH_LEXICON = {
    # Strong bullish (weight 3)
    "breakout":         3, "bull run":          3, "all-time high":     3,
    "ath":              3, "moonshot":          3, "parabolic":         3,
    "massive rally":    3, "institutional buy":  3, "etf approved":     3,
    "etf approval":     3, "halving":           3, "supply shock":     3,
    "adoption":         3, "strategic reserve":  3, "bitcoin reserve":  3,

    # Moderate bullish (weight 2)
    "bullish":          2, "rally":             2, "surge":            2,
    "pump":             2, "uptrend":           2, "accumulation":     2,
    "buy signal":       2, "support holds":     2, "higher high":      2,
    "higher low":       2, "golden cross":      2, "whale buying":     2,
    "inflow":           2, "upgrade":           2, "partnership":      2,
    "mainstream":       2, "recovery":          2, "bounce":           2,
    "breakout above":   2, "new listing":       2, "launch":           2,

    # Mild bullish (weight 1)
    "buy":              1, "long":              1, "green":            1,
    "positive":         1, "growth":            1, "gain":             1,
    "up":               1, "rising":            1, "increasing":       1,
    "optimistic":       1, "opportunity":       1, "undervalued":      1,
    "dip buy":          1, "accumulate":        1, "hodl":             1,
    "diamond hands":    1, "to the moon":       1, "wagmi":            1,
}

# Bearish keywords/phrases with weights (negative)
BEARISH_LEXICON = {
    # Strong bearish (weight -3)
    "crash":            -3, "collapse":          -3, "bear market":     -3,
    "black swan":       -3, "liquidation":       -3, "mass liquidation": -3,
    "exchange hack":    -3, "rug pull":          -3, "scam":            -3,
    "ponzi":            -3, "sec lawsuit":       -3, "ban":             -3,
    "banned":           -3, "regulation crackdown": -3, "death spiral":  -3,
    "bank run":         -3, "insolvency":        -3, "bankruptcy":      -3,

    # Moderate bearish (weight -2)
    "bearish":          -2, "dump":              -2, "sell-off":        -2,
    "selloff":          -2, "correction":        -2, "decline":         -2,
    "plunge":           -2, "fud":               -2, "fear":            -2,
    "panic":            -2, "death cross":       -2, "whale selling":   -2,
    "outflow":          -2, "lower low":         -2, "lower high":      -2,
    "resistance":       -2, "rejection":         -2, "breakdown":       -2,
    "delisting":        -2, "exploit":           -2, "vulnerability":   -2,

    # Mild bearish (weight -1)
    "sell":             -1, "short":             -1, "red":             -1,
    "negative":         -1, "loss":              -1, "drop":            -1,
    "down":             -1, "falling":           -1, "decreasing":      -1,
    "pessimistic":      -1, "overvalued":        -1, "overbought":      -1,
    "bubble":           -1, "risk":              -1, "uncertain":       -1,
    "caution":          -1, "paper hands":       -1, "ngmi":            -1,
}

# Neutral/context modifiers
INTENSITY_MODIFIERS = {
    "very":      1.5,
    "extremely": 2.0,
    "slightly":  0.5,
    "somewhat":  0.7,
    "massive":   1.8,
    "huge":      1.5,
    "major":     1.5,
    "minor":     0.5,
    "small":     0.5,
    "potential": 0.6,
    "possible":  0.5,
    "confirmed": 1.5,
    "rumored":   0.4,
    "expected":  0.7,
    "unexpected": 1.3,
    "sudden":    1.3,
}

# Negation words (flip sentiment)
NEGATION_WORDS = {"not", "no", "never", "neither", "nor", "none", "don't",
                  "doesn't", "didn't", "won't", "wouldn't", "couldn't",
                  "shouldn't", "isn't", "aren't", "wasn't", "weren't",
                  "cannot", "can't", "hardly", "barely", "scarcely"}


# ═══════════════════════════════════════════════════════════
# CORE SCORING ENGINE
# ═══════════════════════════════════════════════════════════

def score_text(text: str) -> dict:
    """
    Score a single text for crypto sentiment.

    Returns:
        {
            "score":       float,    # -100 to +100
            "label":       str,      # "VERY_BEARISH" to "VERY_BULLISH"
            "bullish":     list,     # matched bullish terms
            "bearish":     list,     # matched bearish terms
            "confidence":  float,    # 0-1, based on matched terms
        }
    """
    if not text:
        return {"score": 0, "label": "NEUTRAL", "bullish": [], "bearish": [],
                "confidence": 0}

    text_lower = text.lower()
    words = text_lower.split()
    total_score = 0
    bullish_matches = []
    bearish_matches = []

    # Check for negation window (3 words after negation)
    negation_window = 0

    for i, word in enumerate(words):
        # Track negation
        if word in NEGATION_WORDS:
            negation_window = 3
            continue

        # Check intensity modifier
        modifier = INTENSITY_MODIFIERS.get(word, 1.0)

        # Check single-word matches
        bull_score = BULLISH_LEXICON.get(word, 0)
        bear_score = BEARISH_LEXICON.get(word, 0)

        if bull_score:
            effective = bull_score * modifier
            if negation_window > 0:
                effective = -effective  # Negation flips sentiment
            total_score += effective
            bullish_matches.append(word)

        if bear_score:
            effective = bear_score * modifier
            if negation_window > 0:
                effective = -effective
            total_score += effective
            bearish_matches.append(word)

        if negation_window > 0:
            negation_window -= 1

    # Check multi-word phrases
    for phrase, weight in BULLISH_LEXICON.items():
        if " " in phrase and phrase in text_lower:
            total_score += weight
            bullish_matches.append(phrase)

    for phrase, weight in BEARISH_LEXICON.items():
        if " " in phrase and phrase in text_lower:
            total_score += weight
            bearish_matches.append(phrase)

    # Normalize score to -100 to +100 range
    # Using tanh-like scaling: score = 100 * tanh(raw/10)
    import math
    normalized = 100 * math.tanh(total_score / 10)
    normalized = round(normalized, 1)

    # Determine label
    label = _score_to_label(normalized)

    # Confidence based on number of matched terms
    total_matches = len(bullish_matches) + len(bearish_matches)
    confidence = min(1.0, total_matches / 5)  # 5+ matches = full confidence

    return {
        "score":      normalized,
        "label":      label,
        "bullish":    bullish_matches,
        "bearish":    bearish_matches,
        "confidence": round(confidence, 2),
        "raw_score":  total_score,
    }


def _score_to_label(score: float) -> str:
    """Convert numeric score to label."""
    if score >= 60:
        return "VERY_BULLISH"
    elif score >= 25:
        return "BULLISH"
    elif score >= 5:
        return "SLIGHTLY_BULLISH"
    elif score > -5:
        return "NEUTRAL"
    elif score > -25:
        return "SLIGHTLY_BEARISH"
    elif score > -60:
        return "BEARISH"
    else:
        return "VERY_BEARISH"


# ═══════════════════════════════════════════════════════════
# AGGREGATE SCORERS
# ═══════════════════════════════════════════════════════════

def score_headlines(headlines: list) -> dict:
    """
    Score a list of news headlines.

    Args:
        headlines: List of strings (news headlines)

    Returns:
        {
            "avg_score":   float,      # Average sentiment score
            "label":       str,        # Overall label
            "count":       int,        # Number of headlines scored
            "bullish_pct": float,      # % bullish headlines
            "bearish_pct": float,      # % bearish headlines
            "top_bullish": list,       # Most bullish headlines
            "top_bearish": list,       # Most bearish headlines
        }
    """
    if not headlines:
        return {
            "avg_score": 0, "label": "NEUTRAL", "count": 0,
            "bullish_pct": 0, "bearish_pct": 0,
            "top_bullish": [], "top_bearish": [],
        }

    scored = []
    for h in headlines:
        if isinstance(h, str):
            s = score_text(h)
            s["text"] = h[:100]
            scored.append(s)

    if not scored:
        return {
            "avg_score": 0, "label": "NEUTRAL", "count": 0,
            "bullish_pct": 0, "bearish_pct": 0,
            "top_bullish": [], "top_bearish": [],
        }

    avg = sum(s["score"] for s in scored) / len(scored)
    bullish = [s for s in scored if s["score"] > 5]
    bearish = [s for s in scored if s["score"] < -5]

    # Sort to find extremes
    scored_sorted = sorted(scored, key=lambda x: x["score"])
    top_bearish = scored_sorted[:3]
    top_bullish = scored_sorted[-3:][::-1]

    return {
        "avg_score":   round(avg, 1),
        "label":       _score_to_label(avg),
        "count":       len(scored),
        "bullish_pct": round(len(bullish) / len(scored) * 100, 1),
        "bearish_pct": round(len(bearish) / len(scored) * 100, 1),
        "top_bullish": [{"text": s["text"], "score": s["score"]} for s in top_bullish if s["score"] > 0],
        "top_bearish": [{"text": s["text"], "score": s["score"]} for s in top_bearish if s["score"] < 0],
    }


def score_social_signals(trending_tokens: list) -> dict:
    """
    Score social/trending token signals.

    Args:
        trending_tokens: List of dicts with token info
                        e.g., from CoinGecko/DEXScreener trending

    Returns:
        {
            "social_score":  float,   # -100 to 100
            "hype_level":    str,     # LOW/MEDIUM/HIGH/EXTREME
            "trending_count": int,
            "notes":         list,
        }
    """
    if not trending_tokens:
        return {"social_score": 0, "hype_level": "LOW",
                "trending_count": 0, "notes": []}

    notes = []
    score = 0

    count = len(trending_tokens)
    notes.append(f"{count} trending tokens")

    # More trending = higher social activity
    if count >= 20:
        score += 15
        notes.append("High social activity")
    elif count >= 10:
        score += 8
    else:
        score += 3

    # Check for rug risk signals
    rug_count = sum(1 for t in trending_tokens
                    if isinstance(t, dict) and t.get("rug_risk"))
    if rug_count > count * 0.3:
        score -= 20
        notes.append(f"High rug risk: {rug_count}/{count} tokens")

    # Check price momentum of trending tokens
    big_gainers = sum(1 for t in trending_tokens
                      if isinstance(t, dict) and t.get("price_change", 0) > 50)
    big_losers  = sum(1 for t in trending_tokens
                      if isinstance(t, dict) and t.get("price_change", 0) < -30)

    if big_gainers > 5:
        score += 10
        notes.append(f"{big_gainers} tokens 50%+ gainers")
    if big_losers > 5:
        score -= 10
        notes.append(f"{big_losers} tokens 30%+ losers")

    # Determine hype level
    if score >= 20:
        hype = "EXTREME"
    elif score >= 10:
        hype = "HIGH"
    elif score >= 0:
        hype = "MEDIUM"
    else:
        hype = "LOW"

    return {
        "social_score":   round(score, 1),
        "hype_level":     hype,
        "trending_count": count,
        "notes":          notes,
    }


def score_fear_and_greed(fg_value: int, fg_label: str) -> dict:
    """
    Convert Fear & Greed index into a sentiment component.

    Args:
        fg_value: 0-100 F&G index
        fg_label: "Extreme Fear" / "Fear" / "Neutral" / "Greed" / "Extreme Greed"

    Returns:
        {
            "fg_sentiment":  float,   # -100 to 100 (remapped)
            "contrarian":    float,   # Contrarian signal: extreme fear = bullish opportunity
            "label":         str,
        }
    """
    # Direct mapping: F&G 0→-100, 50→0, 100→+100
    fg_sentiment = (fg_value - 50) * 2

    # Contrarian signal: extreme fear is actually bullish (smart money buys fear)
    # extreme greed is bearish (distribution)
    if fg_value <= 10:
        contrarian = 80   # Strong contrarian bullish
    elif fg_value <= 25:
        contrarian = 40
    elif fg_value <= 40:
        contrarian = 10
    elif fg_value <= 60:
        contrarian = 0    # Neutral
    elif fg_value <= 75:
        contrarian = -10
    elif fg_value <= 90:
        contrarian = -40
    else:
        contrarian = -80  # Strong contrarian bearish

    return {
        "fg_sentiment": round(fg_sentiment, 1),
        "contrarian":   round(contrarian, 1),
        "label":        fg_label,
    }


# ═══════════════════════════════════════════════════════════
# COMPOSITE SENTIMENT
# ═══════════════════════════════════════════════════════════

def compute_composite_sentiment(
    headlines: list = None,
    trending_tokens: list = None,
    fg_value: int = 50,
    fg_label: str = "Neutral",
    weights: dict = None,
) -> dict:
    """
    Compute a composite sentiment score from all sources.

    Default weights:
        - Headlines:     40%
        - Social/Trend:  20%
        - F&G direct:    20%
        - F&G contrarian: 20%

    Returns:
        {
            "composite":     float,   # -100 to 100
            "label":         str,
            "components":    dict,    # Individual component scores
            "signal_bias":   str,     # "BULLISH_BIAS" / "BEARISH_BIAS" / "NO_BIAS"
            "confidence":    float,   # 0-1
        }
    """
    w = weights or {
        "headlines":     0.40,
        "social":        0.20,
        "fg_direct":     0.20,
        "fg_contrarian": 0.20,
    }

    # Score each component
    hl = score_headlines(headlines or [])
    social = score_social_signals(trending_tokens or [])
    fg = score_fear_and_greed(fg_value, fg_label)

    # Weighted composite
    composite = (
        hl["avg_score"]       * w["headlines"]
        + social["social_score"] * w["social"]
        + fg["fg_sentiment"]     * w["fg_direct"]
        + fg["contrarian"]       * w["fg_contrarian"]
    )
    composite = round(max(-100, min(100, composite)), 1)

    # Signal bias determination
    if composite >= 15:
        signal_bias = "BULLISH_BIAS"
    elif composite <= -15:
        signal_bias = "BEARISH_BIAS"
    else:
        signal_bias = "NO_BIAS"

    # Confidence: weighted average of component confidences
    hl_conf = hl.get("count", 0) / 10  # 10 headlines = full confidence
    social_conf = social.get("trending_count", 0) / 20
    fg_conf = 1.0  # F&G always available
    confidence = min(1.0, (hl_conf * 0.4 + social_conf * 0.2 + fg_conf * 0.4))

    return {
        "composite":   composite,
        "label":       _score_to_label(composite),
        "signal_bias": signal_bias,
        "confidence":  round(confidence, 2),
        "components": {
            "headlines":     hl,
            "social":        social,
            "fear_greed":    fg,
        },
    }


# ═══════════════════════════════════════════════════════════
# INTEGRATION HELPERS
# ═══════════════════════════════════════════════════════════

def sentiment_to_signal_adjustment(composite_score: float) -> dict:
    """
    Convert composite sentiment into signal score adjustments.
    Used by aria_signals to adjust BUY/SELL scores.

    Returns:
        {
            "score_bonus":  int,    # -15 to +15 added to signal score
            "size_mult":    float,  # 0.5 to 1.5 position size multiplier
            "gate":         bool,   # True = sentiment blocks the trade
            "reason":       str,
        }
    """
    if composite_score >= 50:
        return {"score_bonus": 15, "size_mult": 1.3,
                "gate": False, "reason": "Strong bullish sentiment"}
    elif composite_score >= 25:
        return {"score_bonus": 10, "size_mult": 1.15,
                "gate": False, "reason": "Bullish sentiment"}
    elif composite_score >= 5:
        return {"score_bonus": 5, "size_mult": 1.0,
                "gate": False, "reason": "Mild bullish sentiment"}
    elif composite_score > -5:
        return {"score_bonus": 0, "size_mult": 1.0,
                "gate": False, "reason": "Neutral sentiment"}
    elif composite_score > -25:
        return {"score_bonus": -5, "size_mult": 0.9,
                "gate": False, "reason": "Mild bearish sentiment"}
    elif composite_score > -50:
        return {"score_bonus": -10, "size_mult": 0.75,
                "gate": False, "reason": "Bearish sentiment"}
    else:
        return {"score_bonus": -15, "size_mult": 0.5,
                "gate": True, "reason": "Extreme bearish sentiment — trade blocked"}


# ═══════════════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════════════

if __name__ == "__main__":
    print("ARIA Sentiment Scoring Engine v1.0")
    print("=" * 50)

    # Test single text scoring
    test_texts = [
        "Bitcoin breaks ATH! Bull run confirmed, massive rally ahead",
        "Market crash incoming, mass liquidation, bear market confirmed",
        "BTC moving sideways, uncertain market conditions",
        "Slight recovery after yesterday's dip, cautiously optimistic",
        "Not bearish at all, this is a great opportunity to buy the dip",
        "SEC approves Bitcoin ETF, institutional adoption accelerating",
        "Major exchange hacked, funds compromised, rug pull suspected",
    ]

    print("\n── Single Text Scoring ──")
    for t in test_texts:
        result = score_text(t)
        emoji = "🟢" if result["score"] > 10 else "🔴" if result["score"] < -10 else "⚪"
        print(f"  {emoji} [{result['score']:+6.1f}] {result['label']:18s} | {t[:60]}...")

    # Test composite scoring
    print("\n── Composite Sentiment ──")
    headlines = [
        "Bitcoin ETF sees record inflows",
        "Ethereum upgrade scheduled for next month",
        "SEC delays crypto regulation decision",
        "Major bank adopts blockchain technology",
        "Crypto market uncertainty continues",
    ]

    comp = compute_composite_sentiment(
        headlines=headlines,
        trending_tokens=[{"rug_risk": False, "price_change": 25}] * 15,
        fg_value=25,
        fg_label="Extreme Fear",
    )

    print(f"  Composite Score: {comp['composite']:+.1f}")
    print(f"  Label:           {comp['label']}")
    print(f"  Signal Bias:     {comp['signal_bias']}")
    print(f"  Confidence:      {comp['confidence']:.0%}")

    adj = sentiment_to_signal_adjustment(comp["composite"])
    print(f"\n  Signal Adjustment:")
    print(f"    Score bonus:  {adj['score_bonus']:+d}")
    print(f"    Size mult:    {adj['size_mult']:.2f}x")
    print(f"    Gate:         {'BLOCKED' if adj['gate'] else 'OPEN'}")
    print(f"    Reason:       {adj['reason']}")
