# ═══════════════════════════════════════════════════════════
# ARIA — Market Intelligence Engine v1.0
# Composite MI score (0-100) from 9 weighted components:
#   Funding, Funding Trend, Order Book, Whale Flow, Social,
#   Cross-Market Correlation, Liquidity Depth, Open Interest, F&G
# ═══════════════════════════════════════════════════════════
import os
import json
import sqlite3
from datetime import datetime, timezone, timedelta
from dotenv import load_dotenv

load_dotenv()

DB_PATH    = os.getenv("DB_PATH", "aria.db")
MI_ENABLED = os.getenv("MI_ENABLED", "true").lower() == "true"
MI_MIN_CONFIDENCE = float(os.getenv("MI_MIN_CONFIDENCE", "0.45"))
MI_LOW_CONF_CAP = int(os.getenv("MI_LOW_CONFIDENCE_ADJ_CAP", "2"))
MI_MAX_ABS_ADJUSTMENT = int(os.getenv("MI_MAX_ABS_ADJUSTMENT", "6"))

from aria_logging import StructuredLogger, perf_log

log = StructuredLogger("aria_intelligence")

# ═══════════════════════════════════════════════════════════
# CONFIG — Component weights (must sum to 1.0)
# ═══════════════════════════════════════════════════════════

MI_WEIGHTS = {
    "funding":       0.15,
    "funding_trend": 0.10,
    "orderbook":     0.15,
    "whale":         0.10,
    "social":        0.10,
    "correlation":   0.10,
    "liquidity":     0.10,
    "oi":            0.15,
    "fear_greed":    0.05,
}

# Feature flags for individual components
_MI_FLAGS = {
    "funding":       True,
    "funding_trend": os.getenv("MI_FUNDING_TREND", "true").lower() == "true",
    "orderbook":     os.getenv("MI_BINANCE_ORDERBOOK", "true").lower() == "true",
    "whale":         True,
    "social":        os.getenv("MI_SOCIAL_COMPOSITE", "true").lower() == "true",
    "correlation":   os.getenv("MI_CROSS_CORRELATION", "true").lower() == "true",
    "liquidity":     os.getenv("MI_LIQUIDITY_DEPTH", "true").lower() == "true",
    "oi":            os.getenv("MI_OPEN_INTEREST", "true").lower() == "true",
    "fear_greed":    True,
}

# ═══════════════════════════════════════════════════════════
# DB SETUP
# ═══════════════════════════════════════════════════════════

def _conn():
    return sqlite3.connect(DB_PATH, timeout=10)

def init_intelligence_db():
    conn = _conn()
    cur  = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS market_intelligence (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol          TEXT    NOT NULL,
            timestamp       TEXT    NOT NULL,
            composite_score REAL,
            confidence      REAL,
            funding_score   REAL,
            funding_trend_score REAL,
            orderbook_score REAL,
            whale_score     REAL,
            social_score    REAL,
            correlation_score REAL,
            liquidity_score REAL,
            oi_score        REAL,
            fear_greed_score REAL,
            signal_adjustment INTEGER,
            mi_trend        TEXT,
            raw_data        TEXT
        )
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_mi_symbol_ts
        ON market_intelligence(symbol, timestamp)
    """)
    conn.commit()
    conn.close()

try:
    init_intelligence_db()
except Exception:
    pass

# ═══════════════════════════════════════════════════════════
# MARKET INTELLIGENCE ENGINE
# ═══════════════════════════════════════════════════════════

class MarketIntelligence:
    """
    Composite Market Intelligence scoring engine.
    Aggregates multiple data sources into a single 0-100 score.
    """

    def __init__(self):
        self.enabled = MI_ENABLED

    def compute_composite_score(self, symbol: str, snap: dict) -> dict:
        """
        Compute the composite MI score for a symbol.
        Each component returns a score 0-100 (50 = neutral).
        The composite is a weighted average with confidence based on data availability.
        """
        components = {}
        available  = 0
        total_weight = 0

        # Score each component
        scorers = {
            "funding":       self._score_funding,
            "funding_trend": self._score_funding_trend,
            "orderbook":     self._score_orderbook,
            "whale":         self._score_whale,
            "social":        self._score_social,
            "correlation":   self._score_cross_correlation,
            "liquidity":     self._score_liquidity_depth,
            "oi":            self._score_open_interest,
            "fear_greed":    self._score_fear_greed,
        }

        for name, scorer in scorers.items():
            weight = MI_WEIGHTS.get(name, 0)
            if not _MI_FLAGS.get(name, True):
                components[name] = {"score": 50, "weight": weight, "available": False, "raw": {}}
                continue
            try:
                result = scorer(symbol, snap)
                components[name] = {
                    "score":     result.get("score", 50),
                    "weight":    weight,
                    "available": result.get("available", True),
                    "raw":       result,
                }
                if result.get("available", True):
                    available    += 1
                    total_weight += weight
            except Exception as e:
                log.debug(f"MI component {name} failed for {symbol}: {e}", symbol=symbol)
                components[name] = {"score": 50, "weight": weight, "available": False, "raw": {}}

        # Compute weighted average (only from available components)
        if total_weight > 0:
            composite = sum(
                c["score"] * c["weight"]
                for c in components.values()
                if c["available"]
            ) / total_weight
        else:
            composite = 50.0  # Neutral if no data

        # Confidence = proportion of available data sources
        total_possible = sum(1 for f in _MI_FLAGS.values() if f)
        confidence = available / max(total_possible, 1)

        # Signal adjustment based on composite
        adjustment = self._composite_to_adjustment(composite)

        # Build notes
        notes = []
        for name, c in components.items():
            if c["available"] and abs(c["score"] - 50) >= 15:
                direction = "bullish" if c["score"] > 50 else "bearish"
                notes.append(f"{name}: {c['score']:.0f}/100 ({direction})")

        # MI trend detection
        mi_trend = self._detect_mi_trend(symbol, composite, snap)

        result = {
            "symbol":            symbol.upper(),
            "composite_score":   round(composite, 1),
            "confidence":        round(confidence, 2),
            "components":        components,
            "signal_adjustment": adjustment,
            "notes":             notes,
            "mi_trend":          mi_trend,
            "available_sources": available,
            "total_sources":     total_possible,
        }

        # Persist for trend tracking
        self._persist_snapshot(symbol, result, components)

        return result

    # ═══════════════════════════════════════════════════════
    # COMPONENT SCORERS — Each returns {score: 0-100, available: bool, ...}
    # 50 = neutral, >50 = bullish, <50 = bearish
    # ═══════════════════════════════════════════════════════

    def _score_funding(self, symbol: str, snap: dict) -> dict:
        """Score current funding rate."""
        funding = snap.get("funding_rates", {}).get(symbol.upper(), {})
        if not funding:
            return {"score": 50, "available": False}

        rate = funding.get("rate", 0)
        # Positive funding = longs crowded = bearish for BUY
        # Negative funding = shorts crowded = bullish for BUY
        if rate > 0.001:       score = 20   # Very bearish
        elif rate > 0.0005:    score = 35   # Bearish
        elif rate > 0.0001:    score = 45   # Slightly bearish
        elif rate > -0.0001:   score = 50   # Neutral
        elif rate > -0.0005:   score = 60   # Slightly bullish
        elif rate > -0.001:    score = 70   # Bullish
        else:                  score = 80   # Very bullish (short squeeze territory)

        return {
            "score":     score,
            "available": True,
            "rate":      rate,
            "rate_pct":  funding.get("rate_pct", 0),
            "sentiment": funding.get("sentiment", "NEUTRAL"),
        }

    def _score_funding_trend(self, symbol: str, snap: dict) -> dict:
        """Score 8h/24h funding rate trend."""
        history = snap.get("funding_history", {}).get(symbol.upper(), [])
        if not history or len(history) < 2:
            return {"score": 50, "available": False}

        rates = [float(h.get("fundingRate", 0)) for h in history]
        # Calculate trend: are rates increasing or decreasing?
        recent_avg  = sum(rates[:3]) / min(3, len(rates))
        older_avg   = sum(rates[3:]) / max(len(rates) - 3, 1) if len(rates) > 3 else recent_avg

        # Increasing funding = more longs = bearish
        # Decreasing funding = less longs or more shorts = bullish
        if recent_avg > older_avg * 1.5 and recent_avg > 0.0003:
            score = 30  # Funding rising sharply + positive = bearish
        elif recent_avg > older_avg * 1.2:
            score = 40
        elif recent_avg < older_avg * 0.5:
            score = 70  # Funding falling sharply = bullish
        elif recent_avg < older_avg * 0.8:
            score = 60
        else:
            score = 50

        return {
            "score":      score,
            "available":  True,
            "recent_avg": round(recent_avg * 100, 4),
            "older_avg":  round(older_avg * 100, 4),
            "trend":      "RISING" if recent_avg > older_avg else "FALLING",
            "data_points": len(rates),
        }

    def _score_orderbook(self, symbol: str, snap: dict) -> dict:
        """Score order book: multi-exchange weighted imbalance."""
        # Indodax order book
        idx_ob = snap.get("order_book", {}).get(symbol.upper(), {})
        # Binance order book (if available)
        bnb_ob = snap.get("binance_orderbook", {}).get(symbol.upper(), {})

        if not idx_ob and not bnb_ob:
            return {"score": 50, "available": False}

        # Weighted imbalance: Binance 0.7, Indodax 0.3
        idx_ratio = idx_ob.get("imbalance_ratio", 1.0) if idx_ob else 1.0
        bnb_ratio = bnb_ob.get("imbalance_ratio", 1.0) if bnb_ob else 1.0

        if idx_ob and bnb_ob:
            weighted = idx_ratio * 0.3 + bnb_ratio * 0.7
        elif bnb_ob:
            weighted = bnb_ratio
        else:
            weighted = idx_ratio

        # Map imbalance ratio to score
        if weighted > 3.0:    score = 85
        elif weighted > 2.0:  score = 75
        elif weighted > 1.5:  score = 65
        elif weighted > 1.2:  score = 55
        elif weighted > 0.8:  score = 50
        elif weighted > 0.5:  score = 35
        elif weighted > 0.3:  score = 25
        else:                 score = 15

        # Wall bonuses
        if idx_ob.get("buy_wall"):   score = min(100, score + 5)
        if idx_ob.get("sell_wall"):  score = max(0, score - 5)
        if bnb_ob.get("buy_wall"):   score = min(100, score + 5)
        if bnb_ob.get("sell_wall"):  score = max(0, score - 5)

        return {
            "score":     score,
            "available": True,
            "weighted_imbalance": round(weighted, 3),
            "indodax_ratio":      round(idx_ratio, 3),
            "binance_ratio":      round(bnb_ratio, 3),
            "buy_wall":  idx_ob.get("buy_wall", False) or bnb_ob.get("buy_wall", False),
            "sell_wall": idx_ob.get("sell_wall", False) or bnb_ob.get("sell_wall", False),
        }

    def _score_whale(self, symbol: str, snap: dict) -> dict:
        """Score whale activity."""
        whale = snap.get("whale_flow", {}).get(symbol.upper(), {})
        if not whale or not whale.get("available"):
            return {"score": 50, "available": False}

        flow  = whale.get("net_flow", "NEUTRAL")
        count = whale.get("large_tx_count", 0)

        # INFLOW (to exchange) = selling pressure = bearish
        # OUTFLOW (from exchange) = accumulation = bullish
        if flow == "INFLOW":
            score = 30 if count > 15 else 40
        elif flow == "OUTFLOW":
            score = 70 if count < 3 else 60
        else:
            score = 50

        return {
            "score":          score,
            "available":      True,
            "net_flow":       flow,
            "large_tx_count": count,
        }

    def _score_social(self, symbol: str, snap: dict) -> dict:
        """Composite social sentiment: Fear/Greed as base."""
        fg = snap.get("fear_greed", {})
        fg_val = fg.get("value", 50)

        # Fear (< 30) = contrarian bullish, Greed (> 70) = contrarian bearish
        # But not pure contrarian — extreme fear CAN mean more downside
        if fg_val < 15:     score = 60  # Extreme fear = somewhat bullish (but cautious)
        elif fg_val < 30:   score = 65  # Fear = bullish (buy the fear)
        elif fg_val < 45:   score = 55  # Slight fear
        elif fg_val < 55:   score = 50  # Neutral
        elif fg_val < 70:   score = 45  # Greed
        elif fg_val < 85:   score = 35  # High greed = bearish
        else:               score = 25  # Extreme greed = very bearish

        return {
            "score":     score,
            "available": True,
            "fg_value":  fg_val,
            "fg_label":  fg.get("label", "?"),
        }

    def _score_cross_correlation(self, symbol: str, snap: dict) -> dict:
        """
        Detect when BTC moves but this alt hasn't followed yet.
        If BTC moved +3% but ALT only moved +0.5%, the alt may catch up.
        """
        if symbol.upper() == "BTC":
            return {"score": 50, "available": False, "note": "N/A for BTC itself"}

        prices = snap.get("prices", {})
        btc_chg = prices.get("BTC", {}).get("idr_24h_change", 0)
        alt_chg = prices.get(symbol.upper(), {}).get("idr_24h_change", 0)

        if btc_chg == 0:
            return {"score": 50, "available": True, "lag": 0}

        lag = btc_chg - alt_chg  # Positive lag = alt underperformed vs BTC

        # Alt is lagging behind BTC (may catch up = bullish)
        if lag > 5:      score = 75
        elif lag > 3:    score = 65
        elif lag > 1:    score = 55
        elif lag > -1:   score = 50  # Moving together
        elif lag > -3:   score = 45  # Alt outperformed (may give back)
        elif lag > -5:   score = 40
        else:            score = 35  # Alt far ahead (overbought vs BTC)

        return {
            "score":     score,
            "available": True,
            "btc_change_24h": round(btc_chg, 2),
            "alt_change_24h": round(alt_chg, 2),
            "lag":       round(lag, 2),
            "direction": "LAGGING" if lag > 2 else "LEADING" if lag < -2 else "ALIGNED",
        }

    def _score_liquidity_depth(self, symbol: str, snap: dict) -> dict:
        """
        2% depth calculation from order book: how much USD needed to move price 2%.
        Higher depth = safer to trade.
        """
        combined = snap.get("combined_orderbook", {}).get(symbol.upper(), {})
        if not combined:
            # Fallback: use Indodax order book alone
            idx = snap.get("order_book", {}).get(symbol.upper(), {})
            if not idx:
                return {"score": 50, "available": False}
            bid_vol = idx.get("bid_volume_idr", 0)
            ask_vol = idx.get("ask_volume_idr", 0)
            total_depth_usd = (bid_vol + ask_vol) / 16000  # Rough IDR->USD
        else:
            total_depth_usd = combined.get("two_pct_depth_usd", 0)

        if total_depth_usd <= 0:
            return {"score": 50, "available": False}

        # Score based on depth quality
        if total_depth_usd > 5_000_000:    score = 90  # $5M+ = very liquid
        elif total_depth_usd > 1_000_000:  score = 75  # $1M+
        elif total_depth_usd > 500_000:    score = 65
        elif total_depth_usd > 100_000:    score = 55
        elif total_depth_usd > 50_000:     score = 45
        elif total_depth_usd > 10_000:     score = 35
        else:                              score = 20  # Very thin

        return {
            "score":          score,
            "available":      True,
            "depth_usd":      round(total_depth_usd, 0),
            "depth_quality":  "HIGH" if score >= 65 else "MEDIUM" if score >= 45 else "LOW",
        }

    def _score_open_interest(self, symbol: str, snap: dict) -> dict:
        """
        Score open interest:
        - Rising OI + rising price = trend continuation (bullish)
        - Rising OI + falling price = potential liquidation cascade (bearish)
        - Falling OI + rising price = short squeeze exhaustion (neutral)
        - Falling OI + falling price = capitulation (potentially bullish)
        """
        oi_data = snap.get("open_interest", {}).get(symbol.upper(), {})
        if not oi_data or not oi_data.get("available"):
            return {"score": 50, "available": False}

        oi_change = oi_data.get("oi_change_pct", 0)
        price_chg = snap.get("prices", {}).get(symbol.upper(), {}).get("idr_24h_change", 0)

        oi_rising  = oi_change > 2   # OI up 2%+
        oi_falling = oi_change < -2  # OI down 2%+
        price_up   = price_chg > 1
        price_down = price_chg < -1

        if oi_rising and price_up:
            score = 70   # Trend continuation
            regime = "CONTINUATION"
        elif oi_rising and price_down:
            score = 25   # Liquidation cascade risk
            regime = "LIQUIDATION_RISK"
        elif oi_falling and price_up:
            score = 45   # Short squeeze exhaustion
            regime = "SQUEEZE_EXHAUSTION"
        elif oi_falling and price_down:
            score = 60   # Capitulation (can be bullish reversal)
            regime = "CAPITULATION"
        else:
            score = 50
            regime = "NEUTRAL"

        return {
            "score":         score,
            "available":     True,
            "oi_change_pct": round(oi_change, 2),
            "price_change":  round(price_chg, 2),
            "regime":        regime,
        }

    def _score_fear_greed(self, symbol: str, snap: dict) -> dict:
        """Direct Fear & Greed score mapping."""
        fg = snap.get("fear_greed", {})
        val = fg.get("value", 50)
        # Direct mapping: fear = bullish (contrarian), greed = bearish
        score = max(10, min(90, 100 - val))
        return {
            "score":     score,
            "available": True,
            "fg_value":  val,
            "fg_label":  fg.get("label", "?"),
        }

    # ═══════════════════════════════════════════════════════
    # SIGNAL ADJUSTMENT & TREND
    # ═══════════════════════════════════════════════════════

    def _composite_to_adjustment(self, composite: float) -> int:
        """Map composite MI score to signal point adjustment."""
        if composite >= 75:   return 8
        if composite >= 65:   return 5
        if composite >= 60:   return 4
        if composite >= 55:   return 2
        if composite >= 45:   return 0   # Neutral band
        if composite >= 40:   return -2
        if composite >= 35:   return -4
        if composite >= 25:   return -5
        return -8

    def _detect_mi_trend(self, symbol: str, current_score: float,
                         snap: dict) -> str:
        """
        Compare MI score trend vs price trend over last 24h.
        Rising MI + falling price = ACCUMULATION
        Falling MI + rising price = DISTRIBUTION
        """
        try:
            conn = _conn()
            since = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
            rows = conn.execute("""
                SELECT composite_score FROM market_intelligence
                WHERE symbol = ? AND timestamp >= ?
                ORDER BY timestamp ASC
            """, (symbol.upper(), since)).fetchall()
            conn.close()

            if len(rows) < 3:
                return "NEUTRAL"

            past_avg = sum(r[0] for r in rows[:len(rows)//2]) / max(len(rows)//2, 1)
            mi_rising = current_score > past_avg + 5
            mi_falling = current_score < past_avg - 5

            price_chg = snap.get("prices", {}).get(symbol.upper(), {}).get("idr_24h_change", 0)
            price_up   = price_chg > 2
            price_down = price_chg < -2

            if mi_rising and price_down:
                return "ACCUMULATION"
            elif mi_falling and price_up:
                return "DISTRIBUTION"
            elif mi_rising and price_up:
                return "BULLISH_MOMENTUM"
            elif mi_falling and price_down:
                return "BEARISH_MOMENTUM"
            return "NEUTRAL"
        except Exception:
            return "NEUTRAL"

    # ═══════════════════════════════════════════════════════
    # PERSISTENCE
    # ═══════════════════════════════════════════════════════

    def _persist_snapshot(self, symbol: str, result: dict, components: dict):
        """Save MI snapshot for trend detection."""
        ts = datetime.now(timezone.utc).isoformat()
        try:
            conn = _conn()
            conn.execute("""
                INSERT INTO market_intelligence
                (symbol, timestamp, composite_score, confidence,
                 funding_score, funding_trend_score, orderbook_score,
                 whale_score, social_score, correlation_score,
                 liquidity_score, oi_score, fear_greed_score,
                 signal_adjustment, mi_trend, raw_data)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                symbol.upper(), ts,
                result["composite_score"], result["confidence"],
                components.get("funding", {}).get("score"),
                components.get("funding_trend", {}).get("score"),
                components.get("orderbook", {}).get("score"),
                components.get("whale", {}).get("score"),
                components.get("social", {}).get("score"),
                components.get("correlation", {}).get("score"),
                components.get("liquidity", {}).get("score"),
                components.get("oi", {}).get("score"),
                components.get("fear_greed", {}).get("score"),
                result["signal_adjustment"],
                result["mi_trend"],
                json.dumps(result, default=str, ensure_ascii=True)[:3000],
            ))
            conn.commit()
            conn.close()
        except Exception as e:
            log.debug(f"MI persist failed for {symbol}: {e}", symbol=symbol)


# ═══════════════════════════════════════════════════════════
# CONVENIENCE — Drop-in replacement for signal integration
# ═══════════════════════════════════════════════════════════

_mi_engine = MarketIntelligence()

@perf_log("aria_intelligence", "apply_intelligence_to_signal")
def apply_intelligence_to_signal(signal: dict, snap: dict) -> dict:
    """
    Drop-in replacement for _apply_market_intelligence_bonus().
    Uses full composite MI scoring instead of simple +-5 points.
    Backward compatible: sets signal['mi_bonus'], signal['mi_notes'],
    updates signal['score'], signal['signal'], signal['probability'].
    """
    if not MI_ENABLED:
        signal["mi_bonus"] = 0
        signal["mi_notes"] = []
        signal["mi_composite"] = None
        return signal

    sym = signal.get("symbol", "?")
    try:
        mi = _mi_engine.compute_composite_score(sym, snap)

        adjustment = mi["signal_adjustment"]
        is_buy = signal.get("signal") == "BUY"

        # Low-confidence MI must never swing the trade aggressively.
        if mi["confidence"] < MI_MIN_CONFIDENCE or mi["available_sources"] < 3:
            adjustment = 0 if abs(adjustment) <= MI_LOW_CONF_CAP else (MI_LOW_CONF_CAP if adjustment > 0 else -MI_LOW_CONF_CAP)

        adjustment = max(-MI_MAX_ABS_ADJUSTMENT, min(MI_MAX_ABS_ADJUSTMENT, adjustment))

        # Only apply adjustment in the direction relevant to the signal
        if not is_buy and adjustment > 0:
            adjustment = 0  # Don't boost non-BUY signals with bullish MI
        if is_buy and adjustment < 0:
            # Bearish MI reduces BUY score
            pass  # Apply as-is

        # Apply adjustment
        old_score = signal.get("score", 0)
        new_score = max(0, min(100, old_score + adjustment))
        signal["score"] = new_score

        # Re-classify signal
        from aria_signals import classify_signal
        signal["signal"]      = classify_signal(new_score, signal.get("rsi", 50))
        signal["probability"] = new_score / 100.0

        # Backward-compatible fields
        signal["mi_bonus"]     = adjustment
        signal["mi_notes"]     = mi["notes"]
        signal["mi_composite"] = mi["composite_score"]
        signal["mi_confidence"]= mi["confidence"]
        signal["mi_trend"]     = mi["mi_trend"]
        signal["mi_sources"]   = mi["available_sources"]

        # Append to reasoning (use .get() to avoid KeyError)
        reasoning = signal.get("reasoning", "")
        if mi["notes"]:
            reasoning += " | MI: " + ", ".join(mi["notes"][:3])
        if mi["mi_trend"] not in ("NEUTRAL",):
            reasoning += f" | Trend: {mi['mi_trend']}"
        signal["reasoning"] = reasoning

        log.debug(
            f"MI applied to {sym}: composite={mi['composite_score']:.0f} "
            f"adj={adjustment:+d} trend={mi['mi_trend']} "
            f"conf={mi['confidence']:.0%}",
            symbol=sym,
        )

    except Exception as e:
        import traceback
        log.warning(f"MI scoring failed for {sym}: {e}\n{traceback.format_exc()}", symbol=sym)
        signal.setdefault("mi_bonus", 0)
        signal.setdefault("mi_notes", [])
        signal.setdefault("mi_composite", None)
        signal.setdefault("reasoning", f"MI unavailable for {sym}")
        signal.setdefault("trend_4h", "UNKNOWN")
        signal.setdefault("regime", {"regime": "UNKNOWN"})
        signal.setdefault("mtf_confirmed", False)

    return signal


# ═══════════════════════════════════════════════════════════
# DASHBOARD DATA
# ═══════════════════════════════════════════════════════════

def get_mi_dashboard_data(symbols: list = None) -> dict:
    """Return latest MI scores for all tracked symbols."""
    if symbols is None:
        symbols = ["BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "SHIB", "AVAX"]

    result = {"symbols": {}, "generated_at": datetime.now(timezone.utc).isoformat()}
    try:
        conn = _conn()
        conn.row_factory = sqlite3.Row
        for sym in symbols:
            row = conn.execute("""
                SELECT composite_score, confidence, signal_adjustment,
                       mi_trend, timestamp,
                       funding_score, orderbook_score, whale_score,
                       social_score, oi_score, liquidity_score
                FROM market_intelligence
                WHERE symbol = ?
                ORDER BY id DESC LIMIT 1
            """, (sym.upper(),)).fetchone()
            if row:
                result["symbols"][sym] = dict(row)
        conn.close()
    except Exception as e:
        result["error"] = str(e)
    return result


def get_mi_history(symbol: str, hours: int = 24) -> list:
    """Get MI score history for trend analysis."""
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    try:
        conn = _conn()
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT composite_score, confidence, signal_adjustment,
                   mi_trend, timestamp
            FROM market_intelligence
            WHERE symbol = ? AND timestamp >= ?
            ORDER BY timestamp ASC
        """, (symbol.upper(), since)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception:
        return []


# ═══════════════════════════════════════════════════════════
# SELF-TEST
# ═══════════════════════════════════════════════════════════

if __name__ == "__main__":
    print("=== ARIA Market Intelligence Self-Test ===\n")

    # Create a mock market snapshot
    mock_snap = {
        "fear_greed": {"value": 35, "label": "Fear"},
        "prices": {
            "BTC": {"idr": 1_600_000_000, "idr_24h_change": 3.2},
            "ETH": {"idr": 50_000_000, "idr_24h_change": 1.0},
            "SOL": {"idr": 2_500_000, "idr_24h_change": -0.5},
        },
        "funding_rates": {
            "BTC": {"rate": 0.0003, "rate_pct": 0.03, "sentiment": "NEUTRAL"},
            "ETH": {"rate": -0.0007, "rate_pct": -0.07, "sentiment": "BULLISH"},
        },
        "funding_history": {
            "BTC": [
                {"fundingRate": "0.0003"},
                {"fundingRate": "0.0002"},
                {"fundingRate": "0.0004"},
                {"fundingRate": "0.0005"},
            ],
        },
        "order_book": {
            "BTC": {"imbalance_ratio": 1.8, "buy_wall": True, "sell_wall": False,
                    "bid_volume_idr": 500_000_000, "ask_volume_idr": 300_000_000},
            "ETH": {"imbalance_ratio": 0.6, "buy_wall": False, "sell_wall": True,
                    "bid_volume_idr": 100_000_000, "ask_volume_idr": 180_000_000},
        },
        "binance_orderbook": {
            "BTC": {"imbalance_ratio": 2.1, "buy_wall": False, "sell_wall": False},
        },
        "whale_flow": {
            "BTC": {"available": True, "net_flow": "OUTFLOW", "large_tx_count": 2},
            "ETH": {"available": True, "net_flow": "INFLOW", "large_tx_count": 12},
        },
        "open_interest": {
            "BTC": {"available": True, "oi_change_pct": 5.0},
            "ETH": {"available": True, "oi_change_pct": -3.0},
        },
    }

    mi = MarketIntelligence()

    for sym in ["BTC", "ETH", "SOL"]:
        result = mi.compute_composite_score(sym, mock_snap)
        print(f"  {sym}: composite={result['composite_score']:.1f}/100 "
              f"adj={result['signal_adjustment']:+d} "
              f"confidence={result['confidence']:.0%} "
              f"trend={result['mi_trend']} "
              f"sources={result['available_sources']}/{result['total_sources']}")
        for name, comp in result["components"].items():
            avail = "OK" if comp["available"] else "--"
            print(f"    {name:18s}: {comp['score']:5.0f} [{avail}]")
        print()

    # Test signal integration
    mock_signal = {
        "symbol": "BTC", "signal": "BUY", "score": 72,
        "rsi": 38, "probability": 0.72, "reasoning": "Test signal",
    }
    updated = apply_intelligence_to_signal(mock_signal, mock_snap)
    print(f"  Signal after MI: score={updated['score']} "
          f"adj={updated['mi_bonus']:+d} "
          f"composite={updated.get('mi_composite','?')}")

    # Test dashboard
    dash = get_mi_dashboard_data(["BTC", "ETH"])
    print(f"\n  Dashboard symbols: {list(dash['symbols'].keys())}")

    print("\n[OK] Market Intelligence module OK")
